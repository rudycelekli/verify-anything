"""Stage, verify, or seal results for a private baseline packet."""

import argparse
from contextlib import nullcontext, suppress
import os
from pathlib import Path
from selectors import DefaultSelector, EVENT_READ
import signal
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import monotonic, perf_counter_ns

from verify_anything import Contract
from verify_anything.common import canonical_json, digest, fields, read_json, sha256
from verify_anything.contract import MAX_CONTRACT_BYTES, snapshot_limits
from verify_anything.snapshot import capture

from .operator_checkpoint import checkpoint
from .protected_comparison import BASELINES, UNTIMED_ERRORS, _observation, _packet_cases, _plan_cases
from .reviewer_manifest import load_frozen, private_path, private_root, read_bytes, require, write_document


PLAN = "comparison-plan.json"
MAX_VERDICT_BYTES = 4096


def _read_plan(path, plan_sha):
    payload = read_bytes(path)
    require(digest(plan_sha) and sha256(payload) == plan_sha, "comparison plan SHA-256 differs from its pin")
    return payload, read_json(payload)


def _write_snapshot(path, snapshot):
    path.mkdir(mode=0o700)
    directories = []
    for relative, entry in sorted(snapshot.entries.items()):
        member = path / relative
        if entry.data is None:
            member.mkdir(mode=0o700)
            directories.append((member, entry.mode))
        else:
            with member.open("xb") as handle:
                handle.write(entry.data)
            member.chmod(entry.mode)
    for directory, mode in reversed(directories):
        directory.chmod(mode)


def _checked_packet(root, plan_sha):
    _, plan = _read_plan(private_path(root, PLAN), plan_sha)
    cases = _packet_cases(plan)
    require({item.name for item in root.iterdir()} == {PLAN, "cases"}, "unexpected operator packet contents")
    directory = private_path(root, "cases")
    require({item.name for item in directory.iterdir()} == cases.keys(), "operator packet case set differs")
    for identifier, row in cases.items():
        case_dir = private_path(root, f"cases/{identifier}")
        require({item.name for item in case_dir.iterdir()} == {"contract.json", "before", "after"},
                "unexpected operator case contents")
        contract = Contract.from_dict(read_json(read_bytes(private_path(case_dir, "contract.json"), MAX_CONTRACT_BYTES)))
        require(contract.sha256 == row["input"]["contract"], f"operator case {identifier} contract differs")
        limits = snapshot_limits(contract.to_dict())
        for phase in ("before", "after"):
            observed = capture(private_path(case_dir, phase), limits)
            require(observed.sha256 == row["input"][phase], f"operator case {identifier} {phase} differs")
    return plan, cases


def verify_packet(root, plan_sha):
    _, cases = _checked_packet(root, plan_sha)
    return len(cases)


def _report_destination(packet, work, output):
    destination = private_path(work, output)
    require(not destination.is_relative_to(packet), "baseline report must be outside the input packet")
    require(not destination.exists(), "baseline report must use a new file")
    return destination


def _pinned_method(work, plan, method, implementation, protocol):
    require(method in BASELINES, "unknown baseline method")
    pins = plan["methods"][method]
    source = read_bytes(private_path(work, implementation))
    instructions = read_bytes(private_path(work, protocol))
    require(sha256(source) == pins["implementation_sha256"], "baseline implementation differs from its preregistered pin")
    require(sha256(instructions) == pins["protocol_sha256"], "baseline protocol differs from its preregistered pin")
    return pins, source, instructions


def _local_timeout(instructions):
    settings = read_json(instructions)
    fields(settings, ("schema_version", "timeout_seconds"))
    require(type(settings["schema_version"]) is int and settings["schema_version"] == 1, "invalid baseline protocol version")
    timeout = settings["timeout_seconds"]
    require(type(timeout) is int and 1 <= timeout <= 300, "baseline timeout must be between 1 and 300 seconds")
    return timeout


def verify_method(packet, work, *, plan_sha, method, implementation, protocol, local_python=False):
    plan, cases = _checked_packet(packet, plan_sha)
    pins, source, instructions = _pinned_method(work, plan, method, implementation, protocol)
    report = {"method": method, "plan_sha256": plan_sha, "verified_cases": len(cases), **pins}
    if local_python:
        report["timeout_seconds"] = _local_timeout(instructions)
        try:
            compile(source, implementation, "exec")
        except SyntaxError as error:
            raise ValueError(f"baseline Python implementation has a syntax error on line {error.lineno}") from error
    return report


def _sealed(destination, plan_sha, method, pins, cases, rows):
    require(rows.keys() == cases.keys(), "baseline omits cases from the comparison plan")
    return write_document(destination, {
        "schema_version": 1, "plan_sha256": plan_sha, "method": method, **pins,
        "observations": [
            {"id": identifier, "input_sha256": case["input_sha256"], **rows[identifier]}
            for identifier, case in cases.items()
        ],
    })


def seal_report(packet, work, *, plan_sha, method, implementation, protocol, observations, output):
    destination = _report_destination(packet, work, output)
    raw = read_json(read_bytes(private_path(work, observations)))
    require(type(raw) is list, "baseline observations must be a list")
    rows = {}
    for row in raw:
        fields(row, ("id", "verdict", "elapsed_ns"), ("error_kind",))
        identifier = row["id"]
        require(type(identifier) is str and identifier not in rows,
                "unknown or repeated baseline case")
        rows[identifier] = _observation(row)
    plan, cases = _checked_packet(packet, plan_sha)
    pins, _, _ = _pinned_method(work, plan, method, implementation, protocol)
    require(rows.keys() <= cases.keys(), "unknown or repeated baseline case")
    return _sealed(destination, plan_sha, method, pins, cases, rows)


def _remaining(deadline):
    remaining = deadline - monotonic()
    if remaining <= 0:
        raise TimeoutError
    return remaining


def _read_verdict(process, deadline):
    output = bytearray()
    with DefaultSelector() as selector:
        selector.register(process.stdout, EVENT_READ)
        while len(output) <= MAX_VERDICT_BYTES:
            if not selector.select(_remaining(deadline)):
                raise TimeoutError
            chunk = os.read(process.stdout.fileno(), MAX_VERDICT_BYTES + 1 - len(output))
            if not chunk:
                return bytes(output)
            output.extend(chunk)
    raise ValueError("baseline output exceeded the verdict size limit")


def _execute_case(script, case, directory, timeout):
    arguments = (
        sys.executable, "-I", script, "--case-id", case.name,
        "--contract", case / "contract.json", "--before", case / "before", "--after", case / "after",
    )
    started = perf_counter_ns()
    try:
        with subprocess.Popen(
            arguments, cwd=directory, env={"PATH": os.defpath, "HOME": str(directory), "TMPDIR": str(directory)},
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, start_new_session=True,
        ) as process:
            deadline = monotonic() + timeout
            try:
                output = _read_verdict(process, deadline)
                code = process.wait(timeout=_remaining(deadline))
            except BaseException:
                # Stop the baseline process group if capture is interrupted.
                with suppress(ProcessLookupError):
                    os.killpg(process.pid, signal.SIGKILL)
                raise
        if code:
            result = {"verdict": "ERROR", "error_kind": "execution-failed"}
        else:
            result = read_json(output)
            fields(result, ("verdict",), ("error_kind",))
            require(result.get("error_kind") not in UNTIMED_ERRORS, "invalid error kind for an executed case")
            return _observation(result | {"elapsed_ns": perf_counter_ns() - started})
    except (TimeoutError, subprocess.TimeoutExpired):
        result = {"verdict": "ERROR", "error_kind": "timeout"}
    except OSError:
        result = {"verdict": "ERROR", "error_kind": "execution-failed"}
    except (TypeError, ValueError):
        result = {"verdict": "ERROR", "error_kind": "invalid-output"}
    return result | {"elapsed_ns": perf_counter_ns() - started}


def run_method(packet, work, *, plan_sha, method, implementation, protocol, output, checkpoint_dir=None):
    destination = _report_destination(packet, work, output)
    plan, cases = _checked_packet(packet, plan_sha)
    pins, source, instructions = _pinned_method(work, plan, method, implementation, protocol)
    timeout = _local_timeout(instructions)
    progress = nullcontext()
    if checkpoint_dir is not None:
        directory = private_path(work, checkpoint_dir)
        require(not (directory.is_relative_to(packet) or destination.is_relative_to(directory)),
                "checkpoint must be separate from the input packet and report")
        identity = {
            "schema_version": 1, "method": method, "plan_sha256": plan_sha, **pins,
            "harness_sha256": {
                name: sha256(Path(__file__).with_name(name).read_bytes())
                for name in ("operator_packet.py", "operator_checkpoint.py", "protected_comparison.py")
            },
            "python": sys.version, "interpreter": sys.executable,
            "host": list(os.uname()),
        }
        progress = checkpoint(directory, identity)
    with progress as journal, TemporaryDirectory(prefix=".baseline-run-", dir=work) as temporary:
        scratch = Path(temporary).resolve()
        script = scratch / "method.py"
        script.write_bytes(source)
        rows = {}
        for identifier, row in cases.items():
            case = private_path(packet, f"cases/{identifier}")

            def execute(case=case):
                with TemporaryDirectory(prefix="case-", dir=scratch) as directory:
                    return _execute_case(script, case, Path(directory), timeout)

            rows[identifier] = journal.record(identifier, row["input_sha256"], execute) if journal else execute()
        _checked_packet(packet, plan_sha)
        return _sealed(destination, plan_sha, method, pins, cases, rows)


def stage_packet(root, manifest, manifest_sha, plan_path, plan_sha, output):
    payload, plan = _read_plan(private_path(root, plan_path), plan_sha)
    cases = _plan_cases(plan, manifest, manifest_sha)
    destination = private_path(root, output)
    require(not destination.exists(), "operator packet must use a new directory")
    with TemporaryDirectory(prefix=".operator-packet-", dir=destination.parent) as temporary:
        staged = Path(temporary) / "packet"
        staged.mkdir(mode=0o700)
        (staged / PLAN).write_bytes(payload)
        (staged / "cases").mkdir(mode=0o700)
        for identifier, (case, _) in cases.items():
            case_dir = staged / "cases" / identifier
            case_dir.mkdir(mode=0o700)
            raw = read_bytes(private_path(root, case["contract"]["path"], input_path=True), MAX_CONTRACT_BYTES)
            require(sha256(raw) == case["contract"]["raw_sha256"], "reviewer contract changed after freeze")
            (case_dir / "contract.json").write_bytes(raw)
            limits = snapshot_limits(read_json(raw))
            for phase in ("before", "after"):
                observed = capture(private_path(root, case[phase]["path"], input_path=True), limits)
                require(observed.sha256 == case[phase]["sha256"], f"reviewer {phase} snapshot changed after freeze")
                _write_snapshot(case_dir / phase, observed)
        verified = verify_packet(staged, plan_sha)
        destination.mkdir(mode=0o700)
        try:
            staged.rename(destination)
        except OSError:
            destination.rmdir()
            raise
    return verified


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    stage = commands.add_parser("stage")
    stage.add_argument("--root", required=True, type=Path)
    for name in ("manifest", "manifest-sha256", "plan", "plan-sha256", "out"):
        stage.add_argument(f"--{name}", required=True)
    verify = commands.add_parser("verify")
    verify.add_argument("--packet", required=True, type=Path)
    verify.add_argument("--plan-sha256", required=True)
    for action in ("verify-method", "seal", "run"):
        command = commands.add_parser(action)
        command.add_argument("--packet", required=True, type=Path)
        command.add_argument("--work-root", required=True, type=Path)
        command.add_argument("--method", required=True, choices=BASELINES)
        for name in ("plan-sha256", "implementation", "protocol"):
            command.add_argument(f"--{name}", required=True)
        if action == "verify-method":
            command.add_argument("--local-python", action="store_true", help="also check the Python syntax and local runner protocol")
            continue
        command.add_argument("--out", required=True)
        if action == "seal":
            command.add_argument("--observations", required=True)
        else:
            command.add_argument("--checkpoint-dir", help="private directory for starting or resuming a baseline run")
    args = parser.parse_args()
    try:
        if args.command == "stage":
            root = private_root(args.root)
            manifest = load_frozen(root, args.manifest, args.manifest_sha256)
            count = stage_packet(root, manifest, args.manifest_sha256, args.plan, args.plan_sha256, args.out)
        elif args.command == "verify":
            count = verify_packet(private_root(args.packet), args.plan_sha256)
        else:
            options = dict(plan_sha=args.plan_sha256, method=args.method, implementation=args.implementation,
                           protocol=args.protocol)
            packet, work = private_root(args.packet), private_root(args.work_root)
            if args.command == "verify-method":
                report = verify_method(packet, work, local_python=args.local_python, **options)
                sys.stdout.buffer.write(canonical_json(report) + b"\n")
                return 0
            options["output"] = args.out
            if args.command == "run":
                address = run_method(packet, work, checkpoint_dir=args.checkpoint_dir, **options)
            else:
                address = seal_report(packet, work, observations=args.observations, **options)
            print(address)
            return 0
        print(f"verified_cases={count}")
        return 0
    except KeyboardInterrupt:
        print("operator packet: baseline interrupted", file=sys.stderr)
        return 130
    except (KeyError, TypeError, ValueError, OSError) as error:
        print(f"operator packet: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
