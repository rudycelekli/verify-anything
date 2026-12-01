"""Exercise the actual public install and replay commands printed in the README."""

import argparse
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


def _commands(readme, wheel):
    section = readme.decode("utf-8").split("## Quick start\n", 1)[1].split("\n## ", 1)[0]
    blocks = re.findall(r"^\x60{3}sh\n(.*?)^\x60{3}$", section, re.MULTILINE | re.DOTALL)
    if len(blocks) < 2 or f"{wheel.url}#sha256={wheel.digest}" not in blocks[0] or blocks[1].count("RUN_ID") != 1:
        raise ValueError("the README quick start does not match the approved public wheel and replay procedure")
    return blocks[0], blocks[1]


def _run(command, directory, environment):
    started = perf_counter_ns()
    result = subprocess.run(["sh", "-c", command], cwd=directory, env=environment,
                            capture_output=True, check=True, timeout=120)
    return result.stdout, (perf_counter_ns() - started) / 1e6


def exercise(readme, wheel):
    install_command, replay_command = _commands(readme, wheel)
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
        output, install_ms = _run(install_command, directory, environment)
        # pip prints status lines before the demo JSON.
        lines = output.splitlines()
        first_line = next((index for index, line in enumerate(lines) if line.startswith(b"{")), None)
        if first_line is None:
            raise ValueError("README commands did not produce a demo result")
        demo = check_demo(b"\n".join(lines[first_line:]), with_evidence=True)
        accepted = next(case for case in demo["cases"] if case["verdict"] == "ACCEPTED")
        output, replay_ms = _run(replay_command.replace("RUN_ID", accepted["run_id"]), directory, environment)
        check_demo_replay(output, accepted)
        provenance = subprocess.check_output([
            directory / ".venv/bin/python", "-I", "-c",
            "from importlib.metadata import distribution; print(distribution('verify-anything').read_text('direct_url.json'))",
        ], cwd=directory, env=environment, timeout=30)
        direct = json.loads(provenance)
        if direct["url"] != wheel.url or direct["archive_info"]["hashes"]["sha256"] != wheel.digest:
            raise ValueError("the README did not install the approved public wheel")
    return {
        "schema_version": 1, "scope": "automated-readme-quick-start", "passed": True,
        "readme_sha256": sha256(readme).hexdigest(), "wheel": wheel.describe(),
        "host": {"system": platform.system(), "machine": platform.machine(), "python": platform.python_version()},
        "install_and_demo_ms": install_ms, "accepted_replay_ms": replay_ms,
        "accepted_run_id": accepted["run_id"],
        "existing_environment_preserved": True,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--readme", type=Path, required=True)
    parser.add_argument("--repository", required=True)
    parser.add_argument("--version", required=True)
    parser.add_argument("--wheel-sha256", required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    try:
        report = exercise(args.readme.read_bytes(), GitHubWheel(args.repository, args.version, args.wheel_sha256))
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
