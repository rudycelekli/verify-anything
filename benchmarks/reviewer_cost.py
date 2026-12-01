"""Compare metered verifier and task costs on a pinned routine-case panel."""

import argparse
from math import ceil
from pathlib import Path
import re
import sys

from verify_anything import EvidenceStore, VerifyAnythingError
from verify_anything.common import digest, fields, read_json, sha256

from .reviewer import METHOD, _load_index, _replay_rows
from .reviewer_manifest import load_frozen, private_path, private_root, read_bytes, require, write_document


def _pinned(root, path, pin):
    payload = read_bytes(private_path(root, path))
    require(digest(pin) and sha256(payload) == pin, "cost study input SHA-256 differs from its pin")
    return read_json(payload)


def _panel(plan, manifest, manifest_sha):
    fields(plan, ("schema_version", "manifest_sha256", "currency", "accounting_basis_sha256", "case_ids"))
    require(type(plan["schema_version"]) is int and plan["schema_version"] == 1
            and plan["manifest_sha256"] == manifest_sha, "cost plan refers to a different manifest")
    currency = plan["currency"]
    require(type(currency) is str and re.fullmatch(r"[A-Z]{3}", currency)
            and digest(plan["accounting_basis_sha256"]), "invalid currency or accounting basis")
    require(type(plan["case_ids"]) is list and plan["case_ids"], "cost panel must name at least one routine case")
    cases = {case["id"]: case for case in manifest["cases"]}
    selected = []
    for name in plan["case_ids"]:
        require(type(name) is str and name in cases, "unknown or repeated routine case")
        selected.append(cases.pop(name))
    return manifest | {"cases": selected}


def _measurements(ledger, plan_sha, index, case_ids):
    fields(ledger, ("schema_version", "plan_sha256", "observations"))
    require(type(ledger["schema_version"]) is int and ledger["schema_version"] == 1
            and ledger["plan_sha256"] == plan_sha, "cost ledger refers to a different plan")
    require(type(ledger["observations"]) is list, "cost observations must be an array")
    measurements = {}
    amounts = ("task_cost_micros", "verification_cost_micros", "verification_elapsed_ns")
    for row in ledger["observations"]:
        fields(row, ("id", "evidence_sha256", *amounts))
        name = row["id"]
        require(type(name) is str and name in case_ids and name not in measurements, "unknown or repeated cost case")
        require(row["evidence_sha256"] == index[name], "cost observation refers to different verifier evidence")
        require(all(type(row[key]) is int and 0 <= row[key] < 2**63 for key in amounts),
                "cost amounts and latency must be nonnegative bounded integers")
        measurements[name] = row
    return measurements


def score_cost(root, *, manifest_path, manifest_sha, index_path, index_sha, evidence_path,
               plan_path, plan_sha, basis_path, ledger_path, ledger_sha, output):
    manifest = load_frozen(root, manifest_path, manifest_sha)
    plan = _pinned(root, plan_path, plan_sha)
    panel = _panel(plan, manifest, manifest_sha)
    basis = read_bytes(private_path(root, basis_path))
    require(basis.strip() and sha256(basis) == plan["accounting_basis_sha256"],
            "cost accounting basis differs from the frozen plan")
    index, _ = _load_index(root, index_path, index_sha, manifest_sha, manifest)
    ledger = _pinned(root, ledger_path, ledger_sha)
    measurements = _measurements(ledger, plan_sha, index, set(plan["case_ids"]))
    store_path = private_path(root, evidence_path)
    destination = private_path(root, output)
    require(not destination.exists() and not destination.is_relative_to(store_path),
            "cost report requires a new file outside its evidence store")
    store = EvidenceStore(store_path)
    replayed, _ = _replay_rows(panel, index, store)
    observations = []
    ratios = []
    for row in replayed:
        name = row["id"]
        measured = measurements.get(name)
        observation = {"id": name, "verdict": row["methods"][METHOD]["verdict"],
                       "evidence_sha256": row["evidence_sha256"]}
        if measured is not None:
            require(measured["verification_elapsed_ns"] >= row["methods"][METHOD]["elapsed_ns"],
                    "total verifier latency is shorter than the recorded core execution")
            producer, verifier = measured["task_cost_micros"], measured["verification_cost_micros"]
            observation.update(measured, cost_ratio=verifier / producer if producer else None)
            if producer:
                ratios.append((producer, verifier))
        observations.append(observation)

    producer_total = sum(producer for producer, _ in ratios)
    verifier_total = sum(verifier for _, verifier in ratios)
    complete = len(ratios) == len(observations)
    target = "NOT_EVALUABLE" if not complete else "PASS" if 5 * verifier_total <= producer_total else "FAIL"
    timings = sorted(row["verification_elapsed_ns"] for row in measurements.values())
    report = {
        "schema_version": 1, "classification": manifest["classification"], "manifest_sha256": manifest_sha,
        "wheel_sha256": manifest.get("wheel", {}).get("sha256"), "receipt_index_sha256": index_sha,
        "plan_sha256": plan_sha, "ledger_sha256": ledger_sha, "currency": plan["currency"],
        "accounting_basis_sha256": plan["accounting_basis_sha256"],
        "routine_cases": len(observations), "metered_cases": len(measurements), "cases_with_nonzero_task_cost": len(ratios),
        "paired_task_cost_micros": producer_total, "paired_verification_cost_micros": verifier_total,
        "paired_cost_ratio": verifier_total / producer_total if producer_total else None,
        "cases_over_20_percent": sum(5 * verifier > producer for producer, verifier in ratios),
        "verification_latency_samples": len(timings),
        "verification_latency_p95_ns": timings[ceil(0.95 * len(timings)) - 1] if timings else None,
        "routine_cost_target": target, "observations": observations, "release_qualified": False,
    }
    address = write_document(destination, report)
    return address, target


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", required=True, type=Path)
    paths = ("manifest", "manifest-sha256", "index", "index-sha256", "evidence", "plan", "plan-sha256",
             "basis", "ledger", "ledger-sha256", "out")
    for name in paths:
        parser.add_argument(f"--{name}", required=True)
    args = parser.parse_args()
    try:
        address, target = score_cost(
            private_root(args.root), manifest_path=args.manifest, manifest_sha=args.manifest_sha256,
            index_path=args.index, index_sha=args.index_sha256, evidence_path=args.evidence,
            plan_path=args.plan, plan_sha=args.plan_sha256, basis_path=args.basis,
            ledger_path=args.ledger, ledger_sha=args.ledger_sha256, output=args.out,
        )
        print(address)
        return 0 if target == "PASS" else 1
    except (VerifyAnythingError, OSError) as error:
        print(f"reviewer cost: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
