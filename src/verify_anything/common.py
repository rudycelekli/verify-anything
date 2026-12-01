"""Shared encoding and validation for the version-one protocol."""

from decimal import Decimal, InvalidOperation
import hashlib
import json
import math
import re
import sys
import unicodedata


_MAX_JSON_INTEGER_DIGITS = 4_300
_JSON_INTEGER_BOUND = 10 ** _MAX_JSON_INTEGER_DIGITS
_CANONICAL_JSON_ENCODER = json.JSONEncoder(ensure_ascii=False, allow_nan=False, sort_keys=True, separators=(",", ":"))
_DISPLAY_JSON_ENCODER = json.JSONEncoder(allow_nan=False, sort_keys=True)


class VerifyAnythingError(ValueError):
    """Invalid contract, adapter configuration, or unusable evidence."""


def _unique_pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise VerifyAnythingError(f"duplicate JSON field: {key!r}")
        result[key] = value
    return result


def _invalid_constant(value):
    raise VerifyAnythingError(f"non-finite JSON number: {value}")


def _parse_float(text):
    value = float(text)
    if not math.isfinite(value):
        _invalid_constant(text)
    try:
        exact = Decimal(text)
    except InvalidOperation as exc:
        raise VerifyAnythingError("JSON number exceeds the supported numeric range") from exc
    if not exact.is_finite():
        raise VerifyAnythingError("JSON number exceeds the supported numeric range")
    if exact != Decimal(str(value)):
        raise VerifyAnythingError("JSON fractional precision exceeds the contract encoding")
    return value


def _parse_int(text):
    digits = len(text) - text.startswith("-")
    if digits > _MAX_JSON_INTEGER_DIGITS:
        raise VerifyAnythingError("JSON integer exceeds 4300 digits")
    if digits <= sys.int_info.str_digits_check_threshold:
        return int(text)
    return int(Decimal(text))


def read_json(data, *, parse_float=_parse_float):
    try:
        return json.loads(
            data.decode("utf-8") if isinstance(data, bytes) else data,
            object_pairs_hook=_unique_pairs,
            parse_constant=_invalid_constant,
            parse_float=parse_float,
            parse_int=_parse_int,
        )
    except (ValueError, UnicodeError, TypeError, RecursionError) as exc:
        raise VerifyAnythingError(f"invalid JSON: {exc}") from exc


def _validate_json(value, depth=0):
    if depth > 64:
        raise VerifyAnythingError("JSON nesting exceeds 64 levels")
    if type(value) is int and abs(value) >= _JSON_INTEGER_BOUND:
        raise VerifyAnythingError("JSON integer exceeds 4300 digits")
    if type(value) in (str, int, bool, float) or value is None:
        return
    if type(value) is list:
        for item in value:
            _validate_json(item, depth + 1)
        return
    if type(value) is dict and all(type(key) is str for key in value):
        for item in value.values():
            _validate_json(item, depth + 1)
        return
    raise VerifyAnythingError("value is not JSON data")


def _format_json(value, encoder):
    if type(value) is int:
        return str(Decimal(value))
    if type(value) is list:
        return "[" + encoder.item_separator.join(_format_json(item, encoder) for item in value) + "]"
    if type(value) is dict:
        return "{" + encoder.item_separator.join(
            encoder.encode(key) + encoder.key_separator + _format_json(value[key], encoder) for key in sorted(value)
        ) + "}"
    return encoder.encode(value)


def encode_json(value, *, compact=False):
    """Encode sorted JSON even when the interpreter restricts integer formatting."""
    encoder = _CANONICAL_JSON_ENCODER if compact else _DISPLAY_JSON_ENCODER
    try:
        return encoder.encode(value)
    except ValueError:
        # The regular encoder can fail for a valid integer under a stricter runtime setting.
        return _format_json(value, encoder)


def canonical_json(value):
    """Canonical encoding within this protocol, with string keys and finite numbers."""
    try:
        _validate_json(value)
        return encode_json(value, compact=True).encode("utf-8")
    except (TypeError, ValueError, UnicodeError, RecursionError) as exc:
        raise VerifyAnythingError(f"value cannot be encoded as canonical JSON: {exc}") from exc


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def fields(obj, required, optional=()):
    if type(obj) is not dict:
        raise VerifyAnythingError("expected a JSON object")
    missing = set(required) - obj.keys()
    unknown = obj.keys() - set(required) - set(optional)
    if missing or unknown:
        raise VerifyAnythingError(
            f"invalid object fields (missing={sorted(missing)}, unknown={sorted(unknown)})"
        )


def token(value):
    return type(value) is str and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,95}", value)


def digest(value):
    return type(value) is str and re.fullmatch(r"[0-9a-f]{64}", value)


def relative_path(value):
    if (
        type(value) is not str
        or not value
        or len(value) > 1024
        or value != unicodedata.normalize("NFC", value)
        or "\\" in value
        or any(ord(char) < 32 or ord(char) == 127 for char in value)
        or any(part in ("", ".", "..") for part in value.split("/"))
    ):
        raise VerifyAnythingError("expected a nonempty NFC relative path")
    return value
