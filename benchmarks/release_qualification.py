"""Bind a candidate compatibility summary to a selected release build."""

import argparse
import json
from pathlib import Path
import sys

from .public_install_summary import PYTHONS, RUNNERS


def validate(report, *, commit, ci_run, harness, version, wheel_sha, source_sha):
    pins = {"source_revision": commit, "source_ci_run": ci_run, "harness_revision": harness,
            "version": version, "wheel_sha256": wheel_sha}
    if (type(report) is not dict or type(report.get("schema_version")) is not int or report["schema_version"] != 1
            or report.get("scope") != "automated-candidate-install-and-replay"
            or any(report.get(key) != value for key, value in pins.items())):
        raise ValueError("compatibility summary belongs to a different build, artifact, or harness")
    audited_source = report["source_sha256"]
    if audited_source is not None and audited_source != source_sha:
        raise ValueError("compatibility summary belongs to a different source archive")
    expected = {(runner, python): host for runner, host in RUNNERS.items() for python in PYTHONS}
    extras_passed = extras_unavailable = 0
    for row in report["configurations"]:
        runner, minor = row["runner"], row["python_minor"]
        host = expected.pop((runner, minor), None)
        if (host != (row["system"], row["machine"]) or row["core"] != "PASS"
                or not row["python"].startswith(f"{minor}.")):
            raise ValueError(f"missing or invalid clean install and replay for {runner}, Python {minor}")
        extras = row["extras"]
        if extras == "PASS" and audited_source is not None:
            extras_passed += 1
        elif extras == "UNAVAILABLE" and audited_source is not None and runner == "macos-15-intel":
            extras_unavailable += 1
        elif extras != "NOT_REQUESTED" or audited_source is not None:
            raise ValueError(f"unexpected extras result for {runner}, Python {minor}")
    total = len(RUNNERS) * len(PYTHONS)
    all_extras = extras_passed == total if audited_source is not None else None
    if (expected or report.get("receipts_complete") is not True or report.get("core_passed") != total
            or report.get("extras_passed") != extras_passed or report.get("extras_unavailable") != extras_unavailable
            or report["all_extras_passed"] is not all_extras):
        raise ValueError("compatibility summary has incomplete or inconsistent coverage")
    return extras_passed, extras_unavailable


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("report", type=Path)
    for name in ("commit", "ci-run", "harness", "version", "wheel-sha", "source-sha"):
        parser.add_argument(f"--{name}", required=True)
    args = parser.parse_args()
    try:
        report = json.loads(args.report.read_bytes())
        passed, unavailable = validate(report, commit=args.commit, ci_run=args.ci_run, harness=args.harness,
                                       version=args.version, wheel_sha=args.wheel_sha, source_sha=args.source_sha)
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as error:
        print(f"release qualification: {error}", file=sys.stderr)
        return 1
    print(f"Verified core compatibility in all {len(RUNNERS) * len(PYTHONS)} configurations. "
          f"Extras: {passed} passed, {unavailable} unavailable.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
