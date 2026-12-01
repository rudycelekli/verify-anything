"""Exercise intake and scoring on artifacts from the real public participant commands."""

import platform
from shutil import copyfile, copytree

from verify_anything import VerifyAnythingError
from verify_anything.common import read_json

from .onboarding_intake import intake
from .onboarding_study import PLATFORMS, _architecture, capture_observations, freeze_plan, score
from .reviewer_manifest import require, write_document


def prepare(root, wheel, wheel_path, protocol):
    root.mkdir(mode=0o700)
    copyfile(wheel_path, root / wheel.name)
    (root / "protocol.md").write_bytes(protocol)
    system = next(label for label, name in PLATFORMS.items() if name == platform.system())
    architecture = _architecture(platform.machine())
    write_document(root / "draft.json", {
        "schema_version": 5, "study_id": "synthetic-public-handoff", "classification": "synthetic-validation",
        "delivery_route": "public-download",
        "wheel": {"path": wheel.name, "sha256": wheel.digest, "public_source": {"url": wheel.url, "is_direct": True}},
        "enrollment_targets": {"Linux": 30, "macOS": 30},
        "roster": [{"participant": participant, "platform": system, "architecture": architecture}
                   for participant in ("fixture", "wrong-wheel-control")],
    })
    return freeze_plan(root, draft="draft.json", protocol="protocol.md", out="plan.json")


def exercise_intake(root, plan_sha, source, *, started_at, finished_at, elapsed_seconds):
    options = {"plan": "plan.json", "plan_sha": plan_sha}
    imported = intake(root, **options, participant="fixture", source=source)
    require(imported == intake(root, **options, participant="fixture", source=source),
            "handoff retry changed its hashes")
    bundles = sorted(path.name for path in (root / "intake/fixture/evidence").iterdir())
    require(bundles == [imported["run_id"]], "handoff retained more than its accepted bundle")
    write_document(root / "observer-log.json", [{
        "participant": "fixture", "status": "completed", "assisted": False,
        "started_at": started_at, "finished_at": finished_at, "elapsed_seconds": elapsed_seconds,
    }])
    observations_sha = capture_observations(root, **options, draft="observer-log.json", out="observations.json")
    result = score(root, **options, observations="observations.json", observations_sha=observations_sha, out="results.json")
    outcomes = read_json((root / "results.json").read_bytes())["participant_outcomes"]
    require(outcomes == {"fixture": "success", "wrong-wheel-control": "missing"} and not result["targets_met"],
            "imported handoff did not score as one ineligible synthetic completion")

    edited = root / "wrong-wheel-handoff"
    copytree(source / "demo-evidence", edited / "demo-evidence")
    copyfile(source / "replay.json", edited / "replay.json")
    report = read_json((source / "install.json").read_bytes())
    report["install"][0]["download_info"]["archive_info"]["hashes"]["sha256"] = "0" * 64
    write_document(edited / "install.json", report)
    try:
        intake(root, **options, participant="wrong-wheel-control", source=edited)
    except VerifyAnythingError as error:
        require("pip report differs from the frozen wheel" in str(error), "wrong-wheel intake failed unexpectedly")
    else:
        require(False, "intake accepted the wrong wheel")
    require(not (root / "intake/wrong-wheel-control").exists(), "wrong-wheel handoff left published evidence")
    return imported | {"score_sha256": result["report_sha256"], "completion_outcome": outcomes["fixture"],
                       "targets_met": result["targets_met"], "retained_bundles": len(bundles),
                       "retry_hashes_match": True, "wrong_wheel_rejected": True}
