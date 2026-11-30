"""Atomic local evidence bundles addressed by their canonical manifest SHA-256."""

from contextlib import contextmanager
import os
from pathlib import Path
import shutil
import stat
import tempfile

from .common import VerifyAnythingError, canonical_json, digest, fields, read_json, relative_path, sha256
from .contract import Contract, snapshot_limits
from .engine import Result, _replay
from .snapshot import Entry, Snapshot

_MAX_MANIFEST = 33_554_432
_DIRECTORY = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | getattr(os, "O_NOFOLLOW", 0)


@contextmanager
def _directory(name, parent=None):
    if not hasattr(os, "O_NOFOLLOW") or os.open not in os.supports_dir_fd:
        raise VerifyAnythingError("evidence access requires POSIX descriptor-relative operations")
    descriptor = os.open(name, _DIRECTORY, dir_fd=parent)
    try:
        yield descriptor
    finally:
        os.close(descriptor)


def _resource(directory, name, maximum):
    descriptor = os.open(name, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW, dir_fd=directory)
    with os.fdopen(descriptor, "rb") as source:
        info = os.fstat(source.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size > maximum:
            raise VerifyAnythingError("invalid evidence resource type or size")
        data = source.read(maximum + 1)
    if len(data) > maximum or len(data) != info.st_size:
        raise VerifyAnythingError("evidence resource changed during read")
    return data


def _write_file(path, content):
    with path.open("xb") as file:
        file.write(content)
        file.flush()
        os.fsync(file.fileno())


def _restore(entries, blobs, limits, cache):
    if entries is None:
        return None
    if type(entries) is not dict or len(entries) > limits["max_files"]:
        raise VerifyAnythingError("invalid evidence snapshot entries")
    result = {}
    total = 0
    for path, metadata in entries.items():
        relative_path(path)
        fields(metadata, ("kind", "mode"), ("size", "sha256"))
        mode = metadata["mode"]
        if type(mode) is not int or not 0 <= mode <= 0o7777:
            raise VerifyAnythingError("invalid evidence entry mode")
        if metadata["kind"] == "directory":
            fields(metadata, ("kind", "mode"))
            result[path] = Entry(mode, None)
            continue
        fields(metadata, ("kind", "mode", "size", "sha256"))
        size, identity = metadata["size"], metadata["sha256"]
        if (
            metadata["kind"] != "file" or not digest(identity) or type(size) is not int
            or not 0 <= size <= limits["max_file_bytes"] or total + size > limits["max_total_bytes"]
        ):
            raise VerifyAnythingError("invalid evidence blob descriptor")
        if identity not in cache:
            raw = _resource(blobs, identity, size)
            if sha256(raw) != identity:
                raise VerifyAnythingError("evidence blob digest mismatch")
            cache[identity] = raw
        data = cache[identity]
        if len(data) != size:
            raise VerifyAnythingError("evidence blob size mismatch")
        result[path] = Entry(mode, data)
        total += size
    for path in result:
        parent, _, _ = path.rpartition("/")
        if parent and (parent not in result or result[parent].data is not None):
            raise VerifyAnythingError("evidence snapshot hierarchy is incomplete")
    return Snapshot(result)


class EvidenceStore:
    """Private operator-owned local storage. Bundles include raw snapshot bytes."""

    def __init__(self, path: str | Path):
        self.path = Path(path).absolute()

    def write(self, result: Result) -> str:
        """Persist a bundle atomically and return its manifest SHA-256."""
        if not isinstance(result, Result):
            raise VerifyAnythingError("expected a verification Result")
        snapshots = {"before": result.before, "after": result.after}
        document = {
            "schema_version": 1,
            "contract": result.contract.to_dict(),
            "result": result.to_dict(),
            "snapshots": {
                name: snapshot.manifest() if snapshot is not None else None
                for name, snapshot in snapshots.items()
            },
        }
        payload = canonical_json(document)
        if len(payload) > _MAX_MANIFEST:
            raise VerifyAnythingError("evidence manifest size limit exceeded")
        run_id = sha256(payload)
        temporary = None
        try:
            self.path.mkdir(mode=0o700, parents=True, exist_ok=True)
            with _directory(self.path):
                temporary = Path(tempfile.mkdtemp(prefix=".staging-", dir=self.path))
                blobs = temporary / "blobs"
                blobs.mkdir(mode=0o700)
                seen = set()
                for snapshot in snapshots.values():
                    if snapshot is None:
                        continue
                    for entry in snapshot.entries.values():
                        if entry.data is None:
                            continue
                        identity = sha256(entry.data)
                        if identity not in seen:
                            _write_file(blobs / identity, entry.data)
                            seen.add(identity)
                _write_file(temporary / "manifest.json", payload)
                with _directory(blobs) as blob_directory, _directory(temporary) as staging_directory:
                    os.fsync(blob_directory)
                    os.fsync(staging_directory)
                # Rename is atomic for readers and never replaces an existing nonempty bundle.
                try:
                    temporary.rename(self.path / run_id)
                except OSError:
                    self.read(run_id)
                with _directory(self.path) as store_directory:
                    os.fsync(store_directory)
            return run_id
        except OSError as exc:
            raise VerifyAnythingError("evidence could not be stored") from exc
        finally:
            if temporary is not None:
                shutil.rmtree(temporary, ignore_errors=True)

    def _load(self, run_id):
        if not digest(run_id):
            raise VerifyAnythingError("expected a 64-character lowercase hexadecimal run ID")
        try:
            with _directory(self.path) as root, _directory(run_id, root) as bundle:
                payload = _resource(bundle, "manifest.json", _MAX_MANIFEST)
                if sha256(payload) != run_id:
                    raise VerifyAnythingError("evidence manifest digest mismatch")
                document = read_json(payload)
                if canonical_json(document) != payload:
                    raise VerifyAnythingError("evidence manifest encoding mismatch")
                fields(document, ("schema_version", "contract", "result", "snapshots"))
                if type(document["schema_version"]) is not int or document["schema_version"] != 1:
                    raise VerifyAnythingError("unsupported evidence schema_version")
                contract = Contract.from_dict(document["contract"])
                fields(document["snapshots"], ("before", "after"))
                limits = snapshot_limits(document["contract"])
                cache = {}
                with _directory("blobs", bundle) as blobs:
                    snapshots = {
                        key: _restore(entries, blobs, limits, cache)
                        for key, entries in document["snapshots"].items()
                    }
                result = document["result"]
                fields(result, (
                    "schema_version", "execution_id", "verdict", "contract", "checks", "snapshots",
                    "changed_paths", "missing_required_paths", "issues", "environment",
                    "environment_sha256", "provenance", "started_at", "finished_at", "timing_ns",
                ))
                if type(result["contract"]) is not dict or result["contract"].get("sha256") != contract.sha256:
                    raise VerifyAnythingError("evidence contract digest mismatch")
                if result["snapshots"] != {
                    name: snapshot.sha256 if snapshot is not None else None
                    for name, snapshot in snapshots.items()
                }:
                    raise VerifyAnythingError("evidence snapshot digest mismatch")
                if result["environment_sha256"] != sha256(canonical_json(result["environment"])):
                    raise VerifyAnythingError("evidence environment digest mismatch")
                return document, contract, snapshots
        except OSError as exc:
            raise VerifyAnythingError("evidence is unavailable or unreadable") from exc

    def read(self, run_id: str) -> dict:
        """Return the original manifest after verifying its address and snapshot bytes."""
        document, _, _ = self._load(run_id)
        return document

    def replay(self, run_id: str, *, checkers=None) -> Result:
        """Re-evaluate a bundle and require agreement with its original decision."""
        document, contract, snapshots = self._load(run_id)
        if self.revocation(run_id) is not None:
            raise VerifyAnythingError("evidence run has been revoked")
        result = _replay(contract, snapshots["before"], snapshots["after"], checkers)
        previous, current = document["result"], result.to_dict()
        for field in (
            "contract", "verdict", "checks", "changed_paths", "missing_required_paths", "issues",
        ):
            if previous[field] != current[field]:
                raise VerifyAnythingError(f"evidence replay disagrees on {field}")
        if self.revocation(run_id) is not None:
            raise VerifyAnythingError("evidence run has been revoked")
        return result

    def revoke(self, run_id: str, reason: str) -> dict:
        """Append one terminal revocation to the local trust ledger."""
        from .engine import _timestamp

        if type(reason) is not str or not reason.strip() or len(reason) > 1_024:
            raise VerifyAnythingError("revocation requires a reason of at most 1024 characters")
        self.read(run_id)
        event = {"schema_version": 1, "run_id": run_id, "reason": reason, "revoked_at": _timestamp()}
        directory = self.path / "_revocations"
        temporary = None
        try:
            directory.mkdir(mode=0o700, exist_ok=True)
            with _directory(directory) as parent:
                descriptor, name = tempfile.mkstemp(prefix=".staging-", dir=directory)
                temporary = Path(name)
                with os.fdopen(descriptor, "wb") as target:
                    target.write(canonical_json(event))
                    target.flush()
                    os.fsync(target.fileno())
                try:
                    os.link(temporary.name, run_id, src_dir_fd=parent, dst_dir_fd=parent)
                except FileExistsError as exc:
                    raise VerifyAnythingError("evidence run already revoked") from exc
                # The ledger is fail-closed while the staging hard link still exists.
                temporary.unlink()
                os.fsync(parent)
            return event
        except OSError as exc:
            raise VerifyAnythingError("revocation could not be stored") from exc
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)

    def revocation(self, run_id: str) -> dict | None:
        """Read the operator's revocation for a run, if present."""
        if not digest(run_id):
            raise VerifyAnythingError("invalid run ID")
        try:
            with _directory(self.path) as root, _directory("_revocations", root) as ledger:
                event = read_json(_resource(ledger, run_id, 8_192))
        except FileNotFoundError:
            return None
        except OSError as exc:
            raise VerifyAnythingError("revocation ledger is unreadable") from exc
        fields(event, ("schema_version", "run_id", "reason", "revoked_at"))
        if event["schema_version"] != 1 or event["run_id"] != run_id:
            raise VerifyAnythingError("invalid revocation event")
        return event
