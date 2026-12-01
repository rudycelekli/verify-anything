"""Recover redacted hash-mismatch evidence from pinned public install reports."""

import argparse
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
from tarfile import TarError, open as open_archive

from .onboarding import DIGEST, PIP_DOWNLOAD_BYTES, PIP_HASH_MISMATCH, canonical


def mismatch(raw, expected):
    report = json.loads(raw)
    attempt, = report["attempts"]
    step, = [row for row in attempt["steps"] if row["name"] == "install_public_wheel"]
    if (report["core_wheel"]["sha256"] != expected or report["passed"] is not False
            or attempt["passed"] is not False or step["status"] != "FAIL"):
        raise ValueError("expected a failed install of the pinned wheel")
    trace = attempt.get("public_download_trace", {})
    comparison = trace.get("hash_mismatch")
    output = step.get("stdout", "") + "\n" + step.get("stderr", "")
    if comparison:
        approved, observed = comparison["expected_sha256"], comparison["observed_sha256"]
    else:
        match = PIP_HASH_MISMATCH.search(output)
        if not match:
            raise ValueError("the report is missing a hash mismatch")
        approved, observed = match.groups()
    if approved != expected or observed == expected or not DIGEST.fullmatch(observed):
        raise ValueError("the report contains an invalid hash comparison")
    reported_sizes = set(trace.get("reported_download_bytes", ()))
    reported_sizes.update(int(match[1]) for line in output.splitlines() if (match := PIP_DOWNLOAD_BYTES.search(line)))
    return {"observed_sha256": observed, "reported_download_bytes": sorted(reported_sizes),
            "report_sha256": sha256(raw).hexdigest()}


def build(index_path):
    source = index_path.read_bytes()
    index = json.loads(source)
    archive_info = index["retained_attempt_archive"]
    archive_path = index_path.parent / archive_info["path"]
    observations = []
    with archive_path.open("rb") as handle:
        if sha256(handle.read()).hexdigest() != archive_info["sha256"]:
            raise ValueError("attempt archive SHA-256 differs from the evidence index")
        handle.seek(0)
        with open_archive(fileobj=handle, mode="r:gz") as archive:
            for matrix in index["runs"]:
                run = matrix["run"].rsplit("/", 1)[1]
                for case in matrix["failed_first_attempts"]:
                    if not case["wheel_hash_mismatch"]:
                        continue
                    runner, python = case["runner"], case["python"]
                    path = f"{run}/published-smoke-{runner}-{python}-attempt-1/install-replay.json"
                    with archive.extractfile(path) as report:
                        observation = mismatch(report.read(), index["wheel_sha256"])
                    observations.append({"run": matrix["run"], "runner": runner, "python": python} | observation)
    if len(observations) != index["first_attempt_hash_mismatches"]:
        raise ValueError("hash-mismatch observations differ from the evidence index count")
    sizes = Counter(size for row in observations for size in row["reported_download_bytes"])
    return {"schema_version": 1, "wheel_sha256": index["wheel_sha256"],
            "source_evidence_sha256": sha256(source).hexdigest(), "archive_sha256": archive_info["sha256"],
            "distinct_rejected_digests": len({row["observed_sha256"] for row in observations}),
            "reports_without_exact_download_size": sum(not row["reported_download_bytes"] for row in observations),
            "reports_by_reported_byte_count": {str(size): count for size, count in sorted(sizes.items())},
            "observations": observations}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--evidence", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    try:
        report = build(args.evidence)
        with args.out.open("xb") as output:
            output.write(canonical(report) + b"\n")
    except (KeyError, TypeError, ValueError, OSError, TarError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
