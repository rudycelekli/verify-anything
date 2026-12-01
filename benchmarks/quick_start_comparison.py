"""Compare two trusted README quick starts on the same published wheel."""

import argparse
from pathlib import Path
from statistics import median
import subprocess
import sys

from .onboarding import GitHubWheel, canonical
from .public_quick_start import exercise


def compare(baseline, candidate, wheel, *, pairs):
    if pairs < 2 or pairs % 2:
        raise ValueError("the comparison requires an even number of pairs")
    documents = {"baseline": baseline, "candidate": candidate}
    modes = {"baseline": True, "candidate": False}
    trials = []
    for index in range(pairs):
        order = tuple(documents) if index % 2 == 0 else tuple(reversed(documents))
        outcomes = {}
        for label in order:
            outcome = exercise(documents[label], wheel)
            if outcome["manual_run_id_required"] is not modes[label]:
                raise ValueError(f"unexpected run ID selection mode for {label}")
            outcomes[label] = outcome
        trials.append({"order": list(order), "results": outcomes})
    run_ids = {outcome["accepted_run_id"] for trial in trials for outcome in trial["results"].values()}
    if len(run_ids) != pairs * len(modes):
        raise ValueError("quick start trials must produce distinct accepted receipts")
    document_pins = {label: trials[0]["results"][label]["readme_sha256"] for label in modes}
    medians, differences = {}, {}
    for phase in ("install_and_demo_ms", "accepted_replay_ms"):
        per_phase = {label: [trial["results"][label][phase] for trial in trials] for label in modes}
        medians[phase] = {label: median(values) for label, values in per_phase.items()}
        differences[phase] = median(
            candidate_ms - baseline_ms
            for baseline_ms, candidate_ms in zip(per_phase["baseline"], per_phase["candidate"], strict=True)
        )
    return {
        "schema_version": 1, "scope": "automated-readme-comparison", "pairs": pairs,
        "wheel": wheel.describe(), "host": trials[0]["results"]["candidate"]["host"],
        "readme_sha256": document_pins, "median_ms": medians,
        "paired_median_candidate_minus_baseline_ms": differences, "trials": trials,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("baseline", "candidate", "out"):
        parser.add_argument(f"--{name}", required=True, type=Path)
    for name in ("repository", "version", "wheel-sha256"):
        parser.add_argument(f"--{name}", required=True)
    parser.add_argument("--pairs", type=int, default=8)
    args = parser.parse_args()
    try:
        if args.out.exists():
            raise ValueError("comparison report must use a new path")
        wheel = GitHubWheel(args.repository, args.version, args.wheel_sha256)
        report = compare(args.baseline.read_bytes(), args.candidate.read_bytes(), wheel, pairs=args.pairs)
        with args.out.open("xb") as handle:
            handle.write(canonical(report) + b"\n")
    except subprocess.CalledProcessError as error:
        print(error.stderr.decode("utf-8", errors="replace"), file=sys.stderr)
        return 1
    except (OSError, ValueError, KeyError, IndexError, subprocess.TimeoutExpired) as error:
        print(f"quick start comparison: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
