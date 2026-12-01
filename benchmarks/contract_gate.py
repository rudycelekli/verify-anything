"""Reproduce the 30-receipt contract gate benchmark with two pinned wheels."""

import argparse
from collections import Counter
from errno import E2BIG
import hashlib
import json
import os
from pathlib import Path
import platform
from shutil import copyfile
from statistics import median
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import perf_counter


VERDICTS = ("ACCEPTED", "REJECTED", "INCONCLUSIVE")
MISSING_ID = "f" * 64
REPEATS = 5

# Run this program inside the isolated environment installed from the baseline wheel.
_COLLECT_COMPLETE = """
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

from verify_anything import Contract, EvidenceStore, verify

root, evidence, original, fixture = map(Path, sys.argv[1:5])
count = int(sys.argv[5])
contract = Contract.load(original)
store = EvidenceStore(evidence)
export = (fixture / "after" / "export.csv").read_bytes()
collected = []
with TemporaryDirectory(dir=root) as inputs:
    before, after = Path(inputs) / "before", Path(inputs) / "after"
    before.mkdir()
    after.mkdir()
    for index in range(count):
        amount = ("20.00", "25.00", "30.00")[index % 3]
        (before / "export.csv").write_text(f"account_id,amount\\na-10,12.5\\na-20,{index}\\n", encoding="utf-8")
        (after / "export.csv").write_bytes(export.replace(b"20.00", amount.encode("ascii")))
        result = verify(contract, before=before, after=after)
        collected.append((store.write(result), result.verdict.value))
print(json.dumps(collected))
"""


def encode(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":")).encode("utf-8")


def digest(data):
    return hashlib.sha256(data).hexdigest()


def run(command, expected=0):
    process = subprocess.run(command, capture_output=True, timeout=120, check=False)
    if process.returncode != expected:
        raise ValueError(f"{command[1:5]} returned {process.returncode}, expected {expected}: "
                         f"{(process.stderr or process.stdout).decode(errors='replace')[:1000]}")
    return process.stdout


def install(work, wheel, pin):
    work.mkdir()
    local_wheel = work / wheel.name
    copyfile(wheel, local_wheel)
    if digest(local_wheel.read_bytes()) != pin:
        raise ValueError(f"{wheel.name} SHA-256 differs from its pin")
    env = work / "venv"
    run([sys.executable, "-I", "-m", "venv", env])
    python = env / "bin" / "python"
    run([python, "-I", "-m", "pip", "--isolated", "--disable-pip-version-check", "install",
         "--no-index", "--no-deps", "--no-cache-dir", local_wheel])
    return [python, "-I", "-m", "verify_anything"]


def collect(baseline, root, evidence, original, fixture):
    receipts = []
    with TemporaryDirectory(dir=root) as inputs:
        work = Path(inputs)
        before, after = work / "before", work / "after"
        before.mkdir()
        after.mkdir()
        expected = [(a, "ACCEPTED" if a == "20.00" else "REJECTED",
                     "ACCEPTED" if a == "25.00" else "REJECTED")
                    for a in ("20.00", "25.00", "30.00") * 10]
        export = (fixture / "after" / "export.csv").read_bytes()
        for index, (amount, prior, proposed) in enumerate([*expected, expected[0]]):
            (before / "export.csv").write_text(f"account_id,amount\na-10,12.5\na-20,{index}\n", encoding="utf-8")
            (after / "export.csv").write_bytes(export.replace(b"20.00", amount.encode("ascii")))
            raw = run([*baseline, "verify", original, "--before", before, "--after", after,
                       "--evidence-dir", evidence], expected=int(prior == "REJECTED"))
            result = json.loads(raw)
            if result["verdict"] != prior:
                raise ValueError(f"baseline verdict differs for synthetic receipt {index + 1}")
            receipts.append((result["run_id"], prior, proposed))
    revoked, _, _ = receipts.pop()
    run([*baseline, "revoke", revoked, "--evidence-dir", evidence, "--reason", "Synthetic benchmark withdrawal"])
    if len({item[0] for item in receipts} | {revoked, MISSING_ID}) != 32:
        raise ValueError("benchmark requires distinct receipt IDs")
    return receipts, [revoked, MISSING_ID]


def collect_complete(baseline, root, evidence, original, fixture, count):
    raw = run([*baseline[:2], "-c", _COLLECT_COMPLETE, root, evidence, original, fixture, str(count)])
    records = json.loads(raw)
    if len(records) != count or len({run_id for run_id, _ in records}) != count:
        raise ValueError("complete-cohort benchmark requires distinct saved receipts")
    # The fixture labels depend on the CSV amount, rather than either wheel's output.
    patterns = (("ACCEPTED", "REJECTED"), ("REJECTED", "ACCEPTED"), ("REJECTED", "REJECTED"))
    receipts = []
    for index, (run_id, verdict) in enumerate(records):
        old, new = patterns[index % len(patterns)]
        if verdict != old:
            raise ValueError(f"baseline verdict differs for complete receipt {index + 1}")
        receipts.append((run_id, old, new))
    return receipts


def snapshot(evidence):
    return {path.relative_to(evidence): digest(path.read_bytes()) for path in evidence.rglob("*") if path.is_file()}


def repeat(command, exit_code):
    samples, output = [], None
    for _ in range(REPEATS):
        start = perf_counter()
        raw = run(command, expected=exit_code)
        samples.append((perf_counter() - start) * 1000)
        if output is not None and raw != output:
            raise ValueError(f"exit {exit_code} produced different report bytes across repeats")
        output = raw
    return json.loads(output), {"repeats": len(samples), "median_cli_ms": round(median(samples), 3),
                                "report_sha256": digest(output), "same_json_bytes": True}


def measure(command, evidence, contract, expected, status, exit_code, *,
            policy_file=None, expected_gate=None, use_policy_cohort=False):
    ids = [row[0] for row in expected]
    flags = ["--preserve-verdicts"] if policy_file is None else ["--expect-transitions", policy_file]
    positional = [] if use_policy_cohort else ids
    report, metrics = repeat([*command, "compare-contract", *positional, "--contract", contract,
                              "--evidence-dir", evidence, *flags], exit_code)
    pairs = Counter((old, new) for _, old, new in expected if old is not None)
    matrix = {old: {new: pairs[old, new] for new in VERDICTS} for old in VERDICTS}
    compared = sum(pairs.values())
    changed = sum(count for (old, new), count in pairs.items() if old != new)
    unavailable = len(ids) - compared
    gate = expected_gate if expected_gate is not None else {
        "policy": "preserve-verdicts", "status": status, "verdicts_changed": changed,
    }
    rows = [(row["source_run_id"], row.get("original", {}).get("verdict"), row.get("proposed", {}).get("verdict"))
            for row in report["comparisons"]]
    error_codes = [row.get("error", {}).get("code") for row in report["comparisons"]]
    expected_errors = [None] * compared + ["CONTRACT_COMPARISON_UNAVAILABLE"] * unavailable
    if (rows != expected or error_codes != expected_errors or report["transitions"] != matrix or report["gate"] != gate
            or (report["runs_requested"], report["runs_compared"], report["runs_unavailable"])
            != (len(ids), compared, unavailable)):
        raise ValueError(f"{status} report differs from the synthetic oracle")
    return {"status": status, "exit": exit_code, "compared": compared, "changed": changed, "unavailable": unavailable,
            "transitions": matrix, **metrics}


def measure_declared(command, evidence, proposal, receipts, missing):
    policy_path = proposal.with_name("policy.json")
    contract_pin = digest(proposal.read_bytes())
    actual = {run_id: (old, new) for run_id, old, new in receipts}
    changed = {run_id: pair for run_id, pair in actual.items() if pair[0] != pair[1]}
    newly_accepted = {run_id: pair for run_id, pair in changed.items() if pair[1] == "ACCEPTED"}
    tightened = [run_id for run_id in changed if run_id not in newly_accepted]
    moved = next(iter(newly_accepted))
    wrong = next(run_id for run_id, pair in actual.items() if pair == ("REJECTED", "REJECTED"))
    swapped = dict(changed)
    swapped[wrong] = swapped.pop(moved)
    scenarios = {}
    for name, expected, declarations, status, exit_code, rejected_ids in (
        ("all_changes_declared", receipts, changed, "PASS", 0, []),
        ("only_new_acceptances_declared", receipts + missing, newly_accepted, "FAIL", 1, tightened),
        ("wrong_receipt_same_change_count", receipts, swapped, "FAIL", 1, [moved, wrong]),
        ("correct_policy_incomplete_evidence", receipts + missing, changed, "INCONCLUSIVE", 2, []),
    ):
        ids = [row[0] for row in expected]
        document = {"schema_version": 1, "proposed_contract_sha256": contract_pin, "run_ids": ids,
                    "transitions": {run_id: {"original": old, "proposed": new}
                                    for run_id, (old, new) in declarations.items()}}
        policy_path.write_bytes(encode(document))
        mismatches = []
        for run_id in sorted(rejected_ids, key=ids.index):
            original, candidate = actual[run_id]
            wanted_original, wanted_proposed = declarations.get(run_id, (original, original))
            mismatches.append({"source_run_id": run_id, "expected_original": wanted_original,
                               "expected_proposed": wanted_proposed, "actual_original": original,
                               "actual_proposed": candidate})
        gate = {"policy": "expect-transitions", "status": status, "transitions_declared": len(declarations),
                "policy_sha256": digest(encode(document)), "mismatches": mismatches}
        scenarios[name] = measure(command, evidence, proposal, expected, status, exit_code,
                                  policy_file=policy_path, expected_gate=gate) | {
                                      "mismatches": len(mismatches), "transitions_declared": len(declarations),
                                  }
    smaller_cohort = [run_id for run_id, _, _ in receipts + missing if run_id != wrong]
    report, metrics = repeat([*command, "compare-contract", *smaller_cohort, "--contract", proposal,
                              "--evidence-dir", evidence, "--expect-transitions", policy_path], 3)
    if report.get("error", {}).get("code") != "INVALID_TRANSITION_POLICY":
        raise ValueError("omitting a pinned receipt must invalidate the transition policy")
    return scenarios | {"omitted_receipt": {"exit": 3, **metrics}}


def measure_policy_cohort(command, evidence, proposal, receipt):
    policy_path = proposal.with_name("large-cohort-policy.json")
    known, original, candidate = receipt
    missing = [f"{index:064x}" for index in range(1, 20_000)]
    if any((evidence / run_id).exists() for run_id in missing):
        raise ValueError("large-cohort fixture IDs must be unavailable")
    ids = [known, *missing]
    document = {"schema_version": 1, "proposed_contract_sha256": digest(proposal.read_bytes()),
                "run_ids": ids, "transitions": {known: {"original": original, "proposed": candidate}}}
    raw = encode(document)
    policy_path.write_bytes(raw)
    expected = [receipt, *((run_id, None, None) for run_id in missing)]
    gate = {"policy": "expect-transitions", "status": "INCONCLUSIVE", "transitions_declared": 1,
            "policy_sha256": digest(raw), "mismatches": []}
    result = measure(command, evidence, proposal, expected, "INCONCLUSIVE", 2,
                     policy_file=policy_path, expected_gate=gate, use_policy_cohort=True)
    try:
        explicit = run([*command, "compare-contract", "--contract", proposal, "--evidence-dir", evidence,
                        "--expect-transitions", policy_path, *ids], expected=2)
    except OSError as error:
        if error.errno != E2BIG:
            raise
        explicit_result = "E2BIG"
    else:
        if digest(explicit) != result["report_sha256"]:
            raise ValueError("explicit and file-only large-cohort reports differ")
        explicit_result = "identical-report"
    return result | {"requested": len(ids), "policy_bytes": len(raw), "explicit_arguments": explicit_result,
                     "arg_max_bytes": os.sysconf("SC_ARG_MAX")}


def measure_complete_cohort(command, evidence, proposal, receipts):
    policy_path = proposal.with_name("complete-cohort-policy.json")
    contract_pin = digest(proposal.read_bytes())
    changes = {run_id: {"original": old, "proposed": new} for run_id, old, new in receipts if old != new}
    approvals = {run_id: transition for run_id, transition in changes.items()
                 if transition["proposed"] == "ACCEPTED"}
    rejections = [{"source_run_id": run_id, "expected_original": old, "expected_proposed": old,
                   "actual_original": old, "actual_proposed": new}
                  for run_id, old, new in receipts if old == "ACCEPTED" and new == "REJECTED"]
    scenarios = {}
    for name, declared, status, exit_code, mismatches in (
        ("approved_changes", changes, "PASS", 0, []),
        ("undeclared_rejections", approvals, "FAIL", 1, rejections),
    ):
        raw = encode({"schema_version": 1, "proposed_contract_sha256": contract_pin,
                      "run_ids": [row[0] for row in receipts], "transitions": declared})
        policy_path.write_bytes(raw)
        gate = {"policy": "expect-transitions", "status": status, "transitions_declared": len(declared),
                "policy_sha256": digest(raw), "mismatches": mismatches}
        scenarios[name] = measure(command, evidence, proposal, receipts, status, exit_code,
                                  policy_file=policy_path, expected_gate=gate, use_policy_cohort=True) | {
                                      "mismatches": len(mismatches), "transitions_declared": len(declared),
                                  }
    return scenarios


def evaluate(args, fixture):
    with TemporaryDirectory(prefix="verify-anything-gate-") as temp:
        root = Path(temp)
        evidence = root / "evidence"
        complete_evidence = root / "complete-evidence"
        original, proposal = root / "original.json", root / "proposal.json"
        copyfile(fixture / "contract.json", original)
        candidate_contract = json.loads(original.read_bytes())
        candidate_contract["version"] = "2.0.0"
        candidate_contract["checks"][0]["params"]["expected"][1]["amount"] = "25.00"
        proposal.write_bytes(encode(candidate_contract))
        with TemporaryDirectory(dir=root) as baseline_work:
            baseline = install(Path(baseline_work) / "baseline", args.baseline_wheel, args.baseline_sha256)
            receipts, missing = collect(baseline, root, evidence, original, fixture)
            complete = (collect_complete(baseline, root, complete_evidence, original, fixture, args.complete_cohort)
                        if args.complete_cohort else [])
        start = snapshot(evidence)
        complete_start = snapshot(complete_evidence) if complete else {}
        candidate = install(root / "candidate", args.candidate_wheel, args.candidate_sha256)
        unchanged = [(run_id, prior, prior) for run_id, prior, _ in receipts]
        missing = [(run_id, None, None) for run_id in missing]
        scenarios = {
            "unchanged": measure(candidate, evidence, original, unchanged, "PASS", 0),
            "missing_or_revoked": measure(candidate, evidence, original, unchanged + missing, "INCONCLUSIVE", 2),
            "changed_and_unavailable": measure(candidate, evidence, proposal, receipts + missing, "FAIL", 1),
        }
        declared = measure_declared(candidate, evidence, proposal, receipts, missing) if args.check_expected_transitions else None
        large_cohort = (measure_policy_cohort(candidate, evidence, proposal, receipts[0])
                        if args.check_policy_cohort else None)
        complete_cohort = measure_complete_cohort(candidate, complete_evidence, proposal, complete) if complete else None
        if snapshot(evidence) != start:
            raise ValueError("contract comparison modified the evidence store")
        report = {"schema_version": 1, "baseline_wheel_sha256": args.baseline_sha256,
                  "candidate_wheel_sha256": args.candidate_sha256,
                  "runtime": {"system": platform.system(), "architecture": platform.machine(),
                              "python": platform.python_version()},
                  "evidence_files_unchanged": len(start), "scenarios": scenarios}
        if declared is not None:
            report["expected_transition_scenarios"] = declared
        if large_cohort is not None:
            report["policy_cohort_scale"] = large_cohort
        if complete_cohort is not None:
            if snapshot(complete_evidence) != complete_start:
                raise ValueError("contract comparison modified the complete-cohort evidence store")
            report["complete_cohort"] = {"requested": len(complete), "evidence_files_unchanged": len(complete_start),
                                         "scenarios": complete_cohort}
        return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for role in ("baseline", "candidate"):
        parser.add_argument(f"--{role}-wheel", required=True, type=Path)
        parser.add_argument(f"--{role}-sha256", required=True)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--check-expected-transitions", action="store_true",
                        help="Also exercise the candidate's declared transition policy.")
    parser.add_argument("--check-policy-cohort", action="store_true",
                        help="Also exercise the candidate's file-only mode with 20,000 requested IDs.")
    parser.add_argument("--complete-cohort", type=int,
                        help="Also benchmark this many complete receipts. Choose a positive multiple of 3.")
    args = parser.parse_args()
    if args.complete_cohort is not None and (args.complete_cohort < 3 or args.complete_cohort % 3):
        parser.error("--complete-cohort must be a positive multiple of 3")
    fixture = Path(__file__).resolve().parents[1] / "examples" / "data"
    try:
        report = evaluate(args, fixture)
        with args.out.open("x", encoding="utf-8") as result:
            json.dump(report, result, indent=2, sort_keys=True)
            result.write("\n")
    except (OSError, ValueError, subprocess.TimeoutExpired) as error:
        parser.exit(1, f"contract gate benchmark: {error}\n")


if __name__ == "__main__":
    main()
