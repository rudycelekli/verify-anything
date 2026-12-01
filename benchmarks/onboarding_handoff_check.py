"""Exercise intake and scoring on artifacts from the real public participant commands."""

import argparse
from pathlib import Path
import platform
from shutil import copyfile, copytree
import subprocess
import sys
from unittest.mock import patch

from verify_anything import EvidenceStore, VerifyAnythingError
from verify_anything.common import read_json, sha256

from .onboarding_intake import _stage_bundle, intake, intake_archive
from .onboarding_study import (
    PLATFORMS, _architecture, _pinned_bytes, capture_observations, evaluate, freeze_plan, inspect_progress, score,
)
from .reviewer_manifest import parse_utc, private_root, require, write_document
from .run import canonical


def prepare(root, wheel, wheel_path, protocol, *, supplied_wheel=False):
    root.mkdir(mode=0o700)
    copyfile(wheel_path, root / wheel.name)
    (root / "protocol.md").write_bytes(protocol)
    system = next(label for label, name in PLATFORMS.items() if name == platform.system())
    architecture = _architecture(platform.machine())
    write_document(root / "draft.json", {
        "schema_version": 5, "study_id": "synthetic-public-handoff", "classification": "synthetic-validation",
        "delivery_route": "supplied-wheel" if supplied_wheel else "public-download",
        "wheel": {"path": wheel.name, "sha256": wheel.digest} | (
            {} if supplied_wheel else {"public_source": {"url": wheel.url, "is_direct": True}}
        ),
        "enrollment_targets": {"Linux": 30, "macOS": 30},
        "roster": [{"participant": participant, "platform": system, "architecture": architecture}
                   for participant in ("fixture", "wrong-wheel-control")],
    })
    return freeze_plan(root, draft="draft.json", protocol="protocol.md", out="plan.json")


def _reject_handoff(root, options, source, label, install_report):
    edited = root / label
    copytree(source / "demo-evidence", edited / "demo-evidence")
    copyfile(source / "replay.json", edited / "replay.json")
    write_document(edited / "install.json", install_report)
    try:
        intake(root, **options, participant="wrong-wheel-control", source=edited)
    except VerifyAnythingError as error:
        require("pip report differs from the frozen wheel" in str(error), "handoff rejection failed unexpectedly")
    else:
        require(False, "intake accepted the invalid handoff")
    require(not (root / "intake/wrong-wheel-control").exists(), "invalid handoff left published evidence")


def _reject_late_withdrawal(root, options, source, run_id):
    transferred = root / "withdrawn-handoff"
    for name in ("demo-evidence", "install.json", "replay.json"):
        original, copy = source / name, transferred / name
        if original.is_dir():
            copytree(original, copy)
        else:
            copyfile(original, copy)

    def withdraw_after_staging(*args):
        _stage_bundle(*args)
        EvidenceStore(transferred / "demo-evidence").revoke(run_id, "synthetic withdrawal")

    with patch("benchmarks.onboarding_intake._stage_bundle", side_effect=withdraw_after_staging):
        try:
            intake(root, **options, participant="wrong-wheel-control", source=transferred)
        except VerifyAnythingError as error:
            require("handoff evidence run has been revoked" in str(error), "withdrawal failed unexpectedly")
        else:
            require(False, "intake accepted a handoff withdrawn during staging")
    require(not (root / "intake/wrong-wheel-control").exists(), "withdrawal left published evidence")


def exercise_intake(root, plan_sha, source, *, started_at, finished_at, elapsed_seconds, proof=None, wrong_route_url=None):
    options = {"plan": "plan.json", "plan_sha": plan_sha}
    archive = root / "participant-handoff.zip"
    subprocess.run([sys.executable, "-I", "-m", "zipfile", "-c", archive.resolve(),
                    "install.json", "replay.json", "demo-evidence"], cwd=source, check=True, timeout=15)
    archive_sha = sha256(archive.read_bytes())
    imported = intake_archive(root, **options, participant="fixture", archive=archive, archive_sha=archive_sha)
    require(imported.pop("archive_sha256") == archive_sha, "archive intake did not retain its input digest")
    require(imported == intake(root, **options, participant="fixture", source=source),
            "handoff retry changed its hashes")
    require(imported == intake(root, **options, participant="fixture"), "recovered handoff changed its hashes")
    bundles = sorted(path.name for path in (root / "intake/fixture/evidence").iterdir())
    require(bundles == [imported["run_id"]], "handoff retained more than its accepted bundle")
    system = next(label for label, name in PLATFORMS.items() if name == platform.system())
    before_log = inspect_progress(root, **options)["platforms"][system]["preview_outcomes"]
    require(before_log == {"handoff_without_observation": 1, "awaiting_session": 1},
            "progress preview did not find the handoff awaiting an observation")
    write_document(root / "observer-log.json", [{
        "participant": "fixture", "status": "completed", "assisted": False,
        "started_at": started_at, "finished_at": finished_at, "elapsed_seconds": elapsed_seconds,
    }])
    after_log = inspect_progress(root, **options, observer_log="observer-log.json")["platforms"][system]["preview_outcomes"]
    require(after_log == {"success": 1, "awaiting_session": 1}, "progress preview differs from the observed replay")
    observations_sha = capture_observations(root, **options, draft="observer-log.json", out="observations.json")
    result = score(root, **options, observations="observations.json", observations_sha=observations_sha, out="results.json")
    outcomes = read_json((root / "results.json").read_bytes())["participant_outcomes"]
    require(outcomes == {"fixture": "success", "wrong-wheel-control": "missing"} and not result["targets_met"],
            "imported handoff did not score as one ineligible synthetic completion")

    report = read_json((source / "install.json").read_bytes())
    report["install"][0]["download_info"]["archive_info"]["hashes"]["sha256"] = "0" * 64
    _reject_handoff(root, options, source, "wrong-wheel-handoff", report)
    if wrong_route_url is not None:
        report = read_json((source / "install.json").read_bytes())
        report["install"][0]["download_info"]["url"] = wrong_route_url
        _reject_handoff(root, options, source, "wrong-route-handoff", report)
    _reject_late_withdrawal(root, options, source, imported["run_id"])
    if proof is not None:
        _retain(root, proof)
    return imported | {"score_sha256": result["report_sha256"], "completion_outcome": outcomes["fixture"],
                       "archive_sha256": archive_sha, "archive_intake_passed": True,
                       "targets_met": result["targets_met"], "retained_bundles": len(bundles),
                       "progress_preview": {"before_observer_log": before_log, "after_observer_log": after_log},
                       "retry_hashes_match": True, "recovery_hashes_match": True, "wrong_wheel_rejected": True,
                       "late_withdrawal_rejected": True,
                       **({"wrong_route_rejected": True} if wrong_route_url is not None else {})}


def _retain(root, destination):
    plan = read_json((root / "plan.json").read_bytes())
    require(plan["classification"] == "synthetic-validation", "only the synthetic handoff can be retained here")
    destination.mkdir(mode=0o700)
    for name in ("plan.json", "protocol.md", "observer-log.json", "observations.json", "results.json", "participant-handoff.zip",
                 plan["wheel"]["path"]):
        copyfile(root / name, destination / name)
    (destination / "intake").mkdir(mode=0o700)
    copytree(root / "intake/fixture", destination / "intake/fixture")


def verify_score(root, report_sha):
    payload = _pinned_bytes(root, "results.json", report_sha)
    report = read_json(payload)
    require(type(report) is dict and report.get("classification") == "synthetic-validation",
            "expected a synthetic handoff score")
    current = evaluate(root, plan="plan.json", plan_sha=report.get("plan_sha256"), observations="observations.json",
                       observations_sha=report.get("observations_sha256"), scored_at=parse_utc(report.get("scored_at")))
    require(canonical(current) == payload, "replayed handoff score differs from the original")
    require(current["participant_outcomes"] == {"fixture": "success", "wrong-wheel-control": "missing"}
            and not current["targets_met"], "unexpected synthetic handoff result")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", required=True, type=Path)
    parser.add_argument("--report-sha256", required=True)
    args = parser.parse_args()
    try:
        verify_score(private_root(args.root), args.report_sha256)
    except (OSError, ValueError) as error:
        print(f"onboarding handoff score: {error}", file=sys.stderr)
        return 2
    print(args.report_sha256)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
