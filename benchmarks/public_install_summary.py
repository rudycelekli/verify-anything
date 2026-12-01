"""Summarize every retained attempt to install and replay a published wheel."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import re
import sys

from .onboarding import EXIT_CODES, GitHubWheel, canonical, check_demo, check_demo_replay, timing


RUNNERS = {
    "ubuntu-24.04": ("Linux", "x86_64"),
    "ubuntu-24.04-arm": ("Linux", "aarch64"),
    "macos-15": ("Darwin", "arm64"),
    "macos-15-intel": ("Darwin", "x86_64"),
}
PYTHONS = ("3.11", "3.12", "3.13", "3.14")


def _verified_replay_time(attempt, phase):
    steps = {}
    for step in attempt["steps"]:
        name = step["name"]
        if name in steps or step["status"] != "PASS":
            raise ValueError(f"duplicate or unsuccessful step in a declared pass: {name}")
        steps[name] = step

    def completed(name, expected_exit=0):
        step = steps[name]
        if type(step["exit_code"]) is not int or step["exit_code"] != expected_exit:
            raise ValueError(f"unexpected exit code for {name}")
        return step

    completed("create_fresh_venv")
    completed("install_public_wheel")
    demo = check_demo(completed("first_cli_demo")["stdout"].encode(), with_evidence=True)
    for case in demo["cases"]:
        verdict = case["verdict"]
        step = completed(f"replay_demo_{verdict.lower()}", EXIT_CODES[verdict])
        check_demo_replay(step["stdout"].encode(), case)

    elapsed = attempt["time_to_first_demo_replay_ns"]
    duration = attempt["duration_ns"]
    if type(elapsed) is not int or type(duration) is not int or not 0 <= elapsed <= duration or phase != timing([elapsed]):
        raise ValueError("public replay timing does not match the recorded elapsed time")
    return phase["p50_ms"]


def _attempt(path, number, wheel, system, machine, python):
    payload = path.read_bytes()
    report = json.loads(payload)
    host = report["host"]
    version, = report["attempts"]
    passed = report["passed"]
    if (report["core_wheel"] != wheel.describe() or host["system"] != system or host["machine"] != machine
            or not host["benchmark_python"].startswith(f"{python}.") or type(passed) is not bool
            or version["passed"] is not passed):
        raise ValueError(f"public install report does not match its wheel or configuration: {path.parent.name}")
    attempt = {"run_attempt": number, "passed": passed, "report_sha256": sha256(payload).hexdigest(),
               "python": host["benchmark_python"]}
    if passed:
        install = version["pip_install_report"]
        wheel.validate_install_report(install)
        env = install["environment"]
        if (env["platform_system"] != system or env["platform_machine"] != machine
                or env["python_full_version"] != version["environment"]["python"]):
            raise ValueError(f"invalid successful public replay: {path.parent.name}")
        try:
            attempt["time_to_first_replay_ms"] = _verified_replay_time(version, report["first_demo_replay"])
        except (AttributeError, KeyError, OverflowError, TypeError, ValueError) as error:
            raise ValueError(f"invalid successful public replay: {path.parent.name}: {error}") from error
    else:
        failure = next((step for step in version["steps"] if step["status"] == "FAIL"), {})
        attempt["failed_step"] = failure.get("name")
        mismatch = version.get("public_download_trace", {}).get("hash_mismatch")
        if mismatch is not None:
            observed = mismatch["observed_sha256"]
            if (attempt["failed_step"] != "install_public_wheel" or mismatch["expected_sha256"] != wheel.digest
                    or not re.fullmatch(r"[0-9a-f]{64}", observed) or observed == wheel.digest):
                raise ValueError(f"invalid traced wheel hash mismatch: {path.parent.name}")
            attempt["observed_wheel_sha256"] = observed
        attempt["wheel_hash_mismatch"] = (
            attempt["failed_step"] == "install_public_wheel"
            and (mismatch is not None or "DO NOT MATCH THE HASHES" in failure.get("stderr", ""))
        )
    return attempt


def summarize(root, wheel, source_sha):
    if not re.fullmatch(r"[0-9a-f]{64}", source_sha):
        raise ValueError("expected the published source archive SHA-256")
    rows = []
    for runner, (system, machine) in RUNNERS.items():
        for python in PYTHONS:
            stem = f"published-smoke-{runner}-{python}-attempt-"
            history = []
            for folder in sorted(root.glob(f"{stem}*")):
                number = folder.name.removeprefix(stem)
                if not folder.is_dir() or not re.fullmatch(r"[1-9][0-9]*", number):
                    raise ValueError(f"invalid public-install artifact name: {folder.name}")
                history.append(_attempt(folder / "install-replay.json", int(number), wheel, system, machine, python))
            history.sort(key=lambda attempt: attempt["run_attempt"])
            latest = history[-1] if history else {}
            first = history[0]["passed"] if history and history[0]["run_attempt"] == 1 else None
            rows.append({
                "runner": runner, "system": system, "machine": machine, "python_minor": python,
                "python": latest.get("python"), "first_attempt_passed": first,
                "latest_attempt_passed": latest.get("passed"),
                "time_to_first_replay_ms": latest.get("time_to_first_replay_ms"), "attempt_history": history,
            })
    return {
        "schema_version": 1, "scope": "automated-public-install-and-replay", "release_tag": f"v{wheel.version}",
        "wheel_url": wheel.url, "wheel_sha256": wheel.digest, "source_sha256": source_sha,
        "first_attempt_passed": sum(row["first_attempt_passed"] is True for row in rows),
        "first_attempt_unobserved": sum(row["first_attempt_passed"] is None for row in rows),
        "latest_attempt_passed": sum(row["latest_attempt_passed"] is True for row in rows),
        "recovered_after_failure": sum(row["latest_attempt_passed"] is True and
                                       any(not attempt["passed"] for attempt in row["attempt_history"][:-1]) for row in rows),
        "configurations": rows,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--expected-summary-sha256", help="verify the retained summary digest before writing")
    for name in ("repository", "version", "wheel-sha256", "source-sha256"):
        parser.add_argument(f"--{name}", required=True)
    args = parser.parse_args()
    try:
        wheel = GitHubWheel(args.repository, args.version, args.wheel_sha256)
        report = summarize(args.root, wheel, args.source_sha256)
        payload = canonical(report) + b"\n"
        expected = args.expected_summary_sha256
        if expected is not None:
            if not re.fullmatch(r"[0-9a-f]{64}", expected):
                raise ValueError("expected a lowercase summary SHA-256")
            observed = sha256(payload).hexdigest()
            if observed != expected:
                raise ValueError(f"summary SHA-256 differs from the expected digest (computed {observed})")
        with args.out.open("xb") as handle:
            handle.write(payload)
    except (OSError, ValueError, TypeError, KeyError) as error:
        print(f"public install summary: {error}", file=sys.stderr)
        return 2
    print(f"First attempt: {report['first_attempt_passed']}/{len(report['configurations'])}. "
          f"Latest attempt: {report['latest_attempt_passed']}/{len(report['configurations'])}.")
    return 0 if report["latest_attempt_passed"] == len(report["configurations"]) else 1


if __name__ == "__main__":
    raise SystemExit(main())
