"""Atomic local evidence bundles addressed by their canonical manifest SHA-256."""

from contextlib import contextmanager
from datetime import datetime, timedelta
from errno import EACCES, EDQUOT, EEXIST, ELOOP, ENOSPC, ENOTDIR, ENOTEMPTY, EPERM, EROFS
import os
from pathlib import Path
import re
import shutil
import stat
from uuid import uuid4

from .checks import CheckStatus
from .common import VerifyAnythingError, canonical_json, digest, fields, read_json, relative_path, sha256, token
from .comparison_policy import ComparisonPolicyError, prepare_policy, transition_gate
from .contract import Contract, snapshot_limits
from .engine import CheckResult, Result, Verdict, _replay, _snapshot_policy, _verdict
from .snapshot import Entry, Snapshot

_MAX_MANIFEST = 33_554_432
_DIRECTORY = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | getattr(os, "O_NOFOLLOW", 0)
_MISSING_STORE = "evidence store does not exist. Check the evidence directory"
_MISSING_RUN = "run ID was not found in the selected evidence store"
_INCOMPLETE_BUNDLE = "evidence bundle is incomplete. A manifest or snapshot file is missing"
_WRITE_DIAGNOSTICS = {
    EACCES: "permission denied while writing the evidence store",
    EPERM: "permission denied while writing the evidence store",
    EEXIST: "a path needed by the evidence store already exists",
    ELOOP: "the evidence directory must be a real directory",
    ENOTDIR: "an evidence path component is not a directory",
    ENOSPC: "the filesystem has no space for the evidence",
    EDQUOT: "the filesystem quota for the evidence was exceeded",
    EROFS: "the evidence directory is on a read-only filesystem",
}


@contextmanager
def _directory(name, parent=None, *, missing=None):
    if not hasattr(os, "O_NOFOLLOW") or os.open not in os.supports_dir_fd:
        raise VerifyAnythingError("evidence access requires POSIX descriptor-relative operations")
    try:
        descriptor = os.open(name, _DIRECTORY, dir_fd=parent)
    except FileNotFoundError as error:
        if missing is None:
            raise
        raise VerifyAnythingError(missing) from error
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


def _bundle_resource(directory, name, maximum):
    try:
        return _resource(directory, name, maximum)
    except FileNotFoundError as error:
        raise VerifyAnythingError(_INCOMPLETE_BUNDLE) from error


def _write_file(directory, name, content):
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW
    with os.fdopen(os.open(name, flags, 0o600, dir_fd=directory), "wb") as file:
        file.write(content)
        file.flush()
        os.fsync(file.fileno())


def _restore(entries, read_blob, limits, cache):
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
            raw = read_blob(identity, size)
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


def _decode_manifest(payload, run_id, read_blob):
    """Validate the shared evidence format against bounded member reads."""
    if len(payload) > _MAX_MANIFEST or sha256(payload) != run_id:
        raise VerifyAnythingError("evidence manifest digest mismatch or size limit exceeded")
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
    snapshots = {
        key: _restore(entries, read_blob, limits, cache)
        for key, entries in document["snapshots"].items()
    }
    _validate_result(document["result"], contract, snapshots)
    return document, contract, snapshots


@contextmanager
def _bundle_reader(root, run_id):
    with (
        _directory(run_id, root, missing=_MISSING_RUN) as bundle,
        _directory("blobs", bundle, missing=_INCOMPLETE_BUNDLE) as blobs,
    ):
        payload = _bundle_resource(bundle, "manifest.json", _MAX_MANIFEST)
        yield payload, lambda digest_, size: _bundle_resource(blobs, digest_, size)


def _utc(value):
    if type(value) is not str or len(value) > 40:
        return False
    try:
        return datetime.fromisoformat(value).utcoffset() == timedelta(0)
    except ValueError:
        return False


def _validate_result(result, contract, snapshots):
    fields(result, (
        "schema_version", "execution_id", "verdict", "contract", "checks", "snapshots",
        "changed_paths", "missing_required_paths", "issues", "environment",
        "environment_sha256", "provenance", "started_at", "finished_at", "timing_ns",
    ))
    if (
        type(result["schema_version"]) is not int or result["schema_version"] != 1
        or type(result["execution_id"]) is not str
        or re.fullmatch("[0-9a-f]{32}", result["execution_id"]) is None
        or not _utc(result["started_at"]) or not _utc(result["finished_at"])
    ):
        raise VerifyAnythingError("invalid evidence execution identity or timestamps")
    declarations = contract.to_dict()
    contract_summary = {key: declarations[key] for key in ("id", "version", "family", "risk")}
    if result["contract"] != (contract_summary | {"sha256": contract.sha256}):
        raise VerifyAnythingError("evidence contract summary mismatch")
    if result["snapshots"] != {
        name: snapshot.sha256 if snapshot is not None else None
        for name, snapshot in snapshots.items()
    }:
        raise VerifyAnythingError("evidence snapshot digest mismatch")
    if result["issues"] != [
        f"{name}_observation_incomplete"
        for name in ("before", "after") if snapshots[name] is None
    ]:
        raise VerifyAnythingError("evidence observation issues mismatch")
    changed, missing, checks = _snapshot_policy(declarations, snapshots["before"], snapshots["after"])
    if result["changed_paths"] != list(changed) or result["missing_required_paths"] != list(missing):
        raise VerifyAnythingError("evidence snapshot policy mismatch")
    recorded = result["checks"]
    if (
        type(recorded) is not list or len(recorded) != len(declarations["checks"]) + len(checks)
        or canonical_json(recorded[:len(checks)]) != canonical_json([check.to_dict() for check in checks])
    ):
        raise VerifyAnythingError("evidence policy checks mismatch")
    for check, declaration in zip(recorded[len(checks):], declarations["checks"]):
        fields(check, ("id", "type", "version", "mandatory", "status", "code"))
        if (
            check["id"] != declaration["id"] or check["type"] != declaration["type"]
            or check["mandatory"] is not declaration["mandatory"]
            or not token(check["version"]) or not token(check["code"])
        ):
            raise VerifyAnythingError("invalid evidence check identity")
        try:
            status = CheckStatus(check["status"])
        except ValueError as exc:
            raise VerifyAnythingError("invalid evidence check status") from exc
        checks.append(CheckResult(
            check["id"], check["type"], check["version"], check["mandatory"], status, check["code"],
        ))
    if _verdict(checks).value != result["verdict"]:
        raise VerifyAnythingError("evidence verdict disagrees with its checks")
    environment = result["environment"]
    if (
        type(environment) is not dict or not all(type(value) is str for value in environment.values())
        or result["environment_sha256"] != sha256(canonical_json(environment))
    ):
        raise VerifyAnythingError("evidence environment digest mismatch")
    provenance = result["provenance"]
    session_fields = ("before_observation_finished_at", "after_observation_started_at")
    candidate_fields = (
        "candidate_image", "candidate_observer_image", "candidate_argv_sha256",
        "candidate_config_sha256", "candidate_status",
    )
    fields(provenance, ("observer", "engine"), (*session_fields, *candidate_fields))
    if (
        provenance["observer"] not in (
            "local-directory-snapshot/v1", "local-directory-session/v1", "docker-candidate/v1",
        )
        or not token(provenance["engine"]) or environment.get("engine") != provenance["engine"]
    ):
        raise VerifyAnythingError("invalid evidence provenance")
    if provenance["observer"] == "docker-candidate/v1":
        fields(provenance, ("observer", "engine", *candidate_fields))
        for name in ("candidate_image", "candidate_observer_image"):
            image = provenance[name]
            if type(image) is not str or not image.startswith("sha256:") or not digest(image[7:]):
                raise VerifyAnythingError("invalid observed Docker image ID")
        status = provenance["candidate_status"]
        complete = snapshots["before"] is not None and snapshots["after"] is not None
        if (
            not digest(provenance["candidate_argv_sha256"]) or not digest(provenance["candidate_config_sha256"])
            or not token(status) or (status == "completed") != complete
            or (snapshots["after"] is not None and snapshots["before"] is None)
        ):
            raise VerifyAnythingError("invalid candidate execution provenance")
    elif provenance["observer"] == "local-directory-session/v1":
        fields(provenance, ("observer", "engine"), session_fields)
        if any(not _utc(provenance.get(key)) for key in session_fields):
            raise VerifyAnythingError("invalid evidence observation timestamp")
    else:
        fields(provenance, ("observer", "engine"))
    timing = result["timing_ns"]
    fields(timing, ("total", "checks", "overhead"))
    if (
        any(type(value) is not int or value < 0 for value in timing.values())
        or timing["total"] != timing["checks"] + timing["overhead"]
    ):
        raise VerifyAnythingError("invalid evidence timing")


class EvidenceStore:
    """Private operator-owned local storage. Bundles include raw snapshot bytes."""

    def __init__(self, path: str | Path):
        self.path = Path(path).absolute()

    def write(self, result: Result) -> str:
        """Persist a bundle atomically and return its manifest SHA-256."""
        if not isinstance(result, Result):
            raise VerifyAnythingError("expected a verification Result")
        if result.observer == "evidence-replay/v1":
            raise VerifyAnythingError("persist the original observation, not a replay of its evidence")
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
        _validate_result(document["result"], result.contract, snapshots)
        payload = canonical_json(document)
        if len(payload) > _MAX_MANIFEST:
            raise VerifyAnythingError("evidence manifest size limit exceeded")
        run_id = sha256(payload)
        try:
            self.path.mkdir(mode=0o700, parents=True, exist_ok=True)
            with _directory(self.path) as root:
                temporary = f".staging-{uuid4().hex}"
                os.mkdir(temporary, mode=0o700, dir_fd=root)
                try:
                    with _directory(temporary, root) as staging:
                        os.mkdir("blobs", mode=0o700, dir_fd=staging)
                        with _directory("blobs", staging) as blobs:
                            self._write_blobs(blobs, snapshots)
                            os.fsync(blobs)
                        _write_file(staging, "manifest.json", payload)
                        os.fsync(staging)
                    try:
                        os.rename(temporary, run_id, src_dir_fd=root, dst_dir_fd=root)
                    except OSError as exc:
                        if exc.errno not in (EEXIST, ENOTEMPTY):
                            raise
                        self._load_from(root, run_id)
                    os.fsync(root)
                finally:
                    shutil.rmtree(temporary, dir_fd=root, ignore_errors=True)
            return run_id
        except OSError as exc:
            message = _WRITE_DIAGNOSTICS.get(exc.errno, "evidence could not be stored")
            raise VerifyAnythingError(message) from exc

    @staticmethod
    def _write_blobs(blobs, snapshots):
        seen = set()
        for snapshot in snapshots.values():
            if snapshot is None:
                continue
            for entry in snapshot.entries.values():
                if entry.data is None:
                    continue
                identity = entry.sha256
                if identity not in seen:
                    _write_file(blobs, identity, entry.data)
                    seen.add(identity)

    def _load(self, run_id):
        if not digest(run_id):
            raise VerifyAnythingError("expected a 64-character lowercase hexadecimal run ID")
        try:
            with _directory(self.path, missing=_MISSING_STORE) as root:
                return self._load_from(root, run_id)
        except OSError as exc:
            raise VerifyAnythingError("evidence is unavailable or unreadable") from exc

    @staticmethod
    def _load_from(root, run_id):
        with _bundle_reader(root, run_id) as (payload, read_blob):
            return _decode_manifest(payload, run_id, read_blob)

    @contextmanager
    def _with_evidence(self, run_id):
        """Keep evidence members and the revocation reader on the same store."""
        if not digest(run_id):
            raise VerifyAnythingError("invalid run ID")
        with _directory(self.path, missing=_MISSING_STORE) as root, _bundle_reader(root, run_id) as (payload, read_blob):
            yield payload, read_blob, lambda: self._revocation_from(root, run_id)

    @contextmanager
    def _with_revocation_policy(self, run_id):
        """Pin an explicitly selected existing store while checking policy."""
        if not digest(run_id):
            raise VerifyAnythingError("invalid run ID")
        with _directory(self.path) as root:
            yield lambda: self._revocation_from(root, run_id)

    def read(self, run_id: str) -> dict:
        """Return the original manifest after verifying its address and snapshot bytes."""
        document, _, _ = self._load(run_id)
        return document

    def inspect(self, run_id: str) -> dict:
        """Read a manifest and its current revocation from the same store."""
        if not digest(run_id):
            raise VerifyAnythingError("invalid run ID")
        try:
            with _directory(self.path, missing=_MISSING_STORE) as root:
                document, _, _ = self._load_from(root, run_id)
                return {
                    "run_id": run_id, "manifest": document,
                    "revocation": self._revocation_from(root, run_id),
                }
        except OSError as exc:
            raise VerifyAnythingError("evidence or its revocation policy is unreadable") from exc

    def replay(self, run_id: str, *, checkers=None) -> Result:
        """Re-evaluate a bundle and require agreement with its original decision."""
        if not digest(run_id):
            raise VerifyAnythingError("invalid run ID")
        try:
            with _directory(self.path, missing=_MISSING_STORE) as root:
                if self._revocation_from(root, run_id) is not None:
                    raise VerifyAnythingError("evidence run has been revoked")
                result = _replay_loaded(self._load_from(root, run_id), run_id, checkers)
                if self._revocation_from(root, run_id) is not None:
                    raise VerifyAnythingError("evidence run has been revoked")
                return result
        except OSError as exc:
            raise VerifyAnythingError("evidence or its revocation policy is unreadable") from exc

    def compare_contract(self, run_id: str, proposed: Contract, *, checkers=None) -> dict:
        """Compare two contract decisions on the saved snapshots without writing a receipt."""
        if not digest(run_id) or not isinstance(proposed, Contract):
            raise VerifyAnythingError("expected an evidence run ID and a proposed Contract")
        try:
            with _directory(self.path, missing=_MISSING_STORE) as root:
                return self._compare_contract_from(root, run_id, proposed, checkers)
        except OSError as exc:
            raise VerifyAnythingError("evidence or its revocation policy is unreadable") from exc

    def _compare_contract_from(self, root, run_id, proposed, checkers):
        self._require_unrevoked(root, run_id)
        original = _replay_loaded(self._load_from(root, run_id), run_id, checkers)
        if original.before is None or original.after is None:
            raise VerifyAnythingError("contract comparison requires both saved snapshots")
        old = original.contract.to_dict()
        new = proposed.to_dict()
        old_limits, new_limits = snapshot_limits(old), snapshot_limits(new)
        if any(old_limits[name] != new_limits[name] for name in ("max_files", "max_file_bytes", "max_total_bytes")):
            raise VerifyAnythingError("contract comparison requires the same observation limits")
        comparison = _replay(proposed, original.before, original.after, checkers, run_id)
        self._require_unrevoked(root, run_id)
        return _contract_comparison(run_id, original, comparison, old, new)

    def _require_unrevoked(self, root, run_id):
        if self._revocation_from(root, run_id) is not None:
            raise VerifyAnythingError("evidence run has been revoked")

    def compare_contracts(
        self, run_ids, proposed: Contract, *, checkers=None, preserve_verdicts: bool = False,
        expected_transitions: dict | None = None,
    ) -> dict:
        """Compare distinct receipts and optionally enforce an expected verdict policy."""
        if isinstance(run_ids, str) or not isinstance(proposed, Contract):
            raise VerifyAnythingError("expected evidence run IDs and a proposed Contract")
        identifiers = tuple(run_ids)
        if not identifiers or not all(digest(run_id) for run_id in identifiers) or len(set(identifiers)) != len(identifiers):
            raise VerifyAnythingError("expected one or more distinct evidence run IDs")
        if preserve_verdicts and expected_transitions is not None:
            raise ComparisonPolicyError("select either verdict preservation or expected transitions")
        policy = (prepare_policy(expected_transitions, identifiers, proposed)
                  if expected_transitions is not None else None)
        proposed.validate(checkers=checkers)
        rows = {}
        with _directory(self.path, missing=_MISSING_STORE) as root:
            for run_id in identifiers:
                try:
                    rows[run_id] = self._compare_contract_from(root, run_id, proposed, checkers)
                except (VerifyAnythingError, OSError) as error:
                    rows[run_id] = _comparison_error(run_id, error)
            for run_id, row in rows.items():
                if "error" in row:
                    continue
                try:
                    self._require_unrevoked(root, run_id)
                except (VerifyAnythingError, OSError) as error:
                    rows[run_id] = _comparison_error(run_id, error)
        report = _comparison_batch(proposed, list(rows.values()), preserve_verdicts=preserve_verdicts)
        if policy is not None:
            expected, policy_sha256 = policy
            report["gate"] = transition_gate(expected, policy_sha256, report["comparisons"], report["runs_unavailable"])
        return report

    def revoke(self, run_id: str, reason: str) -> dict:
        """Append one terminal revocation to the local trust ledger."""
        from .engine import _timestamp

        if type(reason) is not str or not reason.strip() or len(reason) > 1_024:
            raise VerifyAnythingError("revocation requires a reason of at most 1024 characters")
        if not digest(run_id):
            raise VerifyAnythingError("invalid run ID")
        event = {"schema_version": 1, "run_id": run_id, "reason": reason, "revoked_at": _timestamp()}
        try:
            with _directory(self.path, missing=_MISSING_STORE) as root:
                self._load_from(root, run_id)
                try:
                    os.mkdir("_revocations", mode=0o700, dir_fd=root)
                except FileExistsError:
                    pass
                with _directory("_revocations", root) as ledger:
                    os.fsync(root)
                    temporary = f".staging-{uuid4().hex}"
                    try:
                        _write_file(ledger, temporary, canonical_json(event))
                        try:
                            os.link(
                                temporary, run_id, src_dir_fd=ledger, dst_dir_fd=ledger,
                                follow_symlinks=False,
                            )
                        except FileExistsError as exc:
                            raise VerifyAnythingError("evidence run already revoked") from exc
                    finally:
                        try:
                            os.unlink(temporary, dir_fd=ledger)
                        except FileNotFoundError:
                            pass
                    os.fsync(ledger)
            return event
        except OSError as exc:
            raise VerifyAnythingError("revocation could not be stored") from exc

    def revocation(self, run_id: str) -> dict | None:
        """Read the operator's revocation for a run, if present."""
        if not digest(run_id):
            raise VerifyAnythingError("invalid run ID")
        try:
            with _directory(self.path) as root:
                return self._revocation_from(root, run_id)
        except FileNotFoundError:
            return None
        except OSError as exc:
            raise VerifyAnythingError("revocation ledger is unreadable") from exc

    @staticmethod
    def _revocation_from(root, run_id):
        try:
            with _directory("_revocations", root) as ledger:
                event = read_json(_resource(ledger, run_id, 8_192))
        except FileNotFoundError:
            return None
        fields(event, ("schema_version", "run_id", "reason", "revoked_at"))
        reason = event["reason"]
        if (
            type(event["schema_version"]) is not int or event["schema_version"] != 1
            or event["run_id"] != run_id or type(reason) is not str or not reason.strip()
            or len(reason) > 1_024 or not _utc(event["revoked_at"])
        ):
            raise VerifyAnythingError("invalid revocation event")
        return event


def _replay_loaded(loaded, run_id, checkers):
    document, contract, snapshots = loaded
    result = _replay(contract, snapshots["before"], snapshots["after"], checkers, run_id)
    previous, current = document["result"], result.to_dict()
    for field in ("contract", "verdict", "checks", "changed_paths", "missing_required_paths", "issues"):
        if previous[field] != current[field]:
            raise VerifyAnythingError(f"evidence replay disagrees on {field}")
    return result


def _contract_comparison(run_id, original, proposed, old, new):
    previous, candidate = original.to_dict(), proposed.to_dict()
    previous_checks = {row["id"]: row for row in previous["checks"]}
    candidate_checks = {row["id"]: row for row in candidate["checks"]}
    previous_definitions = {row["id"]: row for row in old["checks"]}
    candidate_definitions = {row["id"]: row for row in new["checks"]}
    changes = []
    for identifier in sorted(previous_checks.keys() | candidate_checks.keys()):
        before, after = previous_checks.get(identifier), candidate_checks.get(identifier)
        definition_changed = canonical_json(previous_definitions.get(identifier)) != canonical_json(candidate_definitions.get(identifier))
        if before != after or definition_changed:
            changes.append({"id": identifier, "definition_changed": definition_changed, "original": before, "proposed": after})
    fields = ("contract", "verdict", "missing_required_paths")
    return {
        "schema_version": 1, "source_run_id": run_id, "snapshots": previous["snapshots"],
        "engine": previous["provenance"]["engine"],
        "original": {key: previous[key] for key in fields},
        "proposed": {key: candidate[key] for key in fields},
        "changed_contract_fields": sorted(
            key for key in old.keys() | new.keys() if canonical_json(old.get(key)) != canonical_json(new.get(key))
        ),
        "check_changes": changes,
    }


def _comparison_error(run_id, error):
    message = str(error) if isinstance(error, VerifyAnythingError) else "evidence or its revocation policy is unreadable"
    return {"source_run_id": run_id, "error": {"code": "CONTRACT_COMPARISON_UNAVAILABLE", "message": message}}


def _comparison_batch(proposed, rows, *, preserve_verdicts):
    verdicts = tuple(verdict.value for verdict in Verdict)
    transitions = {original: dict.fromkeys(verdicts, 0) for original in verdicts}
    unavailable = 0
    for row in rows:
        if "error" in row:
            unavailable += 1
        else:
            transitions[row["original"]["verdict"]][row["proposed"]["verdict"]] += 1
    if any(counts["REJECTED"] for counts in transitions.values()):
        verdict = "REJECTED"
    elif unavailable or any(counts["INCONCLUSIVE"] for counts in transitions.values()):
        verdict = "INCONCLUSIVE"
    else:
        verdict = "ACCEPTED"
    report = {"schema_version": 1, "proposed_contract_sha256": proposed.sha256, "verdict": verdict,
              "runs_requested": len(rows), "runs_compared": len(rows) - unavailable, "runs_unavailable": unavailable,
              "transitions": transitions, "comparisons": rows}
    if preserve_verdicts:
        changed = sum(count for original, counts in transitions.items()
                      for proposed_verdict, count in counts.items() if original != proposed_verdict)
        if changed:
            status = "FAIL"
        elif unavailable:
            status = "INCONCLUSIVE"
        else:
            status = "PASS"
        report["gate"] = {"policy": "preserve-verdicts", "status": status, "verdicts_changed": changed}
    return report
