"""Bounded, descriptor-relative reads of quiescent local directory trees."""

from dataclasses import dataclass, field
import os
from pathlib import Path
import stat
from types import MappingProxyType
from typing import Mapping

from .common import VerifyAnythingError, canonical_json, relative_path, sha256


class ObservationError(VerifyAnythingError):
    """A complete snapshot could not be observed."""


@dataclass(frozen=True, slots=True)
class Entry:
    mode: int
    data: bytes | None
    sha256: str | None = field(init=False, repr=False, compare=False)

    def __post_init__(self):
        if self.data is not None and not isinstance(self.data, bytes):
            raise TypeError("snapshot file contents must be immutable bytes")
        object.__setattr__(self, "sha256", sha256(self.data) if self.data is not None else None)

    def receipt(self):
        return {
            "kind": "directory" if self.data is None else "file",
            "mode": self.mode,
            **({"sha256": self.sha256, "size": len(self.data)} if self.data is not None else {}),
        }


@dataclass(frozen=True, slots=True)
class Snapshot:
    """Observed regular files and directories. The root itself is implicit."""

    entries: Mapping[str, Entry]
    root_identity: tuple[int, int] | None = None
    sha256: str = field(init=False, repr=False, compare=False)

    def __post_init__(self):
        object.__setattr__(self, "entries", MappingProxyType(dict(self.entries)))
        object.__setattr__(self, "sha256", sha256(canonical_json(self.manifest())))

    def read(self, path: str) -> bytes | None:
        entry = self.entries.get(path)
        return entry.data if entry else None

    def manifest(self):
        return {path: entry.receipt() for path, entry in sorted(self.entries.items())}


def _identity(info):
    return (
        info.st_dev, info.st_ino, info.st_mode, info.st_nlink,
        info.st_size, info.st_ctime_ns, info.st_mtime_ns,
    )


def capture(root: Path, limits: dict) -> Snapshot:
    if not hasattr(os, "O_NOFOLLOW") or os.open not in os.supports_dir_fd:
        raise ObservationError("this platform lacks descriptor-relative observation")
    entries = {}
    identities = {}
    total_bytes = 0
    directory_flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW

    def walk(directory, prefix, depth, root_device, *, confirm=False):
        nonlocal total_bytes
        if depth > 64:
            raise ObservationError("snapshot directory depth limit exceeded")
        initial = os.fstat(directory)
        with os.scandir(directory) as children:
            for child in children:
                name = child.name
                path = relative_path(f"{prefix}{name}")
                info = child.stat(follow_symlinks=False)
                if info.st_dev != root_device:
                    raise ObservationError("entry crosses a filesystem boundary")
                if confirm:
                    if identities.pop(path, None) != _identity(info):
                        raise ObservationError("entry changed during observation")
                else:
                    if len(entries) >= limits["max_files"]:
                        raise ObservationError("snapshot entry limit exceeded")
                    identities[path] = _identity(info)
                mode = stat.S_IMODE(info.st_mode)
                if stat.S_ISDIR(info.st_mode):
                    if not confirm:
                        entries[path] = Entry(mode, None)
                    descriptor = os.open(name, directory_flags, dir_fd=directory)
                    try:
                        if _identity(info) != _identity(os.fstat(descriptor)):
                            raise ObservationError("directory changed during observation")
                        walk(descriptor, path + "/", depth + 1, root_device, confirm=confirm)
                    finally:
                        os.close(descriptor)
                    continue
                if confirm:
                    continue
                if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                    raise ObservationError("unsupported snapshot entry type")
                budget = min(limits["max_file_bytes"], limits["max_total_bytes"] - total_bytes)
                if info.st_size > budget:
                    raise ObservationError("snapshot byte limit exceeded")
                flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
                with os.fdopen(os.open(name, flags, dir_fd=directory), "rb") as file:
                    if _identity(info) != _identity(os.fstat(file.fileno())):
                        raise ObservationError("file changed during observation")
                    data = file.read(budget + 1)
                    if len(data) > budget or len(data) != info.st_size:
                        raise ObservationError("snapshot byte limit exceeded or file changed")
                    if _identity(info) != _identity(os.fstat(file.fileno())):
                        raise ObservationError("file changed during observation")
                total_bytes += len(data)
                entries[path] = Entry(mode, data)
        if _identity(initial) != _identity(os.fstat(directory)):
            raise ObservationError("directory changed during observation")

    try:
        descriptor = os.open(root, directory_flags)
        try:
            initial = os.fstat(descriptor)
            walk(descriptor, "", 0, initial.st_dev)
            # Check metadata again after all bytes have been collected. A child that
            # changed after its first read cannot silently leave a mixed snapshot.
            walk(descriptor, "", 0, initial.st_dev, confirm=True)
            if (
                identities or _identity(initial) != _identity(os.fstat(descriptor))
                or _identity(initial) != _identity(os.stat(root, follow_symlinks=False))
            ):
                raise ObservationError("snapshot root or entries changed during observation")
        finally:
            os.close(descriptor)
        return Snapshot(entries, (initial.st_dev, initial.st_ino))
    except ObservationError:
        raise
    except (OSError, VerifyAnythingError) as exc:
        raise ObservationError("directory or entry could not be observed safely") from exc
