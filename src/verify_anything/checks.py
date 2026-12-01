"""Versioned built-in checkers and the trusted adapter interface."""

from copy import deepcopy
from dataclasses import dataclass
from decimal import (
    Context, Decimal, DecimalException, DivisionByZero, InvalidOperation, Overflow, ROUND_HALF_EVEN, localcontext,
)
from enum import StrEnum
import re
import sys
from typing import Callable, Mapping

from .common import VerifyAnythingError, digest, fields, read_json, relative_path, token
from .snapshot import Snapshot


class CheckStatus(StrEnum):
    PASS = "PASS"
    FAIL = "FAIL"
    INCONCLUSIVE = "INCONCLUSIVE"


@dataclass(frozen=True, slots=True)
class CheckOutcome:
    status: CheckStatus
    code: str


@dataclass(frozen=True, slots=True)
class CheckContext:
    before: Snapshot
    after: Snapshot
    _changed_paths: frozenset[str] | None = None


@dataclass(frozen=True, slots=True)
class Checker:
    """A verifier-owned check. Its version must change whenever behavior changes."""

    version: str
    validate: Callable[[dict], None]
    evaluate: Callable[[CheckContext, dict], CheckOutcome]


def _path_fields(params, required=(), optional=()):
    fields(params, ("path", *required), optional)
    relative_path(params["path"])


def _compare(condition):
    return CheckOutcome(CheckStatus.PASS, "matched") if condition else CheckOutcome(
        CheckStatus.FAIL, "mismatch"
    )


def _unavailable(code="reference_unavailable"):
    return CheckOutcome(CheckStatus.INCONCLUSIVE, code)


def _exists_validate(params):
    _path_fields(params, optional=("present",))
    if type(params.get("present", True)) is not bool:
        raise VerifyAnythingError("present must be a boolean")


def _exists(context, params):
    return _compare((params["path"] in context.after.entries) == params.get("present", True))


def _changed(context, params):
    path = params["path"]
    if context._changed_paths is not None:
        return _compare(path in context._changed_paths)
    return _compare(context.before.entries.get(path) != context.after.entries.get(path))


def _file_equals_validate(params):
    _path_fields(params, ("reference",))
    relative_path(params["reference"])


def _file_equals(context, params):
    reference = context.before.read(params["reference"])
    return _unavailable() if reference is None else _compare(reference == context.after.read(params["path"]))


def _sha_validate(params):
    _path_fields(params, ("digest",))
    if not digest(params["digest"]):
        raise VerifyAnythingError("expected a lowercase SHA-256 digest")


def _sha(context, params):
    entry = context.after.entries.get(params["path"])
    return _compare(entry is not None and entry.sha256 == params["digest"])


def _text_validate(params):
    _path_fields(params, ("text",))
    if type(params["text"]) is not str or not params["text"]:
        raise VerifyAnythingError("text must be a nonempty string")


def _text(context, params):
    data = context.after.read(params["path"])
    try:
        return _compare(data is not None and params["text"] in data.decode("utf-8"))
    except UnicodeDecodeError:
        return CheckOutcome(CheckStatus.FAIL, "invalid_utf8")


def _json_validate(params):
    _path_fields(params, ("expected",), ("absolute_tolerance",))
    _json_tolerance_validate(params)


def _json_tolerance_validate(params):
    tolerance = params.get("absolute_tolerance", 0)
    if type(tolerance) not in (int, float) or tolerance < 0:
        raise VerifyAnythingError("absolute_tolerance must be a nonnegative number")


def _json_pointer_validate(params):
    _path_fields(params, ("pointer", "expected"), ("absolute_tolerance",))
    _json_tolerance_validate(params)
    pointer = params["pointer"]
    if type(pointer) is not str or (pointer and (
        not pointer.startswith("/") or re.search(r"~(?![01])", pointer)
    )):
        raise VerifyAnythingError("pointer must be a valid JSON Pointer string")


def _resolve_json_pointer(value, pointer):
    for token in re.finditer(r"/([^/]*)", pointer):
        segment = token[1].replace("~1", "/").replace("~0", "~")
        if type(value) is dict:
            value = value[segment]
        elif (
            type(value) is list and len(segment) <= len(str(len(value)))
            and re.fullmatch(r"0|[1-9][0-9]*", segment)
        ):
            value = value[int(segment)]
        else:
            raise LookupError
    return value


def _as_decimal(value):
    return value if isinstance(value, Decimal) else Decimal(str(value))


def _equivalent(actual, expected, tolerance, depth=0):
    if depth > 64:
        raise VerifyAnythingError("JSON nesting exceeds 64 levels")
    if type(actual) in (int, Decimal) and type(expected) in (int, float):
        actual_number = _as_decimal(actual)
        expected_number = _as_decimal(expected)
        if not tolerance:
            return actual_number == expected_number
        # Reject numeric ranges that cannot be compared exactly inside the work budget.
        numbers = (actual_number, expected_number, tolerance)
        highest = max(number.adjusted() for number in numbers)
        lowest = min(number.as_tuple().exponent for number in numbers)
        precision = highest - lowest + 3
        if precision > 10_000 or highest > 10_000 or lowest < -10_000:
            raise ArithmeticError("numeric comparison exceeds work budget")
        with localcontext() as context:
            context.prec = max(precision, 1)
            context.Emax = 100_000
            context.Emin = -100_000
            return abs(actual_number - expected_number) <= tolerance
    if type(actual) is not type(expected):
        return False
    if type(actual) is dict:
        return actual.keys() == expected.keys() and all(
            _equivalent(actual[key], value, tolerance, depth + 1)
            for key, value in expected.items()
        )
    if type(actual) is list:
        return len(actual) == len(expected) and all(
            _equivalent(left, right, tolerance, depth + 1) for left, right in zip(actual, expected)
        )
    return actual == expected


_JSON_DECIMAL_CONTEXT = Context(
    prec=28, rounding=ROUND_HALF_EVEN, Emin=-999_999, Emax=999_999, capitals=1, clamp=0,
    flags=[], traps=[InvalidOperation, DivisionByZero, Overflow],
)
_MAX_OBSERVED_JSON_INTEGER_DIGITS = 4_300


def _parse_observed_json_int(text):
    digits = len(text) - text.startswith("-")
    if digits > _MAX_OBSERVED_JSON_INTEGER_DIGITS:
        raise VerifyAnythingError("observed JSON integer exceeds 4300 digits")
    if digits <= sys.int_info.str_digits_check_threshold:
        return int(text)
    # Decimal construction preserves every digit without the interpreter's int conversion limit.
    return Decimal(text)


def _json(context, params):
    data = context.after.read(params["path"])
    if data is None:
        return CheckOutcome(CheckStatus.FAIL, "file_missing")
    try:
        with localcontext(_JSON_DECIMAL_CONTEXT):
            observed = read_json(data, parse_float=Decimal, parse_int=_parse_observed_json_int)
            if "pointer" in params:
                observed = _resolve_json_pointer(observed, params["pointer"])
            tolerance = _as_decimal(params.get("absolute_tolerance", 0))
            return _compare(_equivalent(observed, params["expected"], tolerance))
    except LookupError:
        return CheckOutcome(CheckStatus.FAIL, "json_pointer_unresolved")
    except VerifyAnythingError:
        return CheckOutcome(CheckStatus.FAIL, "invalid_json")
    except (DecimalException, ArithmeticError):
        return _unavailable("numeric_work_limit")


def _csv_validate(params):
    _path_fields(params, ("key", "expected"))
    key, rows = params["key"], params["expected"]
    if type(key) is not str or not key or type(rows) is not list or not rows:
        raise VerifyAnythingError("expected a key column and at least one expected record")
    schema = None
    keys = set()
    for row in rows:
        if (
            type(row) is not dict or key not in row
            or any(not k or type(v) is not str for k, v in row.items())
            or (schema is not None and row.keys() != schema)
        ):
            raise VerifyAnythingError("expected consistent records with string cells and a key column")
        schema = row.keys()
        if not row[key] or row[key] in keys:
            raise VerifyAnythingError("expected nonempty, unique CSV record keys")
        keys.add(row[key])


_CSV_SEPARATOR = re.compile(r"[,\r\n]")


def _csv_rows(text):
    """Read the fixed comma/quote dialect without process-global parser limits."""
    row = []
    cursor = 0
    while cursor < len(text) or row:
        if not row and cursor < len(text) and text[cursor] in "\r\n":
            yield []
        elif text.startswith('"', cursor):
            start = cursor + 1
            end = text.find('"', start)
            while end >= 0 and text.startswith('""', end):
                end = text.find('"', end + 2)
            if end < 0:
                raise ValueError("unterminated quoted CSV field")
            row.append(text[start:end].replace('""', '"'))
            cursor = end + 1
            if cursor < len(text) and text[cursor] not in ",\r\n":
                raise ValueError("unexpected character after quoted CSV field")
        else:
            separator = _CSV_SEPARATOR.search(text, cursor)
            end = separator.start() if separator else len(text)
            row.append(text[cursor:end])
            cursor = end

        if cursor == len(text):
            yield row
            return
        if text[cursor] == ",":
            cursor += 1
        else:
            if row:
                yield row
                row = []
            cursor += 2 if text.startswith("\r\n", cursor) else 1


def _csv(context, params):
    data = context.after.read(params["path"])
    if data is None:
        return CheckOutcome(CheckStatus.FAIL, "file_missing")
    expected = {row[params["key"]]: row for row in params["expected"]}
    try:
        source = _csv_rows(data.decode("utf-8"))
        headers = next(source, [])
        sample = params["expected"][0]
        if len(headers) != len(sample) or set(headers) != sample.keys():
            return CheckOutcome(CheckStatus.FAIL, "invalid_csv_header")
        for values in source:
            if len(values) != len(headers):
                return CheckOutcome(CheckStatus.FAIL, "invalid_csv_row")
            row = dict(zip(headers, values))
            if expected.pop(row[params["key"]], None) != row:
                return CheckOutcome(CheckStatus.FAIL, "unexpected_csv_record")
        return _compare(not expected)
    except ValueError:
        return CheckOutcome(CheckStatus.FAIL, "invalid_csv")


def _path_only(params):
    _path_fields(params)


_BUILTINS = {
    "exists": Checker("1", _exists_validate, _exists),
    "changed": Checker("1", _path_only, _changed),
    "file_equals": Checker("1", _file_equals_validate, _file_equals),
    "sha256": Checker("1", _sha_validate, _sha),
    "text_contains": Checker("1", _text_validate, _text),
    "json_equal": Checker("1", _json_validate, _json),
    "json_pointer_equal": Checker("1", _json_pointer_validate, _json),
    "csv_records": Checker("1", _csv_validate, _csv),
}


def compile_checks(checks: list, custom: Mapping[str, Checker] | None):
    registry = dict(_BUILTINS)
    for name, checker in (custom or {}).items():
        if not token(name) or name in registry or not isinstance(checker, Checker):
            raise VerifyAnythingError("invalid or reserved custom checker name")
        if not token(checker.version) or not callable(checker.validate) or not callable(checker.evaluate):
            raise VerifyAnythingError("invalid custom checker registration")
        registry[name] = checker

    compiled = []
    for declaration in checks:
        checker = registry.get(declaration["type"])
        if checker is None:
            raise VerifyAnythingError(f"unknown checker type: {declaration['type']}")
        # Validators receive an independent declaration because adapters own arbitrary Python code.
        try:
            checker.validate(deepcopy(declaration["params"]))
        except VerifyAnythingError as exc:
            raise VerifyAnythingError(f"check {declaration['id']}: {exc}") from exc
        except Exception as exc:
            raise VerifyAnythingError(f"check {declaration['id']}: checker validation failed") from exc
        compiled.append((declaration, checker))
    return compiled
