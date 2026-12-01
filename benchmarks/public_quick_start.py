"""Exercise the public install and replay commands from the README or participant protocol."""

import argparse
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import platform
import re
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import perf_counter_ns

from .onboarding import GitHubWheel, canonical, check_demo, check_demo_replay, child_environment


def _commands(document, wheel, *, study_protocol=False):
    heading = "Participant commands" if study_protocol else "Quick start"
    section = document.decode("utf-8").split(f"## {heading}\n", 1)[1].split("\n## ", 1)[0]
    blocks = re.findall(r"^\x60{3}sh\n(.*?)^\x60{3}$", section, re.MULTILINE | re.DOTALL)
    if len(blocks) < 2 or f"{wheel.url}#sha256={wheel.digest}" not in blocks[0]:
        raise ValueError("the documented commands do not match the approved public wheel and replay procedure")
    placeholders = blocks[1].count("RUN_ID")
    if placeholders > 1 or (study_protocol and placeholders != 1):
        raise ValueError("the documented replay procedure has an invalid run ID placeholder")
    return blocks[0], blocks[1]


def _run(command, directory, environment):
    started = perf_counter_ns()
    result = subprocess.run(["sh", "-c", command], cwd=directory, env=environment,
                            capture_output=True, check=True, timeout=120)
    return result.stdout, (perf_counter_ns() - started) / 1e6


def exercise(document, wheel, *, study_protocol=False, study_wheel=None, study_proof=None):
    if study_wheel is not None and not study_protocol:
        raise ValueError("a study wheel requires the participant protocol")
    if study_proof is not None and study_wheel is None:
        raise ValueError("retaining study evidence requires an exact study wheel")
    install_command, replay_command = _commands(document, wheel, study_protocol=study_protocol)
    captured = {}
    with TemporaryDirectory(prefix="verify-anything-readme-") as work:
        directory = Path(work).resolve()
        environment = child_environment(directory)
        environment["VERIFY_ANYTHING_PYTHON"] = sys.executable
        existing = directory / "existing-environment"
        existing.mkdir()
        sentinel = existing / ".venv/keep.txt"
        sentinel.parent.mkdir()
        sentinel.write_text("existing environment", encoding="utf-8")
        refused = subprocess.run(["sh", "-c", install_command], cwd=existing, env=environment,
                                 capture_output=True, timeout=30)
        if (refused.returncode == 0 or list(sentinel.parent.iterdir()) != [sentinel]
                or sentinel.read_text(encoding="utf-8") != "existing environment"
                or (existing / "demo-evidence").exists()):
            raise ValueError("README install must preserve an existing environment")
        if study_wheel is not None:
            from .onboarding_handoff_check import exercise_intake, prepare

            observer = directory / "observer"
            study_pin = prepare(observer, wheel, study_wheel, document)
        started_at = datetime.now(timezone.utc).isoformat()
        study_started = perf_counter_ns()
        output, install_ms = _run(install_command, directory, environment)
        # pip prints status lines before the demo JSON.
        lines = output.splitlines()
        first_line = next((index for index, line in enumerate(lines) if line.startswith(b"{")), None)
        if first_line is None:
            raise ValueError("README commands did not produce a demo result")
        demo = check_demo(b"\n".join(lines[first_line:]), with_evidence=True)
        accepted = next(case for case in demo["cases"] if case["verdict"] == "ACCEPTED")
        manual_run_id = "RUN_ID" in replay_command
        if manual_run_id:
            replay_command = replay_command.replace("RUN_ID", accepted["run_id"])
        output, replay_ms = _run(replay_command, directory, environment)
        finished_at = datetime.now(timezone.utc).isoformat()
        elapsed_seconds = (perf_counter_ns() - study_started) / 1e9
        check_demo_replay(output, accepted)
        provenance = subprocess.check_output([
            directory / ".venv/bin/python", "-I", "-c",
            "from importlib.metadata import distribution; print(distribution('verify-anything').read_text('direct_url.json'))",
        ], cwd=directory, env=environment, timeout=30)
        direct = json.loads(provenance)
        if direct["url"] != wheel.url or direct["archive_info"]["hashes"]["sha256"] != wheel.digest:
            raise ValueError("the commands did not install the approved public wheel")
        if study_protocol:
            install_report = directory / "install.json"
            wheel.check_install_report(install_report)
            replay_report = (directory / "replay.json").read_bytes()
            if replay_report != output:
                raise ValueError("captured replay differs from the displayed result")
            captured = {
                "install_report_sha256": sha256(install_report.read_bytes()).hexdigest(),
                "replay_output_sha256": sha256(replay_report).hexdigest(),
            }
            if study_wheel is not None:
                captured["handoff"] = exercise_intake(observer, study_pin, directory,
                                                      started_at=started_at, finished_at=finished_at,
                                                      elapsed_seconds=elapsed_seconds, proof=study_proof)
    document_pin = "protocol_sha256" if study_protocol else "readme_sha256"
    return {
        "schema_version": 1,
        "scope": "automated-participant-protocol" if study_protocol else "automated-readme-quick-start",
        "passed": True, document_pin: sha256(document).hexdigest(), "wheel": wheel.describe(),
        "host": {"system": platform.system(), "machine": platform.machine(), "python": platform.python_version()},
        "install_and_demo_ms": install_ms, "accepted_replay_ms": replay_ms,
        "accepted_run_id": accepted["run_id"],
        "existing_environment_preserved": True,
        "manual_run_id_required": manual_run_id,
        **captured,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    documents = parser.add_mutually_exclusive_group(required=True)
    documents.add_argument("--readme", type=Path)
    documents.add_argument("--study-protocol", type=Path)
    parser.add_argument("--study-wheel", type=Path, help="exact wheel already installed in the observer environment")
    parser.add_argument("--study-proof", type=Path, help="new directory for reproducible synthetic scoring inputs")
    parser.add_argument("--repository", required=True)
    parser.add_argument("--version", required=True)
    parser.add_argument("--wheel-sha256", required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    try:
        document = args.study_protocol or args.readme
        report = exercise(document.read_bytes(), GitHubWheel(args.repository, args.version, args.wheel_sha256),
                          study_protocol=args.study_protocol is not None, study_wheel=args.study_wheel,
                          study_proof=args.study_proof)
        with args.out.open("xb") as handle:
            handle.write(canonical(report) + b"\n")
    except subprocess.CalledProcessError as error:
        print(error.stderr.decode("utf-8", errors="replace"), file=sys.stderr)
        return 1
    except (OSError, ValueError, KeyError, IndexError, subprocess.TimeoutExpired) as error:
        print(f"public quick start: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
