"""Exercise the public install and replay commands from the README or participant protocol."""

import argparse
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import platform
import re
from shutil import copyfile, which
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


def _demo_output(output):
    # pip prints status lines before the demo JSON.
    lines = output.splitlines()
    first_line = next((index for index, line in enumerate(lines) if line.startswith(b"{")), None)
    if first_line is None:
        raise ValueError("README commands did not produce a demo result")
    return b"\n".join(lines[first_line:])


def _accepted_demo(output):
    demo = check_demo(_demo_output(output), with_evidence=True)
    return next(case for case in demo["cases"] if case["verdict"] == "ACCEPTED")


def _check_installed_wheel(directory, environment, wheel, venv, *, source_url=None, allow_recovery=False):
    provenance = subprocess.check_output([
        directory / venv / "bin/python", "-I", "-c",
        "from importlib.metadata import distribution; print(distribution('verify-anything').read_text('direct_url.json'))",
    ], cwd=directory, env=environment, timeout=30)
    direct = json.loads(provenance)
    approved = {source_url or wheel.url}
    if allow_recovery:
        approved.update(path.as_uri() for path in (directory / venv).glob(f"download.*/{wheel.name}"))
    if direct["url"] not in approved or direct["archive_info"]["hashes"]["sha256"] != wheel.digest:
        raise ValueError("the commands did not install the approved public wheel")
    return direct["url"]


def _pip_failure_environment(directory, environment, *, failed_attempts=1):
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
    if attempts < int(os.environ["VERIFY_ANYTHING_FAILED_ATTEMPTS"]):
        args += ["--retries", "0", "--cert", str(trace.with_name("missing-ca.pem"))]
os.execv(python, [str(python), *args])
''', encoding="utf-8")
    driver.chmod(0o700)
    trace = directory / "pip-attempts.jsonl"
    return trace, environment | {
        "VERIFY_ANYTHING_PYTHON": str(driver),
        "VERIFY_ANYTHING_RETRY_TRACE": str(trace),
        "VERIFY_ANYTHING_FAILED_ATTEMPTS": str(failed_attempts),
    }


def _download_control(directory, environment, *, altered=False, asset_fixture=None, api_denied=False, failed_attempts=1):
    pip_trace, environment = _pip_failure_environment(directory, environment, failed_attempts=failed_attempts)
    curl = which("curl", path=environment["PATH"])
    if curl is None:
        raise ValueError("curl is required to check the documented release recovery")
    asset_driver = directory / "curl"
    asset_driver.write_text(f"#!{sys.executable}\n" + r'''
import json
import os
from pathlib import Path
import sys

args = sys.argv[1:]
Path(os.environ["VERIFY_ANYTHING_ASSET_TRACE"]).write_text(json.dumps(args), encoding="utf-8")
destination = Path(args[args.index("--output") + 1])
if os.environ["VERIFY_ANYTHING_ALTER_ASSET"] == "yes":
    destination.write_bytes(b"synthetic wrong wheel bytes")
elif os.environ["VERIFY_ANYTHING_DENY_ASSET"] == "yes":
    print("curl: (56) The requested URL returned error: 403", file=sys.stderr)
    raise SystemExit(56)
elif os.environ["VERIFY_ANYTHING_ASSET_FIXTURE"]:
    destination.write_bytes(Path(os.environ["VERIFY_ANYTHING_ASSET_FIXTURE"]).read_bytes())
else:
    os.execv(os.environ["VERIFY_ANYTHING_REAL_CURL"], [os.environ["VERIFY_ANYTHING_REAL_CURL"], *args])
''', encoding="utf-8")
    asset_driver.chmod(0o700)
    asset_trace = directory / "asset-request.json"
    return pip_trace, asset_trace, environment | {
        "PATH": f"{directory}:{environment['PATH']}",
        "VERIFY_ANYTHING_ASSET_TRACE": str(asset_trace),
        "VERIFY_ANYTHING_REAL_CURL": curl,
        "VERIFY_ANYTHING_ALTER_ASSET": "yes" if altered else "no",
        "VERIFY_ANYTHING_DENY_ASSET": "yes" if api_denied else "no",
        "VERIFY_ANYTHING_ASSET_FIXTURE": str(asset_fixture.resolve()) if asset_fixture is not None else "",
    }


def _check_retry_pins(pip_trace, asset_trace, wheel, *, retry_original=False):
    attempts = [json.loads(line) for line in pip_trace.read_bytes().splitlines()]
    asset = json.loads(asset_trace.read_bytes())
    if not re.fullmatch(rf"https://api.github.com/repos/{re.escape(wheel.repository)}/releases/assets/[0-9]+", asset[-1]):
        raise ValueError("the retry must use the release asset endpoint for the approved repository")
    path = (asset_trace.parent / asset[asset.index("--output") + 1]).resolve()
    source_url = wheel.url if retry_original else path.as_uri()
    if (path.name != wheel.name or len(attempts) != 2
            or f"{wheel.url}#sha256={wheel.digest}" not in attempts[0]
            or f"{source_url}#sha256={wheel.digest}" not in attempts[1]):
        raise ValueError("both documented install attempts must verify the approved wheel hash")
    for args in attempts:
        if any(args.count(option) != 1 or args[args.index(option) + 1] != value
               for option, value in (("--retries", "0"), ("--timeout", "10"))):
            raise ValueError("both documented install attempts must use the bounded pip network policy")
    return source_url, asset[-1]


def _check_transient_install_retry(directory, environment, wheel, install, replay, *,
                                   asset_fixture=None, api_denied=False, altered=False):
    directory.mkdir()
    pip_trace, asset_trace, hooked = _download_control(directory, environment, asset_fixture=asset_fixture,
                                                       api_denied=api_denied, altered=altered)
    result = subprocess.run(["sh", "-c", install], cwd=directory, env=hooked, capture_output=True,
                            check=True, timeout=120)
    source_url, asset_url = _check_retry_pins(pip_trace, asset_trace, wheel, retry_original=api_denied or altered)
    if b"missing-ca.pem" not in result.stderr or result.stderr.count(b"Retrying once") != 1:
        raise ValueError("README must recover from the first failure with one pinned retry")
    if api_denied and (b"returned error: 403" not in result.stderr
                       or result.stderr.count(b"Retrying the original pinned URL once") != 1):
        raise ValueError("README must recover from the refused asset request with the original pinned URL")
    if altered and (b"Asset response did not match the wheel SHA-256" not in result.stderr
                    or result.stderr.count(b"Retrying the original pinned URL once") != 1):
        raise ValueError("README must reject altered bytes and retry the original pinned URL")
    accepted = _accepted_demo(result.stdout)
    output, _ = _run(replay, directory, environment)
    check_demo_replay(output, accepted)
    _check_installed_wheel(directory, environment, wheel, ".venv", source_url=source_url)
    return {"initial_failure_detected": True, "pip_attempts": 2, "accepted_replay": True,
            "pip_network_policy": {"retries": 0, "socket_timeout_seconds": 10},
            "asset_response": ("simulated-403" if api_denied else "altered-fixture" if altered else
                               "approved-fixture" if asset_fixture else "live"),
            "asset_api_url": asset_url, "run_id": accepted["run_id"]}


def _file_identities(directory):
    return {
        path: path.readlink() if path.is_symlink() else sha256(path.read_bytes()).digest()
        for path in directory.rglob("*") if path.is_symlink() or path.is_file()
    }


def _check_install_retry(directory, environment, wheel, install, replay):
    directory.mkdir()
    pip_trace, asset_trace, hooked = _download_control(directory, environment, altered=True, failed_attempts=2)
    failed = subprocess.run(["sh", "-c", install], cwd=directory, env=hooked, capture_output=True, timeout=120)
    _check_retry_pins(pip_trace, asset_trace, wheel, retry_original=True)
    previous = directory / ".venv/pyvenv.cfg"
    evidence = directory / "demo-evidence"
    if (failed.returncode != 1 or failed.stderr.count(b"missing-ca.pem") != 2
            or b"Asset response did not match the wheel SHA-256" not in failed.stderr
            or failed.stderr.count(b"Retrying once") != 1 or not previous.is_file()
            or evidence.exists() or (directory / ".venv/demo.json").exists()
            or (directory / ".venv/demo-evidence").exists()):
        raise ValueError("README retry control must fail during download without starting the demo")
    original_environment = _file_identities(previous.parent)
    evidence.write_text("pre-existing file from another workflow", encoding="utf-8")
    venv = ".venv retry"
    retry_environment = environment | {"VERIFY_ANYTHING_DEMO_ENV": venv}
    output, _ = _run(install, directory, retry_environment)
    accepted = _accepted_demo(output)
    output, _ = _run(replay, directory, retry_environment)
    check_demo_replay(output, accepted)
    _check_installed_wheel(directory, retry_environment, wheel, venv, allow_recovery=True)
    if (_file_identities(previous.parent) != original_environment
            or evidence.read_text() != "pre-existing file from another workflow"):
        raise ValueError("retry changed the original environment or the working directory's evidence path")
    return {"download_failure_detected": True, "altered_asset_rejected": True,
            "original_environment_preserved": True, "accepted_replay": True,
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


def _check_offline_after_exhaustion(directory, environment, document, wheel, offline_wheel, install, replay):
    directory.mkdir()
    pip_trace, asset_trace, hooked = _download_control(directory, environment, api_denied=True, failed_attempts=2)
    failed = subprocess.run(["sh", "-c", install], cwd=directory, env=hooked, capture_output=True, timeout=120)
    _check_retry_pins(pip_trace, asset_trace, wheel, retry_original=True)
    previous = directory / ".venv"
    if (failed.returncode != 1 or failed.stderr.count(b"missing-ca.pem") != 2
            or b"returned error: 403" not in failed.stderr
            or b"Use the Offline fallback below with a fresh environment name" not in failed.stderr
            or not (previous / "pyvenv.cfg").is_file()
            or (previous / "demo.json").exists() or (previous / "demo-evidence").exists()):
        raise ValueError("exhausted network recovery must stop before the demo and direct users to offline setup")

    original = _file_identities(previous)
    path = directory / wheel.name
    copyfile(offline_wheel, path)
    venv = ".venv offline"
    offline_environment = environment | OFFLINE_PROXIES | {"VERIFY_ANYTHING_DEMO_ENV": venv}
    offline_install = _shell_blocks(document, "### Offline fallback")[0]
    output, _ = _run(offline_install, directory, offline_environment)
    accepted = _accepted_demo(output)
    output, _ = _run(replay, directory, offline_environment)
    check_demo_replay(output, accepted)
    _check_installed_wheel(directory, offline_environment, wheel, venv, source_url=path.as_uri())
    if _file_identities(previous) != original:
        raise ValueError("offline fallback changed the earlier environment")
    return {"pip_attempts": 2, "api_status": 403, "online_exit_status": failed.returncode,
            "demo_started_before_offline_setup": False, "original_environment_preserved": True,
            "accepted_offline_replay": True, "run_id": accepted["run_id"]}


def exercise(document, wheel, *, study_protocol=False, study_wheel=None, study_proof=None, check_retry=False,
             offline_wheel=None, supplied_wheel=False, check_module_isolation=False, check_study_retry=False):
    if study_wheel is not None and not study_protocol:
        raise ValueError("a study wheel requires the participant protocol")
    if study_proof is not None and study_wheel is None:
        raise ValueError("retaining study evidence requires an exact study wheel")
    if (check_retry or offline_wheel is not None) and study_protocol:
        raise ValueError("fallback testing requires the public README")
    if supplied_wheel and study_wheel is None:
        raise ValueError("a supplied-wheel study requires the exact installed study wheel")
    if check_study_retry and (study_wheel is None or supplied_wheel):
        raise ValueError("study retry testing requires the exact public-download study wheel")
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
            from .onboarding_study import prepare_session

            observer = directory / "observer"
            study_pin = prepare(observer, wheel, study_wheel, document, supplied_wheel=supplied_wheel)
            session = prepare_session(observer, plan="plan.json", plan_sha=study_pin,
                                      participant="fixture", out="session-protocol.md")
            if (observer / session["protocol_path"]).read_bytes() != document:
                raise ValueError("session export differs from the participant protocol")
            captured["session_preparation"] = {
                "protocol_sha256": session["protocol_sha256"], "wheel_sha256": session["wheel_sha256"],
                "delivery_route": session["delivery_route"], "platform": session["platform"],
                "deadline_seconds": session["deadline_seconds"],
            }
        started_at = datetime.now(timezone.utc).isoformat()
        study_started = perf_counter_ns()
        if check_retry or check_module_isolation or check_study_retry:
            run_environment = _with_shadowed_module(directory, environment)
            captured["shadowed_module_ignored"] = True
        else:
            run_environment = environment
        if check_retry or check_study_retry:
            run_environment = _with_custom_pip_settings(directory, run_environment)
        if check_study_retry:
            pip_trace, run_environment = _pip_failure_environment(directory, run_environment)
        output, install_ms = _run(install_command, directory, run_environment)
        if check_retry or check_study_retry:
            _require_default_pip_target(directory)
            captured["custom_pip_settings_ignored"] = True
        if check_study_retry:
            attempts = [json.loads(line) for line in pip_trace.read_bytes().splitlines()]
            pin = f"{wheel.url}#sha256={wheel.digest}"
            if len(attempts) != 2 or any(pin not in args for args in attempts):
                raise ValueError("participant protocol must retry once with the same URL and hash pin")
            captured["study_retry"] = {"induced_failure": True, "pip_attempts": len(attempts), "same_pinned_url": True}
        accepted = _accepted_demo(output)
        manual_run_id = "RUN_ID" in replay_command
        if manual_run_id:
            replay_command = replay_command.replace("RUN_ID", accepted["run_id"])
        output, replay_ms = _run(replay_command, directory, run_environment)
        finished_at = datetime.now(timezone.utc).isoformat()
        elapsed_seconds = (perf_counter_ns() - study_started) / 1e9
        check_demo_replay(output, accepted)
        source_url = (directory / wheel.name).as_uri() if supplied_wheel else None
        origin = _check_installed_wheel(directory, environment, wheel, ".venv", source_url=source_url,
                                        allow_recovery=not study_protocol)
        if not study_protocol:
            captured["install_route"] = "direct" if origin == wheel.url else "asset-api-recovery"
        if check_retry:
            captured["transient_install_retry"] = _check_transient_install_retry(
                directory / "transient-install-failure", environment, wheel, install_command, replay_command,
                asset_fixture=offline_wheel,
            )
            captured["asset_api_denied_retry"] = _check_transient_install_retry(
                directory / "denied-asset-download", environment, wheel, install_command, replay_command,
                api_denied=True,
            )
            captured["asset_api_altered_retry"] = _check_transient_install_retry(
                directory / "altered-asset-download", environment, wheel, install_command, replay_command,
                altered=True,
            )
            captured["install_retry"] = _check_install_retry(directory / "failed-install", environment, wheel,
                                                             install_command, replay_command)
        if offline_wheel is not None:
            captured["offline_install"] = _check_offline_install(directory / "offline-install", environment, document,
                                                                 wheel, offline_wheel, replay_command)
            if check_retry:
                captured["offline_after_exhaustion"] = _check_offline_after_exhaustion(
                    directory / "offline-after-exhaustion", environment, document, wheel, offline_wheel,
                    install_command, replay_command,
                )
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
    parser.add_argument("--check-study-retry", action="store_true", help="force one failed install in a public-download trial")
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
                          supplied_wheel=args.supplied_wheel_study, check_module_isolation=args.check_module_isolation,
                          check_study_retry=args.check_study_retry)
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
