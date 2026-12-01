"""Score observer-recorded first-use attempts against a preregistered roster."""

import argparse
from collections import Counter
from contextlib import contextmanager
from datetime import datetime
from fcntl import LOCK_EX, LOCK_NB, LOCK_SH, flock
from math import ceil, isfinite
import os
from pathlib import Path
from statistics import median
import sys
from urllib.parse import urlsplit

from verify_anything import EvidenceStore, Verdict, VerifyAnythingError, __version__
from verify_anything.common import canonical_json, digest, fields, read_json, sha256, token
from verify_anything.demo import _demo_contract

from .reviewer_manifest import (
    now, private_path, private_root, read_bytes, replace_document, require, require_untracked_root,
    sync_directory, verify_installed_wheel, write_bytes, write_document,
)
from .reviewer_manifest import parse_utc as _utc
from .run import binomial_diagnostic


PLATFORMS = {"Linux": "Linux", "macOS": "Darwin"}
ARCHITECTURES = ("x86_64", "arm64")
DEADLINE_SECONDS = 300
MINIMUM_ATTEMPTS = 30
TIMED_STUDY_SCHEMA = 3
ARCHITECTURE_STUDY_SCHEMA = 4
ROLLING_STUDY_SCHEMA = 5
CAPTURE_ISSUES = ("install_unverified", "replay_output_unverified")
TIMING_PHASES = ("quick_start_to_demo", "demo", "demo_to_replay", "replay", "replay_to_observer_stop", "total")


def _architecture(value):
    if type(value) is not str:
        return None
    return {"x86_64": "x86_64", "amd64": "x86_64", "arm64": "arm64", "aarch64": "arm64"}.get(value.lower())


def _wheel_url(url, *, public):
    if type(url) is not str or any(character.isspace() or ord(character) < 32 for character in url):
        return False
    parsed = urlsplit(url)
    if "?" in url or "#" in url or not parsed.path.startswith("/") or not parsed.path.endswith(".whl"):
        return False
    if public:
        return parsed.scheme == "https" and bool(parsed.hostname) and parsed.username is None
    return parsed.scheme == "file" and parsed.netloc in ("", "localhost")


def _read_pinned(root, path, expected):
    return read_json(_pinned_bytes(root, path, expected))


def _pinned_bytes(root, path, expected):
    contents = read_bytes(private_path(root, path))
    require(digest(expected) and sha256(contents) == expected, "study input SHA-256 differs from its pin")
    return contents


def _plan(raw, *, frozen=False):
    required = ("schema_version", "study_id", "classification", "delivery_route", "wheel", "roster")
    rolling = isinstance(raw, dict) and raw.get("schema_version") == ROLLING_STUDY_SCHEMA
    fields(raw, required + (("enrollment_targets",) if rolling else ())
           + (("frozen_at", "protocol") if frozen else ())
           + (("parent_plan",) if rolling and frozen else ()))
    version = raw["schema_version"]
    require(type(version) is int and version in (1, 2, TIMED_STUDY_SCHEMA, ARCHITECTURE_STUDY_SCHEMA, ROLLING_STUDY_SCHEMA),
            "unsupported study schema")
    require(token(raw["study_id"]), "invalid study ID")
    require(raw["classification"] in ("synthetic-validation", "observer-recorded"), "invalid study classification")
    require(raw["delivery_route"] in ("public-download", "supplied-wheel"), "invalid cohort delivery route")
    public = raw["delivery_route"] == "public-download"
    wheel = raw["wheel"]
    fields(wheel, ("path", "sha256") + (("public_source",) if version >= 2 and public else ()))
    require(type(wheel["path"]) is str and wheel["path"].endswith(".whl") and digest(wheel["sha256"]),
            "invalid study wheel pin")
    if version >= 2 and public:
        source = wheel["public_source"]
        fields(source, ("url", "is_direct"))
        try:
            valid_source = _wheel_url(source["url"], public=True)
        except ValueError:
            valid_source = False
        require(valid_source and type(source["is_direct"]) is bool, "invalid public wheel source")
    require(type(raw["roster"]) is list and (rolling or raw["roster"]), "study roster must be a nonempty list")
    roster = {}
    for row in raw["roster"]:
        fields(row, ("participant", "platform") + (("architecture",) if version >= ARCHITECTURE_STUDY_SCHEMA else ()))
        participant = row["participant"]
        require(token(participant) and participant not in roster, "invalid or duplicate roster participant")
        require(type(row["platform"]) is str and row["platform"] in PLATFORMS, "invalid study platform")
        architecture = row.get("architecture")
        if version >= ARCHITECTURE_STUDY_SCHEMA:
            require(architecture in ARCHITECTURES, "invalid study architecture")
        roster[participant] = (row["platform"], architecture)
    if rolling:
        targets = raw["enrollment_targets"]
        fields(targets, tuple(PLATFORMS))
        require(all(type(count) is int and count >= MINIMUM_ATTEMPTS for count in targets.values()),
                "rolling enrollment needs targets of at least 30 for each operating system")
        counts = Counter(platform for platform, _ in roster.values())
        require(all(counts[platform] <= targets[platform] for platform in PLATFORMS),
                "rolling enrollment exceeds the frozen operating-system targets")
        require(len(roster) == len({participant.casefold() for participant in roster}),
                "rolling enrollment repeats a participant ID")
    return roster


def freeze_plan(root, *, draft, protocol, out):
    plan = read_json(read_bytes(private_path(root, draft)))
    _plan(plan)
    if plan["classification"] == "observer-recorded":
        require_untracked_root(root)
        require(plan["schema_version"] in (ARCHITECTURE_STUDY_SCHEMA, ROLLING_STUDY_SCHEMA),
                "new observed studies require a timed schema version 4 or 5 plan with architecture")
    verify_installed_wheel(root, plan["wheel"])
    instructions = read_bytes(private_path(root, protocol))
    require(instructions.strip(), "study protocol must not be empty")
    return write_document(private_path(root, out), plan | {
        "frozen_at": now(),
        "protocol": {"path": protocol, "sha256": sha256(instructions)},
        **({"parent_plan": None} if plan["schema_version"] == ROLLING_STUDY_SCHEMA else {}),
    })


def _preregistration(root, study):
    try:
        frozen_at = _utc(study["frozen_at"])
    except ValueError as error:
        raise VerifyAnythingError("invalid UTC study freeze timestamp") from error
    protocol = study["protocol"]
    fields(protocol, ("path", "sha256"))
    instructions = _pinned_bytes(root, protocol["path"], protocol["sha256"])
    require(instructions.strip(), "study protocol must not be empty")
    return frozen_at


def _rolling_enrollment(root, study, frozen_at, plan_sha):
    enrolled = {}
    policy_fields = ("study_id", "classification", "delivery_route", "wheel", "protocol", "enrollment_targets")
    policy = {key: study[key] for key in policy_fields}
    while study["parent_plan"] is not None:
        reference = study["parent_plan"]
        fields(reference, ("path", "sha256"))
        parent = _read_pinned(root, reference["path"], reference["sha256"])
        _plan(parent, frozen=True)
        require(parent["schema_version"] == ROLLING_STUDY_SCHEMA
                and all(parent[key] == value for key, value in policy.items()),
                "rolling enrollment changed the frozen study policy")
        parent_frozen = _preregistration(root, parent)
        prior = parent["roster"]
        roster = study["roster"]
        require(parent_frozen < frozen_at and len(prior) < len(roster) and roster[:len(prior)] == prior,
                "rolling enrollment must append to the previous roster in chronological order")
        enrolled.update((row["participant"], frozen_at) for row in roster[len(prior):])
        study, frozen_at, plan_sha = parent, parent_frozen, reference["sha256"]
    enrolled.update((row["participant"], frozen_at) for row in study["roster"])
    return enrolled, plan_sha


def _same_extension(path, expected, parent_frozen):
    payload = read_bytes(path)
    existing = read_json(payload)
    _plan(existing, frozen=True)
    require({key: value for key, value in existing.items() if key != "frozen_at"} == expected
            and parent_frozen < _utc(existing["frozen_at"]) <= _utc(now()),
            "enrollment output exists with different inputs")
    return sha256(payload)


def _read_enrollment_head(head):
    if not head.exists():
        return None
    current = read_json(read_bytes(head))
    fields(current, ("path", "sha256"))
    require(digest(current["sha256"]) and type(current["path"]) is str, "invalid enrollment head")
    return current


def _study_output(root, name):
    destination = private_path(root, name)
    require(not destination.relative_to(root).parts[0].startswith(".enrollment-"),
            "study output must be outside enrollment state directories")
    return destination


@contextmanager
def _enrollment_lock(root, genesis_sha, mode):
    state = private_path(root, f".enrollment-{genesis_sha}")
    state.mkdir(mode=0o700, exist_ok=True)
    private_root(state)
    lock = os.open(private_path(state, "enrollment.lock"), os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    try:
        try:
            flock(lock, mode | LOCK_NB)
        except BlockingIOError:
            require(False, "another enrollment update or study publication is in progress")
        yield state
    finally:
        os.close(lock)


def extend_plan(root, *, plan, plan_sha, additions, out):
    study, _, frozen_at, _, genesis_sha = _load_study(root, plan, plan_sha)
    require(genesis_sha is not None and frozen_at is not None,
            "enrollment extension requires a frozen schema version 5 plan")
    new = read_json(read_bytes(private_path(root, additions)))
    require(type(new) is list and new, "enrollment additions must be a nonempty roster array")
    previous = {"path": plan, "sha256": plan_sha}
    extension = study | {"roster": study["roster"] + new, "parent_plan": previous}
    extension.pop("frozen_at")
    destination = _study_output(root, out)
    with _enrollment_lock(root, genesis_sha, LOCK_EX) as state:
        head = private_path(state, "head.json")
        current = _read_enrollment_head(head)
        if current is not None:
            if current != previous:
                require(current["path"] == out, f"enrollment parent is stale. Use {current['path']} as the next parent")
                recovered = _same_extension(destination, extension, frozen_at)
                require(recovered == current["sha256"], "published enrollment differs from its head")
                sync_directory(state)
                sync_directory(root)
                return recovered
        if destination.exists():
            pin = _same_extension(destination, extension, frozen_at)
        else:
            instant = now()
            require(frozen_at < _utc(instant), "new enrollment time must follow the previous plan")
            extended = extension | {"frozen_at": instant}
            _plan(extended, frozen=True)
            pin = write_document(destination, extended)
        sync_directory(destination.parent)
        replace_document(head, {"path": out, "sha256": pin})
        sync_directory(root)
        return pin


def _observations(raw, roster):
    require(type(raw) is list, "study observations must be a list")
    observations, used_evidence = {}, set()
    for row in raw:
        fields(row, ("participant", "status", "elapsed_seconds", "assisted", "python", "wheel_sha256", "run_id"),
               ("failure_stage", "install_report_sha256", "replay_output_sha256", "started_at", "finished_at",
                "capture_issue"))
        participant = row["participant"]
        require(token(participant) and participant in roster and participant not in observations,
                "duplicate or unregistered observation participant")
        elapsed = row["elapsed_seconds"]
        require(type(elapsed) in (int, float) and 0 <= elapsed and (type(elapsed) is int or isfinite(elapsed)),
                "invalid observed duration")
        require(type(row["assisted"]) is bool, "assisted must be a boolean")
        require(row["status"] in ("completed", "failed", "abandoned"), "invalid observation status")
        for key, valid in (("python", token), ("wheel_sha256", digest), ("run_id", digest)):
            require(row[key] is None or valid(row[key]), f"invalid observation {key}")
        for key in ("install_report_sha256", "replay_output_sha256"):
            if key in row:
                require(digest(row[key]), f"invalid observation {key}")
        if row["status"] == "completed":
            require("failure_stage" not in row, "completed observation cannot have a failure stage")
            if "capture_issue" in row:
                require(row["capture_issue"] in CAPTURE_ISSUES, "invalid evidence capture issue")
            else:
                require(all(row[key] is not None for key in ("python", "wheel_sha256", "run_id")),
                        "completed observation needs installation and replay identity")
        else:
            require(token(row.get("failure_stage")) and "capture_issue" not in row,
                    "incomplete observation needs a failure stage")
        if row["run_id"] is not None:
            require(row["run_id"] not in used_evidence, "reused study evidence run ID")
            used_evidence.add(row["run_id"])
        observations[participant] = row
    return observations


def _capture_artifact(root, path, row, field):
    payload = read_bytes(private_path(root, path))
    row[field] = sha256(payload)
    return read_json(payload)


def _participant_files(root, participant):
    prefix = f"intake/{participant}"
    if private_path(root, prefix).is_dir():
        return f"{prefix}/install.json", f"{prefix}/replay.json", f"{prefix}/evidence"
    return f"install-reports/{participant}.json", f"replay-outputs/{participant}.json", f"evidence/{participant}"


def _capture_row(root, original):
    row = {"python": None, "wheel_sha256": None, "run_id": None} | original
    if row["status"] != "completed":
        return row
    participant = row["participant"]
    try:
        install_path, replay_path, _ = _participant_files(root, participant)
    except (VerifyAnythingError, OSError):
        return row | {"capture_issue": "install_unverified"}
    try:
        report = _capture_artifact(root, install_path, row, "install_report_sha256")
        package, = report["install"]
        version = report["environment"]["python_full_version"]
        wheel_sha = package["download_info"]["archive_info"]["hashes"]["sha256"]
        require(token(version) and digest(wheel_sha), "invalid pip report identity")
        row.update(python=version, wheel_sha256=wheel_sha)
    except (KeyError, TypeError, ValueError, OSError):
        row["capture_issue"] = "install_unverified"
    try:
        report = _capture_artifact(root, replay_path, row, "replay_output_sha256")
        run_id = report["provenance"]["source_run_id"]
        require(digest(run_id), "invalid replay run ID")
        row["run_id"] = run_id
    except (KeyError, TypeError, ValueError, OSError):
        row.setdefault("capture_issue", "replay_output_unverified")
    return row


def _capture_draft(root, payload, roster):
    raw = read_json(payload)
    require(type(raw) is list, "draft observations must be a list")
    seen = set()
    for row in raw:
        fields(row, ("participant", "status", "elapsed_seconds", "assisted"), ("started_at", "finished_at", "failure_stage"))
        participant = row["participant"]
        require(token(participant) and participant in roster and participant not in seen,
                "duplicate or unregistered observation participant")
        seen.add(participant)
    captured = [_capture_row(root, row) for row in raw]
    return _observations(captured, roster)


def capture_observations(root, *, plan, plan_sha, draft, out):
    study, roster, _, _, genesis_sha = _load_study(root, plan, plan_sha)
    require("frozen_at" in study, "observation capture requires a frozen study plan")
    _require_current_head(root, genesis_sha, plan, plan_sha)
    captured = _capture_draft(root, read_bytes(private_path(root, draft)), roster)
    destination = _study_output(root, out)
    with _current_plan_write(root, genesis_sha, plan, plan_sha):
        return write_document(destination, list(captured.values()))


def _installation_matches(root, platform, architecture, row, study, *, path=None):
    try:
        name = path or _participant_files(root, row["participant"])[0]
        report = _read_pinned(root, name, row["install_report_sha256"])
        if report["version"] != "1" or type(report["install"]) is not list or len(report["install"]) != 1:
            return False
        package = report["install"][0]
        environment = report["environment"]
        valid_identity = (
            package["metadata"]["name"] == "verify-anything"
            and package["metadata"]["version"] == __version__
            and package["requested"] is True and package["is_yanked"] is False
            and package["download_info"]["archive_info"]["hashes"]["sha256"] == study["wheel"]["sha256"]
            and environment["platform_system"] == PLATFORMS[platform]
            and environment["python_full_version"] == row["python"]
            and (architecture is None or _architecture(environment.get("platform_machine")) == architecture)
        )
        if not valid_identity or study["schema_version"] == 1:
            return valid_identity
        url = package["download_info"]["url"]
        if study["delivery_route"] == "public-download":
            source = study["wheel"]["public_source"]
            return url == source["url"] and package["is_direct"] is source["is_direct"]
        return package["is_direct"] is True and _wheel_url(url, public=False)
    except (KeyError, TypeError, ValueError, VerifyAnythingError, OSError):
        return False


def _verified_replay_window(root, platform, architecture, row, original, replay, *, path=None):
    try:
        name = path or _participant_files(root, row["participant"])[1]
        output = _read_pinned(root, name, row["replay_output_sha256"])
        expected = replay.to_dict()
        provenance = output["provenance"]
        environment = output["environment"]
        started = _utc(output["started_at"])
        finished = _utc(output["finished_at"])
        original_finished = _utc(original["finished_at"])
        if (
            provenance["observer"] == "evidence-replay/v1"
            and provenance["source_run_id"] == row["run_id"]
            and provenance["engine"] == expected["provenance"]["engine"]
            and environment["system"] == PLATFORMS[platform] and environment["python"] == row["python"]
            and (architecture is None or _architecture(environment.get("machine")) == architecture)
            and original_finished <= started <= finished
            and all(canonical_json(output[key]) == canonical_json(expected[key]) for key in (
                "contract", "snapshots", "verdict", "checks", "changed_paths", "missing_required_paths", "issues",
            ))
        ):
            return started, finished
    except (KeyError, TypeError, ValueError, OSError):
        pass
    return None


def _receipt_identity_matches(original, replay, platform, architecture, python, contract_sha):
    environment = original["environment"]
    return (
        environment.get("system") == PLATFORMS[platform]
        and environment.get("python") == python
        and (architecture is None or _architecture(environment.get("machine")) == architecture)
        and original["provenance"]["observer"] == "local-directory-snapshot/v1"
        and replay.contract.sha256 == contract_sha and replay.verdict is Verdict.ACCEPTED
    )


def _receipt_in_attempt_window(original, enrolled_at):
    started = datetime.fromisoformat(original["started_at"])
    finished = datetime.fromisoformat(original["finished_at"])
    return enrolled_at <= started <= finished


def _observed_timing(row, frozen_at, original, replay_window, scored_at):
    if frozen_at is None or replay_window is None:
        return None
    try:
        started = _utc(row["started_at"])
        finished = _utc(row["finished_at"])
        demo_started = _utc(original["started_at"])
        demo_finished = _utc(original["finished_at"])
        replay_started, replay_finished = replay_window
        if (frozen_at <= started <= demo_started <= demo_finished <= replay_started
                <= replay_finished <= finished <= scored_at):
            return {
                "quick_start_to_demo": (demo_started - started).total_seconds(),
                "demo": (demo_finished - demo_started).total_seconds(),
                "demo_to_replay": (replay_started - demo_finished).total_seconds(),
                "replay": (replay_finished - replay_started).total_seconds(),
                "replay_to_observer_stop": (finished - replay_finished).total_seconds(),
                "total": (finished - started).total_seconds(),
            }
    except (KeyError, ValueError):
        pass
    return None


def _outcome(root, platform, architecture, row, study, contract_sha, *, observer_recorded, frozen_at, scored_at):
    if row is None:
        return "missing", None, None
    if row["status"] != "completed":
        return row["status"], None, None
    if "capture_issue" in row:
        return row["capture_issue"], None, None
    if row["wheel_sha256"] != study["wheel"]["sha256"]:
        return "wheel_mismatch", None, None
    if "install_report_sha256" in row:
        if not _installation_matches(root, platform, architecture, row, study):
            return "install_unverified", None, None
    elif observer_recorded:
        return "install_unverified", None, None
    run_id = row["run_id"]
    try:
        evidence_path = _participant_files(root, row["participant"])[2]
        store = EvidenceStore(private_path(root, evidence_path))
        original = store.read(run_id)["result"]
        replay = store.replay(run_id)
    except (VerifyAnythingError, OSError):
        return "replay_unverified", None, None
    if frozen_at is not None and not _receipt_in_attempt_window(original, frozen_at):
        return "receipt_time_unverified", None, None
    if not _receipt_identity_matches(original, replay, platform, architecture, row["python"], contract_sha):
        return "replay_unverified", None, None
    replay_window = None
    if "replay_output_sha256" in row:
        replay_window = _verified_replay_window(root, platform, architecture, row, original, replay)
        if replay_window is None:
            return "replay_output_unverified", None, None
    elif observer_recorded and frozen_at is not None:
        return "replay_output_unverified", None, None
    duration = row["elapsed_seconds"]
    phases = None
    if study["schema_version"] >= TIMED_STUDY_SCHEMA:
        phases = _observed_timing(row, frozen_at, original, replay_window, scored_at)
        if phases is None:
            return "timing_unverified", None, None
        duration = max(duration, phases["total"])
    receipt = original["execution_id"], store, run_id
    if row["assisted"]:
        return "assisted", phases, receipt
    return ("success" if duration <= DEADLINE_SECONDS else "late"), phases, receipt


def _load_study(root, plan, plan_sha):
    study = _read_pinned(root, plan, plan_sha)
    frozen = isinstance(study, dict) and ("frozen_at" in study or "protocol" in study)
    roster = _plan(study, frozen=frozen)
    if study["classification"] == "observer-recorded":
        require_untracked_root(root)
    frozen_at = _preregistration(root, study) if frozen else None
    verify_installed_wheel(root, study["wheel"])
    enrolled, genesis_sha = None, None
    if study["schema_version"] == ROLLING_STUDY_SCHEMA:
        require(frozen_at is not None, "rolling enrollment requires a frozen plan")
        enrolled, genesis_sha = _rolling_enrollment(root, study, frozen_at, plan_sha)
    return study, roster, frozen_at, enrolled, genesis_sha


def _published_enrollment_head(root, genesis_sha):
    if genesis_sha is None:
        return None
    return _read_enrollment_head(private_path(root, f".enrollment-{genesis_sha}/head.json"))


def _require_current_head(root, genesis_sha, plan, plan_sha):
    current = _published_enrollment_head(root, genesis_sha)
    require(current is None or current == {"path": plan, "sha256": plan_sha},
            "rolling enrollment plan is stale. Inspect the current head and confirm the separate plan pin")


@contextmanager
def _current_plan_write(root, genesis_sha, plan, plan_sha):
    if genesis_sha is None:
        yield
        return
    with _enrollment_lock(root, genesis_sha, LOCK_SH):
        _require_current_head(root, genesis_sha, plan, plan_sha)
        yield


def inspect_plan(root, *, plan, plan_sha):
    study, roster, frozen_at, _, genesis_sha = _load_study(root, plan, plan_sha)
    require(frozen_at is not None, "plan inspection requires a frozen study")
    current = _published_enrollment_head(root, genesis_sha)
    if current is not None and current != {"path": plan, "sha256": plan_sha}:
        _, _, _, _, current_genesis = _load_study(root, current["path"], current["sha256"])
        require(current_genesis == genesis_sha, "enrollment head belongs to a different study history")
    platforms = {}
    targets = study.get("enrollment_targets", {})
    counts = Counter(roster.values())
    for platform in PLATFORMS:
        total = sum(count for (label, _), count in counts.items() if label == platform)
        target = targets.get(platform)
        platforms[platform] = {
            "enrolled": total, "target": target, "remaining": target - total if target is not None else None,
            "by_architecture": {arch: counts[(platform, arch)] for arch in ARCHITECTURES}
            if study["schema_version"] >= ARCHITECTURE_STUDY_SCHEMA else None,
        }
    return {
        "schema_version": 1, "plan_schema_version": study["schema_version"], "study_id": study["study_id"],
        "classification": study["classification"], "delivery_route": study["delivery_route"],
        "plan_sha256": plan_sha, "wheel_sha256": study["wheel"]["sha256"],
        "protocol_sha256": study["protocol"]["sha256"], "frozen_at": study["frozen_at"],
        "published_head": current, "matches_published_head": (
            current == {"path": plan, "sha256": plan_sha} if current is not None else None
        ),
        "enrollment": platforms,
    }


def _study_attempts(root, study, roster, rows, frozen_at, enrolled, scored_at):
    contract_sha = _demo_contract().sha256
    evaluated = {
        participant: _outcome(root, platform, architecture, rows.get(participant), study, contract_sha,
                              observer_recorded=study["classification"] == "observer-recorded",
                              frozen_at=frozen_at if enrolled is None else enrolled[participant], scored_at=scored_at)
        for participant, (platform, architecture) in roster.items()
    }
    receipts = [receipt for _, _, receipt in evaluated.values() if receipt is not None]
    executions = Counter(execution_id for execution_id, _, _ in receipts)
    attempts = {
        participant: ("evidence_reused", None) if receipt and executions[receipt[0]] > 1 else (outcome, timing)
        for participant, (outcome, timing, receipt) in evaluated.items()
    }
    return attempts, receipts


def _require_current_receipts(receipts):
    for _, store, run_id in receipts:
        require(store.path.is_dir(), "onboarding evidence store disappeared during evaluation")
        require(store.revocation(run_id) is None, "onboarding receipt was withdrawn during evaluation")
        require(store.path.is_dir(), "onboarding evidence store disappeared during evaluation")


def _pending_observation(root, participant):
    try:
        if any(private_path(root, path).exists() for path in _participant_files(root, participant)):
            return "handoff_without_observation"
    except (VerifyAnythingError, OSError):
        return "handoff_path_unusable"
    return "awaiting_session"


def prepare_session(root, *, plan, plan_sha, participant, out, observer_log=None):
    """Export the exact frozen instructions for an enrolled first-time session."""
    study, roster, frozen_at, enrolled, genesis_sha = _load_study(root, plan, plan_sha)
    require(frozen_at is not None and token(participant) and participant in roster,
            "session preparation needs a participant on the frozen roster")
    _require_current_head(root, genesis_sha, plan, plan_sha)
    log = private_path(root, observer_log or "observer-log.json")
    if observer_log is not None or log.exists():
        rows = _capture_draft(root, read_bytes(log), roster)
        require(participant not in rows, "participant already has an observer record")
    require(_pending_observation(root, participant) == "awaiting_session",
            "participant has a handoff or an unusable handoff path")
    protocol = study["protocol"]
    instructions = _pinned_bytes(root, protocol["path"], protocol["sha256"])
    destination = _study_output(root, out)
    with _current_plan_write(root, genesis_sha, plan, plan_sha):
        write_bytes(destination, instructions)
    platform, architecture = roster[participant]
    return {
        "schema_version": 1, "study_id": study["study_id"], "classification": study["classification"],
        "participant": participant, "platform": platform, "architecture": architecture,
        "plan_sha256": plan_sha, "protocol_sha256": protocol["sha256"], "protocol_path": out,
        "wheel_sha256": study["wheel"]["sha256"], "delivery_route": study["delivery_route"],
        "eligible_from": (frozen_at if enrolled is None else enrolled[participant]).isoformat(),
        "deadline_seconds": DEADLINE_SECONDS,
    }


def inspect_progress(root, *, plan, plan_sha, observer_log=None):
    """Summarize the frozen roster and draft evidence without publishing study files."""
    study, roster, frozen_at, enrolled, genesis_sha = _load_study(root, plan, plan_sha)
    require(frozen_at is not None, "progress inspection requires a frozen study")
    _require_current_head(root, genesis_sha, plan, plan_sha)
    inspected_at = _utc(now())
    payload = read_bytes(private_path(root, observer_log)) if observer_log is not None else None
    rows = _capture_draft(root, payload, roster) if payload is not None else {}
    attempts, receipts = _study_attempts(root, study, roster, rows, frozen_at, enrolled, inspected_at)
    platforms = {platform: Counter() for platform in PLATFORMS}
    for participant, (status, _) in attempts.items():
        if status == "missing":
            status = _pending_observation(root, participant)
        platforms[roster[participant][0]][status] += 1
    _require_current_receipts(receipts)
    _require_current_head(root, genesis_sha, plan, plan_sha)
    return {
        "schema_version": 1, "study_id": study["study_id"], "classification": study["classification"],
        "plan_sha256": plan_sha, "wheel_sha256": study["wheel"]["sha256"],
        "observer_log_sha256": sha256(payload) if payload is not None else None,
        "inspected_at": inspected_at.isoformat(), "independence_verified": False,
        "platforms": {
            platform: {"enrolled": counts.total(), "target": study.get("enrollment_targets", {}).get(platform),
                       "preview_outcomes": dict(counts)}
            for platform, counts in platforms.items()
        },
    }


def _summary(counts):
    total, successes = counts.total(), counts["success"]
    interval = binomial_diagnostic(successes, total)
    return {
        "attempts_preregistered": total, "unassisted_on_time": successes,
        "success_rate": successes / total if total else None,
        "exact_95_if_independent": interval["two_sided_95"] if interval else None,
        "outcomes": dict(counts),
    }


def _timing_summary(attempts):
    summaries = {}
    for outcome in ("success", "late", "assisted"):
        timings = [timing for status, timing in attempts if status == outcome and timing is not None]
        if not timings:
            continue
        size = len(timings)
        phases = {}
        for phase in TIMING_PHASES:
            seconds = sorted(sample[phase] for sample in timings)
            phases[phase] = {"p50": median(seconds), "p95": seconds[ceil(size * 0.95) - 1]}
        summaries[outcome] = {"samples": size, "phases_seconds": phases}
    return summaries


def evaluate(root, *, plan, plan_sha, observations, observations_sha, scored_at, require_current_head=False):
    loaded = _load_study(root, plan, plan_sha)
    return _evaluate_loaded(root, loaded, plan=plan, plan_sha=plan_sha, observations=observations,
                            observations_sha=observations_sha, scored_at=scored_at,
                            require_current_head=require_current_head)


def _evaluate_loaded(root, loaded, *, plan, plan_sha, observations, observations_sha, scored_at, require_current_head):
    study, roster, frozen_at, enrolled, genesis_sha = loaded
    observer_recorded = study["classification"] == "observer-recorded"
    delivery_bound = study["schema_version"] >= 2
    timing_bound = study["schema_version"] >= TIMED_STUDY_SCHEMA
    architecture_bound = study["schema_version"] >= ARCHITECTURE_STUDY_SCHEMA
    eligible_for_targets = observer_recorded and frozen_at is not None and timing_bound
    enrollment = {}
    if enrolled is not None:
        require(frozen_at <= scored_at, "study score precedes the latest enrollment")
        targets = study["enrollment_targets"]
        counts = Counter(platform for platform, _ in roster.values())
        complete = all(counts[platform] == targets[platform] for platform in PLATFORMS)
        enrollment = {"enrollment_targets": targets, "enrollment_complete": complete}
        eligible_for_targets = eligible_for_targets and complete
    rows = _observations(_read_pinned(root, observations, observations_sha), roster)
    wheel_sha = study["wheel"]["sha256"]
    attempts, receipts = _study_attempts(root, study, roster, rows, frozen_at, enrolled, scored_at)
    outcomes = {participant: outcome for participant, (outcome, _) in attempts.items()}
    results = {}
    for platform in PLATFORMS:
        participants = [participant for participant, (enrolled, _) in roster.items() if enrolled == platform]
        counts = Counter(outcomes[participant] for participant in participants)
        failure_stages = Counter(rows[participant]["failure_stage"] for participant in participants
                                 if outcomes[participant] in ("failed", "abandoned"))
        total, successes = counts.total(), counts["success"]
        numeric_target_met = total >= MINIMUM_ATTEMPTS and not counts["missing"] and 100 * successes >= 95 * total
        results[platform] = _summary(counts) | {
            "failure_stages": dict(failure_stages),
            "numeric_target_met": numeric_target_met,
            "target_met": eligible_for_targets and numeric_target_met,
        }
        if timing_bound:
            results[platform]["verified_timing_by_outcome"] = _timing_summary([attempts[p] for p in participants])
        if architecture_bound:
            by_architecture = {}
            for architecture in ARCHITECTURES:
                selected = [attempts[p] for p in participants if roster[p][1] == architecture]
                by_architecture[architecture] = _summary(Counter(outcome for outcome, _ in selected)) | {
                    "verified_timing_by_outcome": _timing_summary(selected),
                }
            results[platform]["by_architecture"] = by_architecture
    _require_current_receipts(receipts)
    if require_current_head:
        _require_current_head(root, genesis_sha, plan, plan_sha)
    return {
        "schema_version": 1, "study_id": study["study_id"], "classification": study["classification"],
        "delivery_route": study["delivery_route"], "wheel_sha256": wheel_sha,
        "delivery_route_binding_required": delivery_bound,
        "observer_window_required": timing_bound,
        "architecture_binding_required": architecture_bound,
        "scored_at": scored_at.isoformat(),
        "plan_sha256": plan_sha, "observations_sha256": observations_sha,
        "plan_frozen_at": study.get("frozen_at"), "protocol_sha256": study["protocol"]["sha256"] if frozen_at else None,
        "platforms": results, "participant_outcomes": outcomes,
        "eligible_for_targets": eligible_for_targets,
        "numeric_targets_met": all(row["numeric_target_met"] for row in results.values()),
        "targets_met": all(row["target_met"] for row in results.values()),
        "independence_verified": False,
        **enrollment,
    }


def score(root, *, plan, plan_sha, observations, observations_sha, out):
    loaded = _load_study(root, plan, plan_sha)
    genesis_sha = loaded[-1]
    _require_current_head(root, genesis_sha, plan, plan_sha)
    report = _evaluate_loaded(root, loaded, plan=plan, plan_sha=plan_sha, observations=observations,
                              observations_sha=observations_sha, scored_at=_utc(now()), require_current_head=False)
    with _current_plan_write(root, genesis_sha, plan, plan_sha):
        address = write_document(_study_output(root, out), report)
    return {"report_sha256": address, "targets_met": report["targets_met"]}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--out")
    actions = parser.add_mutually_exclusive_group()
    actions.add_argument("--freeze-draft", help="validate a draft roster and record the protocol and UTC freeze time")
    actions.add_argument("--capture-observations", help="bind a draft observation log to the captured pip and replay files")
    actions.add_argument("--enroll", help="append an array of consented participants to a frozen rolling plan")
    actions.add_argument("--inspect-plan", action="store_true", help="verify plan pins and display enrollment counts")
    actions.add_argument("--inspect-progress", action="store_true",
                         help="verify the current plan and preview pending handoffs and observed outcomes")
    actions.add_argument("--prepare-session", metavar="PARTICIPANT", help="export the verified frozen session instructions")
    parser.add_argument("--protocol", help="private file with the participant instructions and observer protocol")
    parser.add_argument("--observer-log", help="private draft log for progress inspection or session preparation")
    for name in ("plan", "plan-sha", "observations", "observations-sha"):
        parser.add_argument(f"--{name}")
    args = parser.parse_args()
    scoring = (args.plan, args.plan_sha, args.observations, args.observations_sha)
    if args.observer_log is not None and not (args.inspect_progress or args.prepare_session is not None):
        parser.error("--observer-log requires --inspect-progress or --prepare-session")
    if args.inspect_plan or args.inspect_progress:
        if not all(scoring[:2]) or any(scoring[2:]) or args.protocol or args.out:
            parser.error("inspection requires --root, --plan and --plan-sha without scoring or output flags")
    elif not args.out:
        parser.error("--out is required when writing a study file")
    elif args.freeze_draft:
        if not args.protocol or any(scoring):
            parser.error("--freeze-draft requires --protocol and cannot be used with scoring flags")
    elif args.capture_observations or args.enroll or args.prepare_session is not None:
        if not all(scoring[:2]) or any(scoring[2:]) or args.protocol:
            parser.error("capture, enrollment and session preparation require --plan and --plan-sha")
    elif args.protocol or not all(scoring):
        parser.error("scoring requires --plan, --plan-sha, --observations, and --observations-sha")
    try:
        root = private_root(args.root)
        if args.inspect_plan:
            report = inspect_plan(root, plan=args.plan, plan_sha=args.plan_sha)
            sys.stdout.buffer.write(canonical_json(report) + b"\n")
            return 1 if report["matches_published_head"] is False else 0
        if args.inspect_progress:
            report = inspect_progress(root, plan=args.plan, plan_sha=args.plan_sha, observer_log=args.observer_log)
            sys.stdout.buffer.write(canonical_json(report) + b"\n")
            return 0
        if args.prepare_session is not None:
            report = prepare_session(root, plan=args.plan, plan_sha=args.plan_sha, participant=args.prepare_session,
                                     observer_log=args.observer_log, out=args.out)
            sys.stdout.buffer.write(canonical_json(report) + b"\n")
            return 0
        if args.freeze_draft:
            print(freeze_plan(root, draft=args.freeze_draft, protocol=args.protocol, out=args.out))
            return 0
        if args.capture_observations:
            print(capture_observations(root, plan=args.plan, plan_sha=args.plan_sha,
                                       draft=args.capture_observations, out=args.out))
            return 0
        if args.enroll:
            print(extend_plan(root, plan=args.plan, plan_sha=args.plan_sha, additions=args.enroll, out=args.out))
            return 0
        result = score(root, plan=args.plan, plan_sha=args.plan_sha,
                       observations=args.observations, observations_sha=args.observations_sha, out=args.out)
        print(result["report_sha256"])
        return 0 if result["targets_met"] else 1
    except (VerifyAnythingError, OSError) as exc:
        print(f"onboarding study: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
