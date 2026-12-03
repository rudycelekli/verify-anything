"""Compare the README's two offline installs on one exact published wheel."""

import argparse
from hashlib import sha256
from pathlib import Path
import platform
from shutil import rmtree, which
from statistics import median
import subprocess
import sys
from tempfile import TemporaryDirectory

from .onboarding import GitHubWheel, PinnedWheel, canonical, check_demo_replay, check_demo_with_replay, child_environment
from .public_quick_start import OFFLINE_PROXIES, _accepted_demo, _commands, _demo_output, _run, _shell_blocks


def _verify_installed(directory, wheel, environment):
    checkout = str(Path(__file__).resolve().parents[1])
    subprocess.run([
        directory / ".venv/bin/python", "-I", "-c",
        "import sys; from pathlib import Path; sys.path.insert(0, sys.argv[1]); "
        "from benchmarks.reviewer_manifest import verify_installed_wheel; "
        "verify_installed_wheel(Path.cwd(), {'path': sys.argv[2], 'sha256': sys.argv[3]})",
        checkout, wheel.name, wheel.digest,
    ], cwd=directory, env=environment, check=True, capture_output=True, timeout=30)


def _controls(command, directory, wheel, environment):
    path = directory / wheel.name
    path.write_bytes(wheel.content + b"changed")
    failure = subprocess.run(["sh", "-c", command], cwd=directory, env=environment,
                             capture_output=True, timeout=30)
    if failure.returncode == 0 or b"SHA-256 mismatch" not in failure.stderr or (directory / ".venv").exists():
        raise ValueError("offline instructions must reject a changed wheel before environment setup")
    path.write_bytes(wheel.content)
    existing = directory / ".venv"
    existing.mkdir()
    marker = existing / "keep.txt"
    marker.write_text("existing environment", encoding="utf-8")
    failure = subprocess.run(["sh", "-c", command], cwd=directory, env=environment,
                             capture_output=True, timeout=30)
    if (failure.returncode == 0 or list(existing.iterdir()) != [marker]
            or marker.read_text(encoding="utf-8") != "existing environment"):
        raise ValueError("offline instructions must preserve the existing environment")


def compare(document, wheel, repository, version, *, pairs, automatic_demo=False):
    if pairs < 2 or pairs % 2:
        raise ValueError("the comparison requires an even number of pairs")
    uv = which("uv")
    if uv is None:
        raise ValueError("uv must be installed for this comparison")
    uv_version = subprocess.check_output([uv, "--version"], text=True, timeout=10).strip()
    scripts = {}
    for name, heading in (("pip", "### Offline fallback"), ("uv", "### Offline install with uv")):
        script = _shell_blocks(document, heading)[0]
        if wheel.name not in script or wheel.digest not in script:
            raise ValueError(f"the {name} offline commands must pin the approved wheel")
        scripts[name] = script
    replay = None if automatic_demo else _commands(document, GitHubWheel(repository, version, wheel.digest))[1]

    trials = []
    with TemporaryDirectory(prefix="verify-anything-offline-comparison-") as temporary:
        root = Path(temporary).resolve()
        environment = child_environment(root) | OFFLINE_PROXIES | {"VERIFY_ANYTHING_PYTHON": sys.executable}
        environment["PATH"] = f"{Path(uv).parent}:{environment['PATH']}"
        for name, script in scripts.items():
            controls = root / f"{name}-controls"
            controls.mkdir()
            _controls(script, controls, wheel, environment)
        for index in range(pairs):
            order = tuple(scripts) if index % 2 == 0 else tuple(reversed(scripts))
            results = {}
            for name in order:
                directory = root / f"{index}-{name} fresh"
                directory.mkdir()
                wheel.stage(directory)
                output, install_ms = _run(scripts[name], directory, environment)
                if replay is None:
                    demo = check_demo_with_replay(_demo_output(output))
                    measured = {"elapsed_ms": install_ms, "run_id": demo["cases"][0]["run_id"],
                                "automatic_replay_run_ids": [case["run_id"] for case in demo["cases"]]}
                else:
                    accepted = _accepted_demo(output)
                    output, replay_ms = _run(replay, directory, environment)
                    check_demo_replay(output, accepted)
                    measured = {"install_and_demo_ms": install_ms, "replay_ms": replay_ms,
                                "first_replay_ms": install_ms + replay_ms, "run_id": accepted["run_id"]}
                _verify_installed(directory, wheel, environment)
                results[name] = measured
                rmtree(directory)
            trials.append({"order": order, "results": results})
    run_ids = {row["run_id"] for trial in trials for row in trial["results"].values()}
    if len(run_ids) != 2 * pairs:
        raise ValueError("offline installations must produce distinct demo receipts")
    automatic_ids = {run_id for trial in trials for result in trial["results"].values()
                     for run_id in result.get("automatic_replay_run_ids", ())}
    if automatic_demo and len(automatic_ids) != 6 * pairs:
        raise ValueError("automatic demo replay must produce three distinct receipts per installation")
    metric = "elapsed_ms" if automatic_demo else "first_replay_ms"
    medians = {name: median(trial["results"][name][metric] for trial in trials) for name in scripts}
    paired = median(trial["results"]["uv"][metric] - trial["results"]["pip"][metric]
                    for trial in trials)
    return {
        "schema_version": 1, "scope": ("Automated offline install from a staged wheel through all three demo replays."
                                      if automatic_demo else "Automated offline install from a staged wheel through accepted demo replay."),
        "wheel": wheel.describe(), "readme_sha256": sha256(document).hexdigest(), "uv_version": uv_version,
        "host": {"system": platform.system(), "machine": platform.machine(), "python": platform.python_version()},
        "pairs": pairs, "successful_replays": len(run_ids), "changed_wheel_rejected": True,
        "existing_environment_preserved": True, "installed_payload_matches_wheel": True,
        ("median_replay_completion_ms" if automatic_demo else "median_first_replay_ms"): medians,
        "paired_median_uv_minus_pip_ms": paired,
        "trials": trials, "independent_onboarding_measured": False,
        **({"automatic_replay_receipts": len(automatic_ids)} if automatic_demo else {}),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("readme", "wheel", "out"):
        parser.add_argument(f"--{name}", required=True, type=Path)
    for name in ("repository", "version", "wheel-sha256"):
        parser.add_argument(f"--{name}", required=True)
    parser.add_argument("--pairs", type=int, default=8)
    parser.add_argument("--automatic-demo", action="store_true", help="validate all three receipts from demo --replay")
    args = parser.parse_args()
    try:
        wheel = PinnedWheel.read(args.wheel, args.wheel_sha256)
        result = compare(args.readme.read_bytes(), wheel, args.repository, args.version,
                         pairs=args.pairs, automatic_demo=args.automatic_demo)
        with args.out.open("xb") as output:
            output.write(canonical(result) + b"\n")
    except subprocess.CalledProcessError as error:
        parser.error(error.stderr.decode("utf-8", errors="replace"))
    except (OSError, ValueError, KeyError, IndexError, subprocess.TimeoutExpired) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
