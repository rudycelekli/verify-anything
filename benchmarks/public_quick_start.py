"""Exercise the public install and replay commands from the README or participant protocol."""

import argparse
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import platform
import re
from shutil import copyfile
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import perf_counter_ns

from .onboarding import GitHubWheel, canonical, check_demo, check_demo_replay, child_environment


def _shell_blocks(document, heading):
    section = document.decode("utf-8").split(f"{heading}\n", 1)[1].split("\n## ", 1)[0]
    return re.findall(r"^\x60{3}sh\n(.*?)^\x60{3}$", section, re.MULTILINE | re.DOTALL)


OFFLINE_PROXIES = dict.fromkeys(("https_proxy", "http_proxy", "all_proxy"), "http://127.0.0.1:1")


def _commands(document, wheel, *, study_protocol=False, supplied_wheel=False):
    heading = "## Participant commands" if study_protocol else "## Quick start"
    blocks = _shell_blocks(document, heading)
    expected = (wheel.name, wheel.digest) if supplied_wheel else (f"{wheel.url}#sha256={wheel.digest}",)
    if len(blocks) < 2 or any(pin not in blocks[0] for pin in expected):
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


def _accepted_demo(output):
    # pip prints status lines before the demo JSON.
    lines = output.splitlines()
    first_line = next((index for index, line in enumerate(lines) if line.startswith(b"{")), None)
    if first_line is None:
        raise ValueError("README commands did not produce a demo result")
    demo = check_demo(b"\n".join(lines[first_line:]), with_evidence=True)
    return next(case for case in demo["cases"] if case["verdict"] == "ACCEPTED")


def _check_installed_wheel(directory, environment, wheel, venv, *, source_url=None):
    provenance = subprocess.check_output([
        directory / venv / "bin/python", "-I", "-c",
        "from importlib.metadata import distribution; print(distribution('verify-anything').read_text('direct_url.json'))",
    ], cwd=directory, env=environment, timeout=30)
    direct = json.loads(provenance)
    if direct["url"] != (source_url or wheel.url) or direct["archive_info"]["hashes"]["sha256"] != wheel.digest:
        raise ValueError("the commands did not install the approved public wheel")


def _pip_failure_environment(directory, environment, failures):
    driver = directory / "python"
    # Inject the certificate failure via real pip's command line. The runner
    # starts as the bootstrap interpreter, then instruments the new venv.
    driver.write_text(f"#!{sys.executable}\n" + r'''
import json
import os
from pathlib import Path
from shlex import quote
import subprocess
import sys

args = sys.argv[1:]
if args[0] != "--venv-interpreter":
    status = subprocess.call([sys.executable, *args])
    if status == 0 and args[:3] == ["-I", "-m", "venv"]:
        python = Path(args[3]) / "bin/python"
        python.rename(python.with_name("python-real"))
        launcher = quote(str(Path(sys.argv[0]).resolve()))
        python.write_text(f'#!/bin/sh\nexec {launcher} --venv-interpreter "$0" "$@"\n')
        python.chmod(0o700)
    raise SystemExit(status)

python = Path(args[1]).with_name("python-real")
args = args[2:]
if args[:4] == ["-I", "-m", "pip", "--isolated"] and "install" in args:
    trace = Path(os.environ["VERIFY_ANYTHING_RETRY_TRACE"])
    attempts = len(trace.read_bytes().splitlines()) if trace.exists() else 0
    with trace.open("a", encoding="utf-8") as stream:
        stream.write(json.dumps(args) + "\n")
    if attempts < int(os.environ["VERIFY_ANYTHING_PIP_FAILURES"]):
        args += ["--retries", "0", "--cert", str(trace.with_name("missing-ca.pem"))]
os.execv(python, [str(python), *args])
''', encoding="utf-8")
    driver.chmod(0o700)
    trace = directory / "pip-attempts.jsonl"
    return trace, environment | {
        "VERIFY_ANYTHING_PYTHON": str(driver),
        "VERIFY_ANYTHING_RETRY_TRACE": str(trace),
        "VERIFY_ANYTHING_PIP_FAILURES": str(failures),
    }


def _check_transient_install_retry(directory, environment, wheel, install, replay):
    directory.mkdir()
    trace, hooked = _pip_failure_environment(directory, environment, 1)
    result = subprocess.run(["sh", "-c", install], cwd=directory, env=hooked, capture_output=True,
                            check=True, timeout=120)
    attempts = [json.loads(line) for line in trace.read_bytes().splitlines()]
    pinned = f"{wheel.url}#sha256={wheel.digest}"
    if (b"missing-ca.pem" not in result.stderr or result.stderr.count(b"Retrying once") != 1
            or len(attempts) != 2 or any(pinned not in args for args in attempts)):
        raise ValueError("README must recover from the first failure with one pinned retry")
    accepted = _accepted_demo(result.stdout)
    output, _ = _run(replay, directory, environment)
    check_demo_replay(output, accepted)
    _check_installed_wheel(directory, environment, wheel, ".venv")
    return {"initial_failure_detected": True, "pip_attempts": len(attempts), "accepted_replay": True,
            "run_id": accepted["run_id"]}


def _check_install_retry(directory, environment, wheel, install, replay):
    directory.mkdir()
    trace, hooked = _pip_failure_environment(directory, environment, 2)
    failed = subprocess.run(["sh", "-c", install], cwd=directory, env=hooked, capture_output=True, timeout=120)
    if len(trace.read_bytes().splitlines()) != 2:
        raise ValueError("README must stop after two failed pip attempts")
    previous = directory / ".venv/pyvenv.cfg"
    evidence = directory / "demo-evidence"
    if (failed.returncode == 0 or b"missing-ca.pem" not in failed.stderr
            or failed.stderr.count(b"Retrying once") != 1 or not previous.is_file()
            or evidence.exists() or (directory / ".venv/demo.json").exists()
            or (directory / ".venv/demo-evidence").exists()):
        raise ValueError("README retry control must fail during download without starting the demo")
    def original_files():
        return {
            path: path.readlink() if path.is_symlink() else sha256(path.read_bytes()).digest()
            for path in previous.parent.rglob("*") if path.is_symlink() or path.is_file()
        }

    original_environment = original_files()
    evidence.write_text("pre-existing file from another workflow", encoding="utf-8")
    venv = ".venv retry"
    retry_environment = environment | {"VERIFY_ANYTHING_DEMO_ENV": venv}
    output, _ = _run(install, directory, retry_environment)
    accepted = _accepted_demo(output)
    output, _ = _run(replay, directory, retry_environment)
    check_demo_replay(output, accepted)
    _check_installed_wheel(directory, retry_environment, wheel, venv)
    if original_files() != original_environment or evidence.read_text() != "pre-existing file from another workflow":
        raise ValueError("retry changed the original environment or the working directory's evidence path")
    return {"download_failure_detected": True, "original_environment_preserved": True, "accepted_replay": True,
            "unrelated_evidence_path_preserved": True, "run_id": accepted["run_id"]}


def _with_shadowed_module(directory, environment):
    shadow = directory / "other-checkout"
    shadow.mkdir()
    (shadow / "verify_anything.py").write_text('raise RuntimeError("unexpected verifier import from PYTHONPATH")\n',
                                               encoding="utf-8")
    return environment | {"PYTHONPATH": str(shadow)}


def _with_custom_pip_settings(directory, environment):
    config = directory / "pip.conf"
    config.write_text(f"[install]\ntarget = {directory / 'configured-target'}\n", encoding="utf-8")
    for module in ("pip", "venv"):
        (Path(environment["PYTHONPATH"]) / f"{module}.py").write_text(
            f'raise RuntimeError("unexpected {module} import from PYTHONPATH")\n', encoding="utf-8"
        )
    return environment | {"PIP_CONFIG_FILE": str(config), "PIP_TARGET": str(directory / "environment-target")}


def _require_default_pip_target(directory):
    if any((directory / target).exists() for target in ("environment-target", "configured-target")):
        raise ValueError("the documented install used a caller-supplied pip target")


def _check_offline_install(directory, environment, document, wheel, offline_wheel, replay):
    directory.mkdir()
    blocks = _shell_blocks(document, "### Offline fallback")
    if not blocks or wheel.name not in blocks[0] or wheel.digest not in blocks[0]:
        raise ValueError("the offline instructions must pin the approved wheel")
    install = blocks[0]
    approved = offline_wheel.read_bytes()
    if sha256(approved).hexdigest() != wheel.digest:
        raise ValueError("offline test requires the exact published wheel")
    path = directory / wheel.name
    env = _with_custom_pip_settings(directory, _with_shadowed_module(directory, environment | OFFLINE_PROXIES))
    missing = subprocess.run(["sh", "-c", install], cwd=directory, env=env, capture_output=True, timeout=30)
    if missing.returncode == 0 or b"Wheel not found" not in missing.stderr or (directory / ".venv").exists():
        raise ValueError("the offline instructions must report a missing wheel before creating an environment")
    path.write_bytes(approved + b"changed bytes")
    failed = subprocess.run(["sh", "-c", install], cwd=directory, env=env, capture_output=True, timeout=30)
    if failed.returncode == 0 or b"Wheel SHA-256 mismatch" not in failed.stderr or (directory / ".venv").exists():
        raise ValueError("the offline instructions must reject altered bytes before creating an environment")
    path.write_bytes(approved)
    output, _ = _run(install, directory, env)
    accepted = _accepted_demo(output)
    output, _ = _run(replay, directory, env)
    check_demo_replay(output, accepted)
    _check_installed_wheel(directory, env, wheel, ".venv", source_url=path.as_uri())
    _require_default_pip_target(directory)
    return {"custom_pip_settings_ignored": True, "missing_wheel_reported_before_setup": True, "changed_wheel_rejected_before_setup": True,
            "installed_from_local_file": True, "shadowed_module_ignored": True,
            "accepted_replay": True, "run_id": accepted["run_id"]}


def exercise(document, wheel, *, study_protocol=False, study_wheel=None, study_proof=None, check_retry=False,
             offline_wheel=None, supplied_wheel=False, check_module_isolation=False):
    if study_wheel is not None and not study_protocol:
        raise ValueError("a study wheel requires the participant protocol")
    if study_proof is not None and study_wheel is None:
        raise ValueError("retaining study evidence requires an exact study wheel")
    if (check_retry or offline_wheel is not None) and study_protocol:
        raise ValueError("fallback testing requires the public README")
    if supplied_wheel and study_wheel is None:
        raise ValueError("a supplied-wheel study requires the exact installed study wheel")
    install_command, replay_command = _commands(document, wheel, study_protocol=study_protocol,
                                                supplied_wheel=supplied_wheel)
    captured = {}
    with TemporaryDirectory(prefix="verify-anything-readme-") as work:
        directory = Path(work).resolve()
        environment = child_environment(directory)
        environment["VERIFY_ANYTHING_PYTHON"] = sys.executable
        existing = directory / "existing-environment"
        existing.mkdir()
        if supplied_wheel:
            for destination in (directory, existing):
                copyfile(study_wheel, destination / wheel.name)
            environment.update(OFFLINE_PROXIES)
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
            study_pin = prepare(observer, wheel, study_wheel, document, supplied_wheel=supplied_wheel)
        started_at = datetime.now(timezone.utc).isoformat()
        study_started = perf_counter_ns()
        if check_retry or check_module_isolation:
            run_environment = _with_shadowed_module(directory, environment)
            captured["shadowed_module_ignored"] = True
        else:
            run_environment = environment
        if check_retry:
            run_environment = _with_custom_pip_settings(directory, run_environment)
        output, install_ms = _run(install_command, directory, run_environment)
        if check_retry:
            _require_default_pip_target(directory)
            captured["custom_pip_settings_ignored"] = True
        accepted = _accepted_demo(output)
        manual_run_id = "RUN_ID" in replay_command
        if manual_run_id:
            replay_command = replay_command.replace("RUN_ID", accepted["run_id"])
        output, replay_ms = _run(replay_command, directory, run_environment)
        finished_at = datetime.now(timezone.utc).isoformat()
        elapsed_seconds = (perf_counter_ns() - study_started) / 1e9
        check_demo_replay(output, accepted)
        source_url = (directory / wheel.name).as_uri() if supplied_wheel else None
        _check_installed_wheel(directory, environment, wheel, ".venv", source_url=source_url)
        if check_retry:
            captured["transient_install_retry"] = _check_transient_install_retry(
                directory / "transient-install-failure", environment, wheel, install_command, replay_command,
            )
            captured["install_retry"] = _check_install_retry(directory / "failed-install", environment, wheel,
                                                             install_command, replay_command)
        if offline_wheel is not None:
            captured["offline_install"] = _check_offline_install(directory / "offline-install", environment, document,
                                                                 wheel, offline_wheel, replay_command)
        if study_protocol:
            install_report = directory / "install.json"
            wheel.validate_install_report(json.loads(install_report.read_bytes()), source_url=source_url)
            replay_report = (directory / "replay.json").read_bytes()
            if replay_report != output:
                raise ValueError("captured replay differs from the displayed result")
            captured.update({
                "install_report_sha256": sha256(install_report.read_bytes()).hexdigest(),
                "replay_output_sha256": sha256(replay_report).hexdigest(),
            })
            if study_wheel is not None:
                captured["handoff"] = exercise_intake(observer, study_pin, directory,
                                                      started_at=started_at, finished_at=finished_at,
                                                      elapsed_seconds=elapsed_seconds, proof=study_proof,
                                                      wrong_route_url=wheel.url if supplied_wheel else None)
    document_pin = "protocol_sha256" if study_protocol else "readme_sha256"
    return {
        "schema_version": 1,
        "scope": "automated-supplied-wheel-protocol" if supplied_wheel else (
            "automated-participant-protocol" if study_protocol else "automated-readme-quick-start"
        ),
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
    parser.add_argument("--supplied-wheel-study", action="store_true", help="rehearse an offline participant protocol")
    parser.add_argument("--check-retry", action="store_true", help="exercise recovery from a failed wheel download")
    parser.add_argument("--check-module-isolation", action="store_true", help="exercise commands with a shadow module on PYTHONPATH")
    parser.add_argument("--offline-wheel", type=Path, help="check the documented offline fallback using this exact wheel")
    parser.add_argument("--repository", required=True)
    parser.add_argument("--version", required=True)
    parser.add_argument("--wheel-sha256", required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    try:
        document = args.study_protocol or args.readme
        report = exercise(document.read_bytes(), GitHubWheel(args.repository, args.version, args.wheel_sha256),
                          study_protocol=args.study_protocol is not None, study_wheel=args.study_wheel,
                          study_proof=args.study_proof, check_retry=args.check_retry, offline_wheel=args.offline_wheel,
                          supplied_wheel=args.supplied_wheel_study, check_module_isolation=args.check_module_isolation)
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
