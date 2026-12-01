"""Measure phases of automated first-use replay from pinned install attempts."""

import argparse
from collections import defaultdict
from hashlib import sha256
import json
from pathlib import Path
import re

from .onboarding import GitHubWheel, canonical, timing
from .public_install_summary import RUNNERS, summarize


PHASES = {
    "fresh_environment": ("create_fresh_venv",),
    "download_and_install": ("install_public_wheel",),
    "demo_and_accepted_replay": ("first_cli_demo", "replay_demo_accepted"),
}


def _phases(attempt):
    steps = {step["name"]: step for step in attempt["steps"]}
    phases = {}
    for phase, names in PHASES.items():
        selected = [steps[name] for name in names]
        if any(step["status"] != "PASS" or type(step["elapsed_ns"]) is not int or step["elapsed_ns"] < 0
               for step in selected):
            raise ValueError(f"invalid successful attempt timing for {phase}")
        phases[phase] = sum(step["elapsed_ns"] for step in selected)
    total = attempt["time_to_first_demo_replay_ns"]
    if type(total) is not int or total < sum(phases.values()):
        raise ValueError("invalid time to first demo replay")
    return phases | {"total": total}


def _matrix(root, row, wheel, source_sha):
    url = row["run"]
    prefix = f"https://github.com/{wheel.repository}/actions/runs/"
    run = url.removeprefix(prefix)
    if not url.startswith(prefix) or re.fullmatch(r"[0-9]+", run) is None:
        raise ValueError(f"invalid GitHub Actions run reference: {url}")
    directory = root / run
    report = summarize(directory, wheel, source_sha)
    digest = row.get("recomputed_summary_sha256", row["summary_sha256"])
    if sha256(canonical(report) + b"\n").hexdigest() != digest:
        raise ValueError(f"summary SHA-256 differs for run {run}")
    if report["first_attempt_unobserved"] or report["latest_attempt_passed"] != len(report["configurations"]):
        raise ValueError(f"run {run} is missing first attempts or final passes")
    return directory, report


def build(root, evidence):
    source = evidence.read_bytes()
    index = json.loads(source)
    wheel = GitHubWheel("rudycelekli/verify-anything", index["release_tag"].removeprefix("v"), index["wheel_sha256"])
    samples = defaultdict(lambda: defaultdict(list))
    seen = set()
    for row in index["runs"]:
        directory, report = _matrix(root, row, wheel, index["source_sha256"])
        if directory.name in seen:
            raise ValueError(f"repeated matrix for run {directory.name}")
        seen.add(directory.name)
        for config in report["configurations"]:
            runner, python = config["runner"], config["python_minor"]
            first = config["first_attempt_passed"]
            saved = config["attempt_history"][0 if first else -1]
            attempt = saved["run_attempt"]
            folder = directory / f"published-smoke-{runner}-{python}-attempt-{attempt}"
            raw = (folder / "install-replay.json").read_bytes()
            if sha256(raw).hexdigest() != saved["report_sha256"]:
                raise ValueError(f"report changed during analysis: {folder.name}")
            document = json.loads(raw)
            phases = _phases(document["attempts"][0])
            if timing([phases["total"]])["p50_ms"] != saved["time_to_first_replay_ms"]:
                raise ValueError(f"recorded replay time differs from the attempt: {folder.name}")
            cohort = "successful_first_attempts" if first else "successful_retry_attempts"
            for group in (runner, "all_runners"):
                for phase, duration in phases.items():
                    samples[group, cohort][phase].append(duration)

    if not seen or len(seen) != index["retained_attempt_archive"]["matrices"]:
        raise ValueError("the timing input omits retained matrices")

    def group_stats(group):
        return {
            cohort: {phase: timing(samples[group, cohort][phase]) for phase in (*PHASES, "total")}
            for cohort in ("successful_first_attempts", "successful_retry_attempts")
        }

    overall = group_stats("all_runners")
    first_count = overall["successful_first_attempts"]["total"]["samples"]
    retry_count = overall["successful_retry_attempts"]["total"]["samples"]
    if first_count != index["first_attempt_passed"] or first_count + retry_count != index["latest_attempt_passed"]:
        raise ValueError("replay timing sample counts differ from the evidence index")
    return {
        "schema_version": 1, "scope": "Automated time from fresh environment setup to the first accepted demo replay.",
        "wheel_sha256": wheel.digest, "source_sha256": index["source_sha256"],
        "source_evidence_sha256": sha256(source).hexdigest(), "matrices": len(seen),
        "all_runners": overall, "by_runner": {runner: group_stats(runner) for runner in RUNNERS},
        "includes_failed_attempt_time_in_retry_timings": False, "independent_onboarding_measured": False,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--attempts-root", type=Path, required=True)
    parser.add_argument("--evidence", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    try:
        result = build(args.attempts_root, args.evidence)
        with args.out.open("xb") as handle:
            handle.write(canonical(result) + b"\n")
    except (OSError, ValueError, TypeError, KeyError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
