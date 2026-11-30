"""Detached, versioned Ed25519 attestations for an exact evidence manifest."""

from dataclasses import dataclass
import os
from pathlib import Path
import re
import stat

from .common import VerifyAnythingError, digest, fields, read_json, sha256
from .engine import Result
from .evidence import EvidenceStore

_DOMAIN = b"verify-anything/evidence-attestation/v1\x00"
_MAX_ATTESTATION_BYTES = 4_096
_MAX_PEM_BYTES = 16_384


def _read_small_file(path: str | Path, limit: int, label: str) -> bytes:
    try:
        descriptor = os.open(path, os.O_RDONLY | os.O_NONBLOCK | getattr(os, "O_NOFOLLOW", 0))
        with os.fdopen(descriptor, "rb") as source:
            info = os.fstat(source.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_size > limit:
                raise VerifyAnythingError(f"invalid {label} file type or size")
            data = source.read(limit + 1)
            final = os.fstat(source.fileno())
        if (
            len(data) != info.st_size or not data
            or (info.st_size, info.st_mtime_ns, info.st_ctime_ns)
            != (final.st_size, final.st_mtime_ns, final.st_ctime_ns)
        ):
            raise VerifyAnythingError(f"{label} file is empty or changed while being read")
        return data
    except OSError as exc:
        raise VerifyAnythingError(f"could not read {label} file") from exc


@dataclass(frozen=True, slots=True)
class EvidenceAttestation:
    """Signature bytes and the identities of their exact evidence and key."""

    run_id: str
    key_sha256: str
    signature: str

    def __post_init__(self):
        if not digest(self.run_id) or not digest(self.key_sha256):
            raise VerifyAnythingError("invalid evidence or public-key digest in attestation")
        if type(self.signature) is not str or re.fullmatch("[0-9a-f]{128}", self.signature) is None:
            raise VerifyAnythingError("invalid Ed25519 signature encoding")

    def to_dict(self) -> dict:
        return {
            "schema_version": 1,
            "algorithm": "Ed25519",
            "run_id": self.run_id,
            "key_sha256": self.key_sha256,
            "signature": self.signature,
        }

    @classmethod
    def from_dict(cls, document: dict) -> "EvidenceAttestation":
        fields(document, ("schema_version", "algorithm", "run_id", "key_sha256", "signature"))
        if type(document["schema_version"]) is not int or document["schema_version"] != 1:
            raise VerifyAnythingError("unsupported attestation schema version")
        if document["algorithm"] != "Ed25519":
            raise VerifyAnythingError("unsupported attestation algorithm")
        return cls(document["run_id"], document["key_sha256"], document["signature"])

    @classmethod
    def load(cls, path: str | Path) -> "EvidenceAttestation":
        """Read bounded JSON from a detached attestation file."""
        return cls.from_dict(read_json(_read_small_file(path, _MAX_ATTESTATION_BYTES, "attestation")))


def _load_key(pem: bytes, *, private=False, password: bytes | None = None):
    try:
        from cryptography.exceptions import UnsupportedAlgorithm
        from cryptography.hazmat.primitives import serialization
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey
    except ImportError as exc:
        raise VerifyAnythingError("install the verify-anything signing extra to use Ed25519") from exc

    if type(pem) is not bytes or not 1 <= len(pem) <= _MAX_PEM_BYTES:
        raise VerifyAnythingError("expected a bounded Ed25519 PEM key")
    try:
        if private:
            key = serialization.load_pem_private_key(pem, password=password)
            expected = Ed25519PrivateKey
        else:
            key = serialization.load_pem_public_key(pem)
            expected = Ed25519PublicKey
    except (TypeError, ValueError, UnsupportedAlgorithm) as exc:
        raise VerifyAnythingError("could not load Ed25519 PEM key") from exc
    if not isinstance(key, expected):
        raise VerifyAnythingError("expected an Ed25519 key")
    return key


def _message(run_id: str, key_sha256: str) -> bytes:
    return _DOMAIN + bytes.fromhex(run_id) + bytes.fromhex(key_sha256)


def attest_evidence(
    store: EvidenceStore, run_id: str, *, private_key_pem: bytes, password: bytes | None = None,
    checkers=None,
) -> EvidenceAttestation:
    """Re-check the evidence under the current local policy, then sign its exact identity."""
    if not digest(run_id):
        raise VerifyAnythingError("invalid expected evidence run ID")
    key = _load_key(private_key_pem, private=True, password=password)
    store.replay(run_id, checkers=checkers)
    fingerprint = sha256(key.public_key().public_bytes_raw())
    signature = key.sign(_message(run_id, fingerprint))
    return EvidenceAttestation(run_id, fingerprint, signature.hex())


def verify_attestation(
    attestation: EvidenceAttestation, *, expected_run_id: str, trusted_public_key_pem: bytes,
) -> None:
    """Authenticate the pinned run identity with an independently supplied public key."""
    if not digest(expected_run_id) or not isinstance(attestation, EvidenceAttestation):
        raise VerifyAnythingError("expected an attestation and a valid pinned run ID")
    if attestation.run_id != expected_run_id:
        raise VerifyAnythingError("attestation belongs to a different evidence run")
    key = _load_key(trusted_public_key_pem)
    from cryptography.exceptions import InvalidSignature

    fingerprint = sha256(key.public_bytes_raw())
    if attestation.key_sha256 != fingerprint:
        raise VerifyAnythingError("attestation public-key digest differs from the trusted key")
    try:
        key.verify(bytes.fromhex(attestation.signature), _message(expected_run_id, fingerprint))
    except InvalidSignature as exc:
        raise VerifyAnythingError("evidence attestation signature is invalid") from exc


def replay_attested_evidence(
    store: EvidenceStore, expected_run_id: str, *, attestation: EvidenceAttestation,
    trusted_public_key_pem: bytes, checkers=None,
) -> Result:
    """Verify signer and exact run ID before opening or replaying a stored bundle."""
    verify_attestation(
        attestation, expected_run_id=expected_run_id, trusted_public_key_pem=trusted_public_key_pem,
    )
    return store.replay(expected_run_id, checkers=checkers)
