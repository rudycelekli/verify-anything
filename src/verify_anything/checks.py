"""Versioned built-in checkers and the trusted adapter interface."""

from copy import deepcopy
import csv
from dataclasses import dataclass
from decimal import Decimal, DecimalException, localcontext
from enum import StrEnum
import io
from typing import Callable, Mapping

from .common import VerifyAnythingError, digest, fields, read_json, relative_path, sha256, token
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
    data = context.after.read(params["path"])
    return _compare(data is not None and sha256(data) == params["digest"])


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
    tolerance = params.get("absolute_tolerance", 0)
    if type(tolerance) not in (int, float) or tolerance < 0:
        raise VerifyAnythingError("absolute_tolerance must be a nonnegative number")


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


def _json(context, params):
    data = context.after.read(params["path"])
    if data is None:
        return CheckOutcome(CheckStatus.FAIL, "file_missing")
    try:
        observed = read_json(data, parse_float=Decimal)
        tolerance = _as_decimal(params.get("absolute_tolerance", 0))
        return _compare(_equivalent(observed, params["expected"], tolerance))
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


def _csv(context, params):
    data = context.after.read(params["path"])
    if data is None:
        return CheckOutcome(CheckStatus.FAIL, "file_missing")
    expected = {row[params["key"]]: row for row in params["expected"]}
    try:
        source = csv.reader(io.StringIO(data.decode("utf-8"), newline=""), strict=True)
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
    except (csv.Error, UnicodeDecodeError):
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
