"""Bounded, descriptor-relative reads of quiescent local directory trees."""

from dataclasses import dataclass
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

    def receipt(self):
        return {
            "kind": "directory" if self.data is None else "file",
            "mode": self.mode,
            **({"sha256": sha256(self.data), "size": len(self.data)} if self.data is not None else {}),
        }


@dataclass(frozen=True, slots=True)
class Snapshot:
    """Observed regular files and directories. The root itself is implicit."""

    entries: Mapping[str, Entry]

    def __post_init__(self):
        object.__setattr__(self, "entries", MappingProxyType(dict(self.entries)))

    def read(self, path: str) -> bytes | None:
        entry = self.entries.get(path)
        return entry.data if entry else None

    def manifest(self):
        return {path: entry.receipt() for path, entry in sorted(self.entries.items())}

    @property
    def sha256(self):
        return sha256(canonical_json(self.manifest()))


def _identity(info):
    return (info.st_dev, info.st_ino, info.st_mode, info.st_size, info.st_ctime_ns, info.st_mtime_ns)


def capture(root: Path, limits: dict) -> Snapshot:
    if not hasattr(os, "O_NOFOLLOW") or os.open not in os.supports_dir_fd:
        raise ObservationError("this platform lacks descriptor-relative observation")
    entries = {}
    total_bytes = 0
    directory_flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW

    def walk(directory, prefix, depth):
        nonlocal total_bytes
        if depth > 64:
            raise ObservationError("snapshot directory depth limit exceeded")
        initial = os.fstat(directory)
        with os.scandir(directory) as children:
            for child in children:
                if len(entries) >= limits["max_files"]:
                    raise ObservationError("snapshot entry limit exceeded")
                name = child.name
                path = relative_path(f"{prefix}{name}")
                info = child.stat(follow_symlinks=False)
                mode = stat.S_IMODE(info.st_mode)
                if stat.S_ISDIR(info.st_mode):
                    entries[path] = Entry(mode, None)
                    descriptor = os.open(name, directory_flags, dir_fd=directory)
                    try:
                        if _identity(info) != _identity(os.fstat(descriptor)):
                            raise ObservationError("directory changed during observation")
                        walk(descriptor, path + "/", depth + 1)
                    finally:
                        os.close(descriptor)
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
            walk(descriptor, "", 0)
        finally:
            os.close(descriptor)
        snapshot = Snapshot(entries)
        canonical_json(snapshot.manifest())
        return snapshot
    except ObservationError:
        raise
    except (OSError, VerifyAnythingError) as exc:
        raise ObservationError("directory or entry could not be observed safely") from exc
