"""Create or replay a synthetic demo handoff using the installed CLI."""

import argparse
import json
from pathlib import Path
import platform
import re
import subprocess
import sys


VERDICTS = ("ACCEPTED", "REJECTED", "INCONCLUSIVE")


def _cli(root, *arguments, expected_exit=0):
    result = subprocess.run(
        [sys.executable, "-I", "-m", "verify_anything", *arguments],
        cwd=root, capture_output=True, text=True, timeout=30,
    )
    if result.returncode != expected_exit:
        raise ValueError(f"{arguments[0]} returned {result.returncode}, expected {expected_exit}: {result.stderr}")
    return json.loads(result.stdout)


def produce(root):
    root.mkdir()
    demo = _cli(root, "demo", "--evidence-dir", "evidence")
    (root / "demo.json").write_text(json.dumps(demo) + "\n", encoding="utf-8")


def replay(root, expected_source):
    demo = json.loads((root / "demo.json").read_bytes())
    cases = demo["cases"]
    if (demo.get("synthetic") is not True or demo.get("passed") is not True
            or tuple(case["expected"] for case in cases) != VERDICTS
            or tuple(case["verdict"] for case in cases) != VERDICTS):
        raise ValueError("handoff does not contain the three expected demo verdicts")
    run_ids = [case["run_id"] for case in cases]
    if (any(not isinstance(run_id, str) or re.fullmatch(r"[0-9a-f]{64}", run_id) is None for run_id in run_ids)
            or len(set(run_ids)) != len(VERDICTS)):
        raise ValueError("handoff requires three distinct evidence IDs")
    receiver = platform.system()
    if receiver == expected_source:
        raise ValueError("the handoff receiver must use the other operating system")
    results = []
    for code, case in enumerate(cases):
        run_id = case["run_id"]
        original = _cli(root, "inspect", run_id, "--evidence-dir", "evidence")["manifest"]["result"]
        observed = _cli(root, "replay", run_id, "--evidence-dir", "evidence", expected_exit=code)
        if (original["environment"]["system"] != expected_source or observed["environment"]["system"] != receiver
                or observed["provenance"]["observer"] != "evidence-replay/v1"
                or observed["provenance"]["source_run_id"] != run_id
                or observed["verdict"] != case["verdict"]
                or [check for check in observed["checks"] if check["mandatory"]] != case["mandatory_checks"]
                or observed["snapshots"] != original["snapshots"]):
            raise ValueError(f"handoff replay changed {case['verdict']} evidence or provenance")
        results.append({"run_id": run_id, "verdict": case["verdict"], "exit_code": code})
    return {"source_system": expected_source, "receiver_system": receiver, "cases": results}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    producer = commands.add_parser("produce")
    producer.add_argument("handoff", type=Path)
    receiver = commands.add_parser("replay")
    receiver.add_argument("handoff", type=Path)
    receiver.add_argument("--source-system", required=True, choices=("Linux", "Darwin"))
    args = parser.parse_args()
    try:
        if args.command == "produce":
            produce(args.handoff)
        else:
            print(json.dumps(replay(args.handoff, args.source_system), indent=2))
        return 0
    except (KeyError, TypeError, ValueError, OSError, subprocess.SubprocessError) as exc:
        print(f"demo handoff: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
