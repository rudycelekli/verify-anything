"""Create or replay a synthetic demo handoff using the installed CLI."""

import argparse
import json
from pathlib import Path
import platform
import re
from shutil import copytree
import subprocess
import sys
from tempfile import TemporaryDirectory


VERDICTS = ("ACCEPTED", "REJECTED", "INCONCLUSIVE")
EVIDENCE = ("--evidence-dir", "evidence")
REVOCATION_REASON = "synthetic handoff revocation"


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
    demo = _cli(root, "demo", *EVIDENCE)
    revocation_demo = _cli(root, "demo", *EVIDENCE)
    revoked_id = next(case["run_id"] for case in revocation_demo["cases"] if case["verdict"] == "ACCEPTED")
    demo["revocation"] = _cli(root, "revoke", revoked_id, "--reason", REVOCATION_REASON, *EVIDENCE)
    (root / "demo.json").write_text(json.dumps(demo) + "\n", encoding="utf-8")


def _check_revocation(root, event, expected_source):
    run_id = event["run_id"]
    inspection = _cli(root, "inspect", run_id, *EVIDENCE)
    original = inspection["manifest"]["result"]
    if (inspection["run_id"] != run_id or inspection["revocation"] != event
            or original["verdict"] != "ACCEPTED" or original["environment"]["system"] != expected_source
            or event["reason"] != REVOCATION_REASON):
        raise ValueError("transferred store lacks the expected revocation of accepted evidence")
    denied = _cli(root, "replay", run_id, *EVIDENCE, expected_exit=2)
    if (denied.get("verdict") != "INCONCLUSIVE" or denied["error"]["code"] != "EVIDENCE_UNAVAILABLE"
            or "revoked" not in denied["error"]["message"]):
        raise ValueError("transferred revocation did not block replay")
    return {"run_id": run_id, "policy": "revoked", "verdict": denied["verdict"], "exit_code": 2}


def _check_corruption(root, accepted_id):
    original = root / "evidence" / accepted_id
    blob = next(path for path in sorted((original / "blobs").iterdir()) if path.stat().st_size)
    results = {}
    for name, relative, diagnostic in (
        ("blob", blob.relative_to(original), "evidence blob digest mismatch"),
        ("manifest", Path("manifest.json"), "evidence manifest digest mismatch"),
    ):
        with TemporaryDirectory(prefix="verify-demo-corruption-") as directory:
            scratch = Path(directory)
            copy = scratch / "evidence" / accepted_id
            copytree(original, copy)
            changed = copy / relative
            payload = changed.read_bytes()
            changed.write_bytes(bytes([payload[0] ^ 1]) + payload[1:])
            denied = _cli(scratch, "replay", accepted_id, *EVIDENCE, expected_exit=2)
            if (denied.get("verdict") != "INCONCLUSIVE" or denied["error"]["code"] != "EVIDENCE_UNAVAILABLE"
                    or diagnostic not in denied["error"]["message"]):
                raise ValueError(f"corrupted {name} did not fail with its digest diagnostic")
            results[name] = {"verdict": denied["verdict"], "exit_code": 2, "diagnostic": diagnostic}
    return results


def replay(root, expected_source, *, require_revocation=False):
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
        original = _cli(root, "inspect", run_id, *EVIDENCE)["manifest"]["result"]
        observed = _cli(root, "replay", run_id, *EVIDENCE, expected_exit=code)
        if (original["environment"]["system"] != expected_source or observed["environment"]["system"] != receiver
                or observed["provenance"]["observer"] != "evidence-replay/v1"
                or observed["provenance"]["source_run_id"] != run_id
                or observed["verdict"] != case["verdict"]
                or [check for check in observed["checks"] if check["mandatory"]] != case["mandatory_checks"]
                or observed["snapshots"] != original["snapshots"]):
            raise ValueError(f"handoff replay changed {case['verdict']} evidence or provenance")
        results.append({"run_id": run_id, "verdict": case["verdict"], "exit_code": code})
    report = {"source_system": expected_source, "receiver_system": receiver, "cases": results,
              "corruption_controls": _check_corruption(root, run_ids[0])}
    if "revocation" in demo:
        revocation = _check_revocation(root, demo["revocation"], expected_source)
        if revocation["run_id"] in run_ids:
            raise ValueError("the revocation must refer to a separate evidence run")
        report["revoked_case"] = revocation
    elif require_revocation:
        raise ValueError("handoff is missing its revocation test")
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    producer = commands.add_parser("produce")
    producer.add_argument("handoff", type=Path)
    receiver = commands.add_parser("replay")
    receiver.add_argument("handoff", type=Path)
    receiver.add_argument("--source-system", required=True, choices=("Linux", "Darwin"))
    receiver.add_argument("--require-revocation", action="store_true")
    args = parser.parse_args()
    try:
        if args.command == "produce":
            produce(args.handoff)
        else:
            report = replay(args.handoff, args.source_system, require_revocation=args.require_revocation)
            print(json.dumps(report, indent=2))
        return 0
    except (KeyError, StopIteration, TypeError, ValueError, OSError, subprocess.SubprocessError) as exc:
        print(f"demo handoff: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
