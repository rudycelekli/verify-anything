"""Persist one baseline attempt per frozen case for resumable operator runs."""

from contextlib import contextmanager
from fcntl import LOCK_EX, LOCK_NB, flock
import os
from pathlib import Path
from tempfile import TemporaryDirectory

from verify_anything.common import fields, read_json, sha256

from .protected_comparison import _observation
from .reviewer_manifest import private_path, private_root, read_bytes, require, write_document
from .run import canonical


def _save(path, document):
    with TemporaryDirectory(prefix=".checkpoint-write-", dir=path.parent) as temporary:
        staged = Path(temporary) / "record.json"
        write_document(staged, document)
        os.replace(staged, path)


@contextmanager
def checkpoint(directory, identity):
    directory.mkdir(mode=0o700, exist_ok=True)
    root = private_root(directory)
    lock = os.open(private_path(root, "run.lock"), os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    try:
        try:
            flock(lock, LOCK_EX | LOCK_NB)
        except BlockingIOError:
            require(False, "baseline checkpoint is already in use")
        record = private_path(root, "identity.json")
        if record.exists():
            require(read_json(read_bytes(record)) == identity, "baseline checkpoint identity differs from this run")
        else:
            require(all(item.name == "run.lock" or item.name.startswith(".checkpoint-write-") for item in root.iterdir()),
                    "checkpoint directory is not empty")
            _save(record, identity)
        yield Attempts(root, sha256(canonical(identity)))
    finally:
        os.close(lock)


class Attempts:
    def __init__(self, root, run_sha):
        self.root = root
        self.run_sha = run_sha

    def record(self, identifier, input_sha, execute):
        path = private_path(self.root, f"{identifier}.json")
        identity = {"run_sha256": self.run_sha, "case_id": identifier, "input_sha256": input_sha}
        if path.exists():
            previous = read_json(read_bytes(path))
            fields(previous, (*identity, "state"), ("observation",))
            require(all(previous[key] == value for key, value in identity.items()),
                    "baseline checkpoint refers to different frozen inputs")
            if previous["state"] == "complete":
                observation = previous.get("observation")
                fields(observation, ("verdict", "elapsed_ns"), ("error_kind",))
                return _observation(observation)
            require(previous["state"] == "started" and "observation" not in previous, "invalid checkpoint state")
            result = {"verdict": "ERROR", "error_kind": "interrupted", "elapsed_ns": 0}
        else:
            _save(path, identity | {"state": "started"})
            result = _observation(execute())
        _save(path, identity | {"state": "complete", "observation": result})
        return result
