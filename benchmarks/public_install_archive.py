"""Reproduce all public install benchmark summaries from one pinned evidence archive."""

import argparse
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
import re
from tarfile import TarError, open as open_archive
from tempfile import TemporaryDirectory

from .onboarding import GitHubWheel, canonical
from .public_install_summary import PYTHONS, RUNNERS, summarize


REPOSITORY = "rudycelekli/verify-anything"
RUN_URL = f"https://github.com/{REPOSITORY}/actions/runs/"
ARTIFACT_STEMS = {f"published-smoke-{runner}-{python}-attempt" for runner in RUNNERS for python in PYTHONS}


def _stage_reports(payload, directory, runs, expected_count):
    received = set()
    with open_archive(fileobj=BytesIO(payload), mode="r:gz") as archive:
        for member in archive:
            parts = member.name.split("/")
            if len(parts) != 3:
                raise ValueError(f"unexpected attempt archive member: {member.name}")
            run, folder, filename = parts
            stem, _, attempt = folder.rpartition("-")
            if (run not in runs or filename != "install-replay.json" or stem not in ARTIFACT_STEMS
                    or re.fullmatch(r"[1-9][0-9]*", attempt) is None or not member.isfile()
                    or not 0 < member.size <= 1_048_576):
                raise ValueError(f"unexpected attempt archive member: {member.name}")
            if member.name in received or len(received) >= expected_count:
                raise ValueError(f"duplicate or surplus attempt report: {member.name}")
            received.add(member.name)
            destination = directory / run / folder / filename
            destination.parent.mkdir(parents=True, exist_ok=True)
            with archive.extractfile(member) as source:
                destination.write_bytes(source.read())
    if len(received) != expected_count:
        raise ValueError("retained report count differs from the evidence index")


def _reproduce(directory, run, row, wheel, source_sha):
    summary = summarize(directory / run, wheel, source_sha)
    digest = sha256(canonical(summary) + b"\n").hexdigest()
    if digest != row.get("recomputed_summary_sha256", row["summary_sha256"]):
        raise ValueError(f"summary SHA-256 differs for run {run}")
    configurations = summary["configurations"]
    report_count = sum(len(config["attempt_history"]) for config in configurations)
    failures = [
        {"runner": config["runner"], "python": config["python_minor"],
         "wheel_hash_mismatch": config["attempt_history"][0]["wheel_hash_mismatch"]}
        for config in configurations if config["first_attempt_passed"] is False
    ]
    if (report_count != row["retained_attempt_reports"] or len(configurations) != row["configurations"]
            or summary["first_attempt_unobserved"]
            or any(summary[key] != row[key] for key in ("first_attempt_passed", "latest_attempt_passed"))
            or failures != row["failed_first_attempts"]):
        raise ValueError(f"retained counts or first-attempt failures differ for run {run}")
    return {"run": row["run"], "summary_sha256": digest, "reports": report_count,
            "configurations": len(configurations), "first_attempt_passed": summary["first_attempt_passed"],
            "latest_attempt_passed": summary["latest_attempt_passed"],
            "first_attempt_hash_mismatches": sum(row["wheel_hash_mismatch"] for row in failures)}


def audit(evidence, index_sha, *, archive_path=None):
    index_bytes = evidence.read_bytes()
    if sha256(index_bytes).hexdigest() != index_sha:
        raise ValueError("evidence index SHA-256 differs from the expected digest")
    index = json.loads(index_bytes)
    archive = index["retained_attempt_archive"]
    release = index["release_tag"]
    wheel = GitHubWheel(REPOSITORY, release.removeprefix("v"), index["wheel_sha256"])
    source_sha = index["source_sha256"]
    with (archive_path or evidence.parent / archive["path"]).open("rb") as handle:
        payload = handle.read(archive["size_bytes"] + 1)
    if len(payload) != archive["size_bytes"] or sha256(payload).hexdigest() != archive["sha256"]:
        raise ValueError("attempt archive size or SHA-256 differs from the evidence index")

    runs = {}
    for row in index["runs"]:
        url = row["run"]
        run = url.removeprefix(RUN_URL)
        if not url.startswith(RUN_URL) or not re.fullmatch(r"[1-9][0-9]*", run) or run in runs:
            raise ValueError(f"invalid or duplicate GitHub Actions run: {url}")
        runs[run] = row
    if not runs or len(runs) != archive["matrices"]:
        raise ValueError("matrix count differs from the evidence index")
    with TemporaryDirectory(prefix="verify-anything-install-archive-") as temp:
        directory = Path(temp)
        _stage_reports(payload, directory, runs, archive["reports"])
        matrices = [_reproduce(directory, run, row, wheel, source_sha) for run, row in runs.items()]

    totals = {key: sum(matrix[key] for matrix in matrices) for key in (
        "configurations", "first_attempt_passed", "latest_attempt_passed", "first_attempt_hash_mismatches",
    )}
    if (totals["configurations"] != index["configuration_runs"]
            or any(totals[key] != index[key] for key in totals if key != "configurations")):
        raise ValueError("aggregate benchmark counts differ from the evidence index")
    return {"schema_version": 1, "evidence_index_sha256": index_sha, "archive_sha256": archive["sha256"],
            "release_tag": release, "wheel_sha256": wheel.digest, "source_sha256": source_sha,
            "reports": archive["reports"], "matrices": matrices, **totals, "independent_onboarding_measured": False}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--evidence", type=Path, required=True)
    parser.add_argument("--evidence-sha256", required=True)
    parser.add_argument("--archive", type=Path, help="use a separate copy of the pinned attempt archive")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    try:
        result = audit(args.evidence, args.evidence_sha256, archive_path=args.archive)
        with args.out.open("xb") as destination:
            destination.write(canonical(result) + b"\n")
    except (OSError, EOFError, TarError, TypeError, ValueError, KeyError) as error:
        parser.error(str(error))
    print(f"Verified {result['reports']} reports across {len(result['matrices'])} benchmark matrices.")


if __name__ == "__main__":
    main()
