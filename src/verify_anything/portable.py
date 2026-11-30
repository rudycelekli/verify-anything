"""Authenticate and replay a portable, bounded evidence archive without extraction."""

from contextlib import contextmanager, nullcontext
from dataclasses import dataclass
import os
from pathlib import Path
import stat
import struct
from typing import Literal
from uuid import uuid4
from zipfile import BadZipFile, ZIP_STORED, ZipFile, ZipInfo

from .common import VerifyAnythingError, canonical_json, digest, read_json
from .contract import _MAX_LIMITS
from .engine import Result
from .evidence import EvidenceStore, _MAX_MANIFEST, _decode_manifest, _directory, _replay_loaded
from .signing import EvidenceAttestation, _MAX_ATTESTATION_BYTES, verify_attestation


_ATTESTATION = "attestation.json"
_MANIFEST = "manifest.json"
_BLOB_PREFIX = "blobs/"
_END = struct.Struct("<4s4H2IH")
_LOCAL = struct.Struct("<4s5H3I2H")
_CENTRAL_BYTES = 46
_MAX_MEMBERS = 2 + 2 * _MAX_LIMITS["max_files"]
_MAX_NAME_BYTES = len(_BLOB_PREFIX) + 64
_MAX_BLOB_BYTES = 2 * _MAX_LIMITS["max_total_bytes"]
_MAX_ARCHIVE = (
    _MAX_MANIFEST + _MAX_ATTESTATION_BYTES + _MAX_BLOB_BYTES
    + _MAX_MEMBERS * (_LOCAL.size + _CENTRAL_BYTES + 2 * _MAX_NAME_BYTES) + _END.size
)


@dataclass(frozen=True, slots=True)
class PortableReplay:
    """A replayed result, authenticated envelope, and explicit revocation policy."""

    result: Result
    attestation: EvidenceAttestation
    revocation_policy: Literal["unchecked", "selected_local_store"]

    def to_dict(self) -> dict:
        return self.result.to_dict() | {"authentication": {
            "algorithm": "Ed25519",
            "run_id": self.attestation.run_id,
            "key_sha256": self.attestation.key_sha256,
            "revocation_policy": self.revocation_policy,
        }}


def _check_revocation(revocation):
    if revocation is not None and revocation() is not None:
        raise VerifyAnythingError("evidence run has been revoked")


def _write_member(archive, name, data):
    info = ZipInfo(name)
    info.create_system = 3
    info.external_attr = (stat.S_IFREG | 0o600) << 16
    archive.writestr(info, data, compress_type=ZIP_STORED)


def _snapshot_blobs(loaded):
    document, _, snapshots = loaded
    blobs = {}
    for name, snapshot in snapshots.items():
        if snapshot is None:
            continue
        for path, entry in snapshot.entries.items():
            if entry.data is not None:
                identity = document["snapshots"][name][path]["sha256"]
                blobs[identity] = entry.data
    return blobs


def _publish_archive(destination, manifest, attestation, blobs, revocation):
    temporary = f".verify-anything-portable-{uuid4().hex}"
    with _directory(destination.parent) as parent:
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW
        descriptor = os.open(temporary, flags, 0o600, dir_fd=parent)
        try:
            with os.fdopen(descriptor, "wb") as file:
                with ZipFile(file, "w", allowZip64=False) as archive:
                    _write_member(archive, _ATTESTATION, attestation)
                    _write_member(archive, _MANIFEST, manifest)
                    for identity, data in sorted(blobs.items()):
                        _write_member(archive, _BLOB_PREFIX + identity, data)
                file.flush()
                os.fsync(file.fileno())
            _check_revocation(revocation)
            try:
                os.link(
                    temporary, destination.name, src_dir_fd=parent, dst_dir_fd=parent, follow_symlinks=False,
                )
            except FileExistsError as exc:
                raise VerifyAnythingError("portable evidence destination already exists") from exc
        finally:
            os.unlink(temporary, dir_fd=parent)
        os.fsync(parent)


def export_portable_evidence(
    store: EvidenceStore, expected_run_id: str, destination: str | Path, *,
    attestation: EvidenceAttestation, trusted_public_key_pem: bytes, checkers=None,
) -> Path:
    """Replay authenticated local evidence and publish a new portable archive exclusively."""
    verify_attestation(
        attestation, expected_run_id=expected_run_id, trusted_public_key_pem=trusted_public_key_pem,
    )
    if not isinstance(store, EvidenceStore):
        raise VerifyAnythingError("expected a local EvidenceStore")
    target = Path(destination).absolute()
    try:
        with store._with_evidence(expected_run_id) as (payload, read_blob, revocation):
            _check_revocation(revocation)
            loaded = _decode_manifest(payload, expected_run_id, read_blob)
            _replay_loaded(loaded, expected_run_id, checkers)
            _check_revocation(revocation)
            _publish_archive(target, payload, canonical_json(attestation.to_dict()), _snapshot_blobs(loaded), revocation)
    except OSError as exc:
        raise VerifyAnythingError("portable evidence could not be written") from exc
    return target


def _fingerprint(file):
    info = os.fstat(file.fileno())
    if not stat.S_ISREG(info.st_mode) or not _END.size <= info.st_size <= _MAX_ARCHIVE:
        raise VerifyAnythingError("invalid portable evidence file type or size")
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


@contextmanager
def _open_archive(path):
    if not hasattr(os, "O_NOFOLLOW"):
        raise VerifyAnythingError("portable evidence requires POSIX file access")
    flags = os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW
    with os.fdopen(os.open(path, flags), "rb", buffering=0) as source:
        original = _fingerprint(source)
        yield source, original[2]
        if _fingerprint(source) != original:
            raise VerifyAnythingError("portable evidence changed during replay")


def _zip_directory(source, size):
    source.seek(size - min(size, _END.size + 20))
    tail = source.read(_END.size + 20)
    if len(tail) < _END.size or (len(tail) == _END.size + 20 and tail.startswith(b"PK\x06\x07")):
        raise VerifyAnythingError("invalid portable ZIP directory")
    signature, disk, central_disk, on_disk, count, length, offset, comment = _END.unpack(tail[-_END.size:])
    if (
        signature != b"PK\x05\x06" or disk or central_disk or comment or on_disk != count
        or not 2 <= count <= _MAX_MEMBERS or not 0 < offset
        or not count * _CENTRAL_BYTES <= length <= count * (_CENTRAL_BYTES + _MAX_NAME_BYTES)
        or offset + length != size - _END.size
    ):
        raise VerifyAnythingError("invalid portable ZIP directory")
    return count, offset, length


class _ZipView:
    """Keep stdlib ZIP reads bounded even if a file changes after preflight."""

    def __init__(self, source, size, read_limit):
        self.source = source
        self.size = size
        self.read_limit = read_limit

    def tell(self):
        return self.source.tell()

    def seek(self, offset, whence=os.SEEK_SET):
        if whence == os.SEEK_END:
            return self.source.seek(self.size + offset)
        return self.source.seek(offset, whence)

    def seekable(self):
        return True

    def read(self, requested=-1):
        remaining = self.size - self.tell()
        size = remaining if requested < 0 else requested
        if remaining < 0 or not 0 <= size <= self.read_limit:
            raise VerifyAnythingError("portable ZIP read exceeds its bounds")
        return self.source.read(min(size, remaining))


def _zip_reader(view):
    try:
        return ZipFile(view, "r", allowZip64=False)
    except NotImplementedError as exc:
        raise VerifyAnythingError("portable ZIP format version is unsupported") from exc


def _members(archive, count, central_offset):
    members = archive.infolist()
    mapping = {}
    blob_bytes = 0
    if len(members) != count or archive.start_dir != central_offset:
        raise VerifyAnythingError("invalid portable ZIP member count or location")
    for info in members:
        name = info.filename
        if name in mapping:
            raise VerifyAnythingError("duplicate portable ZIP member")
        if name == _ATTESTATION:
            maximum = _MAX_ATTESTATION_BYTES
        elif name == _MANIFEST:
            maximum = _MAX_MANIFEST
        elif name.startswith(_BLOB_PREFIX) and digest(name[len(_BLOB_PREFIX):]):
            maximum = _MAX_LIMITS["max_file_bytes"]
            blob_bytes += info.file_size
        else:
            raise VerifyAnythingError("unexpected portable ZIP member")
        if (
            info.orig_filename != name or info.compress_type != ZIP_STORED or info.flag_bits
            or info.extra or info.comment or info.volume or info.create_system != 3
            or not stat.S_ISREG(info.external_attr >> 16) or info.external_attr & 0x10
            or not 0 <= info.file_size == info.compress_size <= maximum
            or info.header_offset < 0 or info.header_offset >= central_offset
        ):
            raise VerifyAnythingError("invalid portable ZIP member type or size")
        mapping[name] = info
    if blob_bytes > _MAX_BLOB_BYTES or not {_ATTESTATION, _MANIFEST} <= mapping.keys():
        raise VerifyAnythingError("portable evidence has missing or oversized members")
    return mapping


def _check_layout(source, mapping, central_offset):
    offset = 0
    for info in sorted(mapping.values(), key=lambda member: member.header_offset):
        if offset != info.header_offset:
            raise VerifyAnythingError("portable ZIP member layout is invalid")
        source.seek(offset)
        header = source.read(_LOCAL.size)
        signature, _, flags, method, _, _, crc, compressed, size, name_bytes, extra = _LOCAL.unpack(header)
        if (
            signature != b"PK\x03\x04" or flags or method != ZIP_STORED or extra
            or crc != info.CRC or compressed != info.compress_size or size != info.file_size
            or name_bytes != len(info.filename)
            or source.read(name_bytes) != info.filename.encode("ascii")
        ):
            raise VerifyAnythingError("portable ZIP member header is inconsistent")
        offset += _LOCAL.size + name_bytes + size
    if offset != central_offset:
        raise VerifyAnythingError("portable ZIP member layout is invalid")


def _load_portable(archive, members, expected_run_id):
    seen = set()

    def read_blob(identity, size):
        name = _BLOB_PREFIX + identity
        member = members.get(name)
        if member is None or member.file_size != size:
            raise VerifyAnythingError("portable evidence has a missing or inconsistent blob")
        seen.add(name)
        return archive.read(member)

    loaded = _decode_manifest(archive.read(members[_MANIFEST]), expected_run_id, read_blob)
    if (seen | {_MANIFEST, _ATTESTATION}) != members.keys():
        raise VerifyAnythingError("portable evidence contains an unreferenced blob")
    return loaded


def replay_portable_evidence(
    source: str | Path, expected_run_id: str, *, trusted_public_key_pem: bytes,
    revocation_store: EvidenceStore | None = None, allow_unchecked_revocation: bool = False, checkers=None,
) -> PortableReplay:
    """Authenticate and replay a portable archive with an explicit revocation decision."""
    if not digest(expected_run_id):
        raise VerifyAnythingError("expected a valid pinned run ID")
    if (
        type(allow_unchecked_revocation) is not bool
        or (revocation_store is not None) == allow_unchecked_revocation
        or (revocation_store is not None and not isinstance(revocation_store, EvidenceStore))
    ):
        raise VerifyAnythingError("select one revocation policy or explicitly allow unchecked revocation")
    try:
        with _open_archive(source) as (file, size):
            count, central_offset, central_length = _zip_directory(file, size)
            view = _ZipView(file, size, central_length)
            with _zip_reader(view) as archive:
                members = _members(archive, count, central_offset)
                view.read_limit = _MAX_ATTESTATION_BYTES
                envelope = archive.read(members[_ATTESTATION])
                attestation = EvidenceAttestation.from_dict(read_json(envelope))
                verify_attestation(
                    attestation, expected_run_id=expected_run_id, trusted_public_key_pem=trusted_public_key_pem,
                )
                if canonical_json(attestation.to_dict()) != envelope:
                    raise VerifyAnythingError("portable attestation encoding is not canonical")
                policy = (
                    revocation_store._with_revocation_policy(expected_run_id)
                    if revocation_store is not None else nullcontext(None)
                )
                with policy as revocation:
                    _check_revocation(revocation)
                    _check_layout(file, members, central_offset)
                    view.read_limit = _MAX_MANIFEST
                    loaded = _load_portable(archive, members, expected_run_id)
                    result = _replay_loaded(loaded, expected_run_id, checkers)
                    _check_revocation(revocation)
                    return PortableReplay(
                        result, attestation, "selected_local_store" if revocation is not None else "unchecked",
                    )
    except (BadZipFile, OSError, EOFError, UnicodeError, struct.error) as exc:
        raise VerifyAnythingError("portable evidence is unavailable or unreadable") from exc
