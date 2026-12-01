"""Score observer-recorded first-use attempts against a preregistered roster."""

import argparse
from collections import Counter
from math import isfinite
from pathlib import Path
import sys

from verify_anything import EvidenceStore, Verdict, VerifyAnythingError, __version__
from verify_anything.common import digest, fields, read_json, sha256, token
from verify_anything.demo import _demo_contract

from .reviewer_manifest import (
    private_path, private_root, read_bytes, require, require_untracked_root, verify_installed_wheel, write_document,
)
from .run import binomial_diagnostic


PLATFORMS = {"Linux": "Linux", "macOS": "Darwin"}
DEADLINE_SECONDS = 300
MINIMUM_ATTEMPTS = 30


def _read_pinned(root, path, expected):
    contents = read_bytes(private_path(root, path))
    require(digest(expected) and sha256(contents) == expected, "study input SHA-256 differs from its pin")
    return read_json(contents)


def _plan(raw):
    fields(raw, ("schema_version", "study_id", "classification", "delivery_route", "wheel", "roster"))
    require(type(raw["schema_version"]) is int and raw["schema_version"] == 1, "unsupported study schema")
    require(token(raw["study_id"]), "invalid study ID")
    require(raw["classification"] in ("synthetic-validation", "observer-recorded"), "invalid study classification")
    require(raw["delivery_route"] in ("public-download", "supplied-wheel"), "invalid cohort delivery route")
    wheel = raw["wheel"]
    fields(wheel, ("path", "sha256"))
    require(type(wheel["path"]) is str and wheel["path"].endswith(".whl") and digest(wheel["sha256"]),
            "invalid study wheel pin")
    require(type(raw["roster"]) is list and raw["roster"], "study roster must be a nonempty list")
    roster = {}
    for row in raw["roster"]:
        fields(row, ("participant", "platform"))
        participant = row["participant"]
        require(token(participant) and participant not in roster, "invalid or duplicate roster participant")
        require(type(row["platform"]) is str and row["platform"] in PLATFORMS, "invalid study platform")
        roster[participant] = row["platform"]
    return roster


def _observations(raw, roster):
    require(type(raw) is list, "study observations must be a list")
    observations, used_evidence = {}, set()
    for row in raw:
        fields(row, ("participant", "status", "elapsed_seconds", "assisted", "python", "wheel_sha256", "run_id"),
               ("failure_stage", "install_report_sha256"))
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
        if "install_report_sha256" in row:
            require(digest(row["install_report_sha256"]), "invalid installation report SHA-256")
        if row["status"] == "completed":
            require(all(row[key] is not None for key in ("python", "wheel_sha256", "run_id"))
                    and "failure_stage" not in row, "completed observation needs installation and replay identity")
        else:
            require(token(row.get("failure_stage")), "incomplete observation needs a failure stage")
        if row["run_id"] is not None:
            require(row["run_id"] not in used_evidence, "reused study evidence run ID")
            used_evidence.add(row["run_id"])
        observations[participant] = row
    return observations


def _installation_matches(root, platform, row, wheel_sha):
    name = f"install-reports/{row['participant']}.json"
    try:
        report = _read_pinned(root, name, row["install_report_sha256"])
        if report["version"] != "1" or type(report["install"]) is not list or len(report["install"]) != 1:
            return False
        package = report["install"][0]
        environment = report["environment"]
        return (
            package["metadata"]["name"] == "verify-anything"
            and package["metadata"]["version"] == __version__
            and package["requested"] is True and package["is_yanked"] is False
            and package["download_info"]["archive_info"]["hashes"]["sha256"] == wheel_sha
            and environment["platform_system"] == PLATFORMS[platform]
            and environment["python_full_version"] == row["python"]
        )
    except (KeyError, TypeError, VerifyAnythingError, OSError):
        return False


def _outcome(root, platform, row, wheel_sha, contract_sha, *, require_install_report):
    if row is None:
        return "missing"
    if row["status"] != "completed":
        return row["status"]
    if row["wheel_sha256"] != wheel_sha:
        return "wheel_mismatch"
    if "install_report_sha256" in row:
        if not _installation_matches(root, platform, row, wheel_sha):
            return "install_unverified"
    elif require_install_report:
        return "install_unverified"
    run_id = row["run_id"]
    try:
        store = EvidenceStore(private_path(root, f"evidence/{row['participant']}"))
        original = store.read(run_id)["result"]
        replay = store.replay(run_id)
    except (VerifyAnythingError, OSError):
        return "replay_unverified"
    if (
        original["environment"].get("system") != PLATFORMS[platform]
        or original["environment"].get("python") != row["python"]
        or original["provenance"]["observer"] != "local-directory-snapshot/v1"
        or replay.contract.sha256 != contract_sha or replay.verdict is not Verdict.ACCEPTED
    ):
        return "replay_unverified"
    if row["assisted"]:
        return "assisted"
    return "success" if row["elapsed_seconds"] <= DEADLINE_SECONDS else "late"


def score(root, *, plan, plan_sha, observations, observations_sha, out):
    study = _read_pinned(root, plan, plan_sha)
    roster = _plan(study)
    if study["classification"] == "observer-recorded":
        require_untracked_root(root)
    rows = _observations(_read_pinned(root, observations, observations_sha), roster)
    verify_installed_wheel(root, study["wheel"])
    destination = private_path(root, out)
    contract_sha = _demo_contract().sha256
    wheel_sha = study["wheel"]["sha256"]
    outcomes = {
        participant: _outcome(root, platform, rows.get(participant), wheel_sha, contract_sha,
                              require_install_report=study["classification"] == "observer-recorded")
        for participant, platform in roster.items()
    }
    results = {}
    for platform in PLATFORMS:
        participants = [participant for participant, enrolled in roster.items() if enrolled == platform]
        counts = Counter(outcomes[participant] for participant in participants)
        failure_stages = Counter(rows[participant]["failure_stage"] for participant in participants
                                 if outcomes[participant] in ("failed", "abandoned"))
        total, successes = counts.total(), counts["success"]
        interval = binomial_diagnostic(successes, total)
        results[platform] = {
            "attempts_preregistered": total, "unassisted_on_time": successes,
            "success_rate": successes / total if total else None,
            "exact_95_if_independent": interval["two_sided_95"] if interval else None,
            "outcomes": dict(counts),
            "failure_stages": dict(failure_stages),
            "target_met": total >= MINIMUM_ATTEMPTS and not counts["missing"] and 100 * successes >= 95 * total,
        }
    report = {
        "schema_version": 1, "study_id": study["study_id"], "classification": study["classification"],
        "delivery_route": study["delivery_route"], "wheel_sha256": wheel_sha,
        "plan_sha256": plan_sha, "observations_sha256": observations_sha,
        "platforms": results, "participant_outcomes": outcomes,
        "targets_met": all(row["target_met"] for row in results.values()),
        "independence_verified": False,
    }
    address = write_document(destination, report)
    return {"report_sha256": address, "targets_met": report["targets_met"]}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True)
    for name in ("plan", "plan-sha", "observations", "observations-sha", "out"):
        parser.add_argument(f"--{name}", required=True)
    args = parser.parse_args()
    try:
        result = score(private_root(args.root), plan=args.plan, plan_sha=args.plan_sha,
                       observations=args.observations, observations_sha=args.observations_sha, out=args.out)
        print(result["report_sha256"])
        return 0 if result["targets_met"] else 1
    except (VerifyAnythingError, OSError) as exc:
        print(f"onboarding study: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
