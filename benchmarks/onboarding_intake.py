"""Import a participant's completed demo handoff into a private onboarding study."""

import argparse
from fcntl import LOCK_EX, LOCK_NB, flock
from io import BytesIO
import os
from pathlib import Path
import re
import stat
import sys
from tempfile import TemporaryDirectory
from zipfile import BadZipFile, ZIP_DEFLATED, ZIP_STORED, ZipFile
from zlib import error as CompressionError

from verify_anything import EvidenceStore
from verify_anything.common import canonical_json, digest, read_json, sha256, token
from verify_anything.demo import _demo_contract

from .onboarding_study import (
    _current_plan_write, _installation_matches, _load_study, _participant_files, _receipt_identity_matches,
    _receipt_in_attempt_window, _require_current_head, _verified_replay_window,
)
from .reviewer_manifest import private_path, private_root, read_bytes, require, sync_directory, write_bytes


_HEX = r"[0-9a-f]{64}"
_HANDOFF_FILE = re.compile(
    rf"(?:install\.json|replay\.json|demo-evidence/(?:{_HEX}/(?:manifest\.json|blobs/{_HEX})|_revocations/{_HEX}))"
)
_HANDOFF_DIRECTORY = re.compile(rf"demo-evidence(?:/(?:{_HEX}(?:/blobs)?|_revocations))?")
_HANDOFF_BYTES = 1_048_576
_HANDOFF_ENTRIES = 64


def _stage_bundle(destination, run_id, document, replay):
    bundle = destination / "evidence" / run_id
    blobs = bundle / "blobs"
    blobs.mkdir(mode=0o700, parents=True)
    saved = set()
    for snapshot in (replay.before, replay.after):
        for entry in snapshot.entries.values():
            if entry.data is not None:
                identity = sha256(entry.data)
                if identity not in saved:
                    write_bytes(blobs / identity, entry.data)
                    saved.add(identity)
    write_bytes(bundle / "manifest.json", canonical_json(document))
    for directory in (blobs, bundle, destination / "evidence"):
        sync_directory(directory)
    EvidenceStore(destination / "evidence").replay(run_id)


def _require_current_handoff(store, run_id):
    require(store.path.is_dir(), "handoff evidence store disappeared")
    require(store.revocation(run_id) is None, "handoff evidence run has been revoked")
    require(store.path.is_dir(), "handoff evidence store disappeared")


def _validate_handoff(source, *, store, study, platform, architecture, participant, attempt_start):
    install = read_bytes(private_path(source, "install.json"))
    output = read_bytes(private_path(source, "replay.json"))
    python = read_json(install)["environment"]["python_full_version"]
    run_id = read_json(output)["provenance"]["source_run_id"]
    require(token(python) and digest(run_id), "invalid installation interpreter or replay identity")
    document = store.read(run_id)
    require(_receipt_in_attempt_window(document["result"], attempt_start),
            "handoff demo started before enrollment or finished before it started")
    replay = store.replay(run_id)
    require(_receipt_identity_matches(document["result"], replay, platform, architecture, python, _demo_contract().sha256)
            and replay.before is not None and replay.after is not None,
            "handoff needs the packaged demo's accepted replay")
    pins = {"install_report_sha256": sha256(install), "replay_output_sha256": sha256(output), "run_id": run_id}
    row = pins | {"participant": participant, "python": python}
    require(_installation_matches(source, platform, architecture, row, study, path="install.json"),
            "handoff pip report differs from the frozen wheel, platform or delivery route")
    require(_verified_replay_window(source, platform, architecture, row, document["result"], replay,
                                    path="replay.json") is not None,
            "handoff replay output differs from the original receipt")
    return pins, install, output, document, replay


def intake(root, *, plan, plan_sha, participant, source=None):
    study, roster, frozen_at, enrolled, genesis_sha = _load_study(root, plan, plan_sha)
    require(frozen_at is not None and token(participant) and participant in roster,
            "handoff needs a participant on the frozen roster")
    _require_current_head(root, genesis_sha, plan, plan_sha)
    platform, architecture = roster[participant]
    attempt_start = frozen_at if enrolled is None else enrolled[participant]

    directory = private_path(root, "intake")
    destination = private_path(directory, participant)
    recovering = source is None
    if recovering:
        require(destination.is_dir(), "no published handoff exists for this participant")
        source = private_root(destination)
    else:
        source = source.resolve(strict=True)
        directory.mkdir(mode=0o700, exist_ok=True)
    private_root(directory)
    lock = os.open(private_path(directory, f".lock-{participant}"), os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    try:
        try:
            flock(lock, LOCK_EX | LOCK_NB)
        except BlockingIOError:
            require(False, "another handoff for this participant is being imported")
        evidence_name = "evidence" if recovering else "demo-evidence"
        store = EvidenceStore(private_path(source, evidence_name))
        pins, install, output, document, replay = _validate_handoff(
            source, store=store, study=study, platform=platform,
            architecture=architecture, participant=participant, attempt_start=attempt_start,
        )
        run_id = pins["run_id"]
        if not recovering and destination.exists():
            require(read_bytes(private_path(destination, "install.json")) == install
                    and read_bytes(private_path(destination, "replay.json")) == output,
                    "a different handoff is already imported for this participant")
            EvidenceStore(private_path(destination, "evidence")).replay(run_id)
            _require_current_handoff(store, run_id)
        elif not recovering:
            require(not any(private_path(root, name).exists() for name in _participant_files(root, participant)),
                    "participant already has manually filed evidence")
            with TemporaryDirectory(prefix=".handoff-", dir=directory) as temporary:
                staged = Path(temporary)
                write_bytes(staged / "install.json", install)
                write_bytes(staged / "replay.json", output)
                _stage_bundle(staged, run_id, document, replay)
                sync_directory(staged)
                with _current_plan_write(root, genesis_sha, plan, plan_sha):
                    _require_current_handoff(store, run_id)
                    os.rename(staged, destination)
                    sync_directory(directory)
                    sync_directory(root)
                return pins
        else:
            _require_current_handoff(store, run_id)
        _require_current_head(root, genesis_sha, plan, plan_sha)
        sync_directory(directory)
        sync_directory(root)
        return pins
    finally:
        os.close(lock)


def _unpack_archive(payload, destination):
    with ZipFile(BytesIO(payload)) as archive:
        members = archive.infolist()
        require(len(members) <= _HANDOFF_ENTRIES and sum(member.file_size for member in members) <= _HANDOFF_BYTES,
                "handoff ZIP exceeds the size or entry limit")
        paths = set()
        for member in members:
            directory = member.is_dir()
            name = member.filename.removesuffix("/") if directory else member.filename
            pattern = _HANDOFF_DIRECTORY if directory else _HANDOFF_FILE
            kind = stat.S_IFDIR if directory else stat.S_IFREG
            require(member.orig_filename == member.filename and pattern.fullmatch(name) is not None
                    and stat.S_IFMT(member.external_attr >> 16) in (0, kind) and name not in paths,
                    "handoff ZIP has an unexpected, duplicate, or non-regular path")
            require(not member.flag_bits & 1 and member.compress_type in (ZIP_STORED, ZIP_DEFLATED),
                    "handoff ZIP uses encryption or unsupported compression")
            paths.add(name)
        require({"install.json", "replay.json"} <= paths, "handoff ZIP is missing installation or replay output")
        for member in members:
            # Only canonical paths reach the private staging directory.
            target = destination / member.filename
            if member.is_dir():
                target.mkdir(mode=0o700, parents=True, exist_ok=True)
            else:
                target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
                write_bytes(target, archive.read(member))


def intake_archive(root, *, plan, plan_sha, participant, archive, archive_sha):
    require(digest(archive_sha) and archive.is_file(), "expected a handoff ZIP file and its SHA-256")
    with archive.open("rb") as handle:
        payload = handle.read(_HANDOFF_BYTES + 1)
    require(len(payload) <= _HANDOFF_BYTES and sha256(payload) == archive_sha, "handoff ZIP size or SHA-256 differs")
    with TemporaryDirectory(prefix=".archive-handoff-", dir=root) as temporary:
        source = Path(temporary)
        try:
            _unpack_archive(payload, source)
        except (BadZipFile, EOFError, NotImplementedError, RuntimeError, CompressionError) as error:
            raise ValueError(f"handoff ZIP could not be read: {error}") from error
        result = intake(root, plan=plan, plan_sha=plan_sha, participant=participant, source=source)
    return result | {"archive_sha256": archive_sha}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True)
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--source", type=Path, help="import the participant's handoff directory")
    action.add_argument("--archive", type=Path, help="import the participant's handoff ZIP")
    action.add_argument("--recover", action="store_true", help="revalidate a previously published handoff")
    parser.add_argument("--archive-sha256", help="expected SHA-256 for --archive")
    for name in ("plan", "plan-sha", "participant"):
        parser.add_argument(f"--{name}", required=True)
    args = parser.parse_args()
    if (args.archive is None) != (args.archive_sha256 is None):
        parser.error("--archive and --archive-sha256 are required together")
    try:
        root = private_root(args.root)
        options = {"plan": args.plan, "plan_sha": args.plan_sha, "participant": args.participant}
        result = (intake_archive(root, **options, archive=args.archive, archive_sha=args.archive_sha256)
                  if args.archive is not None else intake(root, **options, source=args.source))
        sys.stdout.buffer.write(canonical_json(result) + b"\n")
        return 0
    except (OSError, ValueError, KeyError, TypeError) as error:
        print(f"onboarding intake: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
