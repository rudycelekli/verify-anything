"""Versioned declarations for snapshot comparison."""

from dataclasses import dataclass
import os
from pathlib import Path
import stat

from .common import VerifyAnythingError, canonical_json, fields, read_json, relative_path, sha256, token

MAX_CONTRACT_BYTES = 1_048_576
_DEFAULT_LIMITS = {
    "max_files": 1_000,
    "max_file_bytes": 1_048_576,
    "max_total_bytes": 16_777_216,
    "max_evaluation_bytes": 67_108_864,
}
_MAX_LIMITS = {
    "max_files": 10_000,
    "max_file_bytes": 16_777_216,
    "max_total_bytes": 67_108_864,
    "max_evaluation_bytes": 268_435_456,
}


def _paths(value):
    if type(value) is not list:
        raise VerifyAnythingError("expected a list of relative paths")
    paths = [relative_path(item) for item in value]
    if len(paths) != len(set(paths)):
        raise VerifyAnythingError("duplicate path in contract")
    return paths


@dataclass(frozen=True, slots=True, init=False)
class Contract:
    """Validated JSON contract. Construct through from_dict or load."""

    _canonical: bytes

    def __init__(self, value: dict):
        encoded = canonical_json(value)
        if len(encoded) > MAX_CONTRACT_BYTES:
            raise VerifyAnythingError("contract size limit exceeded")
        value = read_json(encoded)
        fields(
            value, ("schema_version", "id", "version", "family", "risk", "checks", "allowed_changes"),
            ("limits", "evidence"),
        )
        if type(value["schema_version"]) is not int or value["schema_version"] != 1:
            raise VerifyAnythingError("unsupported contract schema_version")
        if not token(value["id"]) or not token(value["version"]):
            raise VerifyAnythingError("invalid contract id or version")
        if value["family"] not in ("software", "data", "filesystem"):
            raise VerifyAnythingError("invalid task family")
        if value["risk"] not in ("low", "medium", "high", "critical"):
            raise VerifyAnythingError("invalid risk")
        _paths(value["allowed_changes"])
        if "evidence" in value:
            fields(value["evidence"], ("required_paths",))
            _paths(value["evidence"]["required_paths"])
        if "limits" in value:
            fields(value["limits"], (), _DEFAULT_LIMITS)
            for name, amount in value["limits"].items():
                if type(amount) is not int or not 0 < amount <= _MAX_LIMITS[name]:
                    raise VerifyAnythingError(f"invalid limit: {name}")
        checks = value["checks"]
        if type(checks) is not list or not 1 <= len(checks) <= 1_000:
            raise VerifyAnythingError("expected between 1 and 1000 checks")
        ids = set()
        for check in checks:
            fields(check, ("id", "type", "mandatory", "params"))
            if not token(check["id"]) or check["id"] in ids:
                raise VerifyAnythingError("invalid or duplicate check id")
            if not token(check["type"]) or type(check["mandatory"]) is not bool:
                raise VerifyAnythingError("invalid check type or mandatory flag")
            if type(check["params"]) is not dict:
                raise VerifyAnythingError("expected an object for check parameters")
            ids.add(check["id"])
        if not any(check["mandatory"] for check in checks):
            raise VerifyAnythingError("at least one mandatory check is required")
        object.__setattr__(self, "_canonical", encoded)

    @classmethod
    def from_dict(cls, value: dict) -> "Contract":
        return cls(value)

    @classmethod
    def load(cls, path: str | Path) -> "Contract":
        try:
            with os.fdopen(os.open(path, os.O_RDONLY | os.O_NONBLOCK), "rb") as source:
                if not stat.S_ISREG(os.fstat(source.fileno()).st_mode):
                    raise VerifyAnythingError("contract must be a regular file")
                data = source.read(MAX_CONTRACT_BYTES + 1)
        except OSError as exc:
            raise VerifyAnythingError("cannot open contract") from exc
        if len(data) > MAX_CONTRACT_BYTES:
            raise VerifyAnythingError("contract size limit exceeded")
        return cls.from_dict(read_json(data))

    def to_dict(self) -> dict:
        return read_json(self._canonical)

    @property
    def sha256(self) -> str:
        return sha256(self._canonical)

    def validate(self, *, checkers=None) -> None:
        from .checks import compile_checks

        compile_checks(self.to_dict()["checks"], checkers)


def snapshot_limits(contract):
    return _DEFAULT_LIMITS | contract.get("limits", {})
