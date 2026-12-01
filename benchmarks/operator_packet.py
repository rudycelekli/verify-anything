"""Stage or verify a private baseline packet without a reviewer answer key."""

import argparse
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

from verify_anything import Contract
from verify_anything.common import digest, read_json, sha256
from verify_anything.contract import MAX_CONTRACT_BYTES, snapshot_limits
from verify_anything.snapshot import capture

from .protected_comparison import _packet_cases, _plan_cases
from .reviewer_manifest import load_frozen, private_path, private_root, read_bytes, require


PLAN = "comparison-plan.json"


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


def verify_packet(root, plan_sha):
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
    return len(cases)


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
    args = parser.parse_args()
    try:
        if args.command == "stage":
            root = private_root(args.root)
            manifest = load_frozen(root, args.manifest, args.manifest_sha256)
            count = stage_packet(root, manifest, args.manifest_sha256, args.plan, args.plan_sha256, args.out)
        else:
            count = verify_packet(private_root(args.packet), args.plan_sha256)
        print(f"verified_cases={count}")
        return 0
    except (KeyError, TypeError, ValueError, OSError) as error:
        print(f"operator packet: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
