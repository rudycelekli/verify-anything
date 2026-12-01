"""Repeat a preregistered reviewer panel with fresh observations and replayed receipts."""

import argparse
from pathlib import Path
import sys

from verify_anything import EvidenceStore, VerifyAnythingError
from verify_anything.common import canonical_json, digest, fields, read_json, sha256, token

from .reviewer import METHOD, _prepare_cases, _record_case, _replay_rows, _require_unrevoked_receipts
from .reviewer_manifest import LABELS, load_frozen, private_path, private_root, read_bytes, require, write_document


PANEL_SIZE = 30
REPETITIONS = 10
CASE_FIELDS = ("family", "group", "risk", "expected")


def repeatability_statistics(cases, execution_count):
    stable = sum(case["stable"] for case in cases)
    return {
        "case_count": len(cases), "repetitions_per_case": REPETITIONS, "verified_executions": execution_count,
        "stable_cases": stable,
        "cases_matching_label_on_every_repetition": sum(case["matched_label"] for case in cases),
        "repeatability_target_met": len(cases) == PANEL_SIZE and stable == len(cases),
    }


def assess_repeatability_report(report, manifest):
    require(type(report.get("repeatability_target_met")) is bool, "repeatability report lacks its assessment result")
    if "cases" not in report:
        return "NOT_EVALUABLE"
    cases = report["cases"]
    require(type(cases) is list and 0 < len(cases) <= PANEL_SIZE and digest(report.get("panel_sha256")),
            "invalid repeatability panel")
    environments = report.get("evidence_environments")
    require(type(environments) is dict and environments and all(
        type(environment) is dict and pin == sha256(canonical_json(environment))
        for pin, environment in environments.items()
    ), "repeatability environment hashes do not match their reports")
    frozen = {case["id"]: case for case in manifest["cases"]}
    executions, receipts = set(), set()
    for case in cases:
        fields(case, ("id", *CASE_FIELDS, "stable", "matched_label", "observations"))
        name = case["id"]
        require(type(name) is str and name in frozen, "unknown or repeated repeatability case")
        original = frozen.pop(name)
        require(all(case[key] == original[key] for key in CASE_FIELDS), "repeatability case differs from frozen inputs")
        observations = case["observations"]
        require(type(observations) is list and len(observations) == REPETITIONS,
                "repeatability case lacks ten observations")
        verdicts = set()
        for row in observations:
            fields(row, ("evidence_sha256", "execution_id", "environment_sha256", "verdict", "elapsed_ns"))
            execution, receipt, environment = (row[key] for key in ("execution_id", "evidence_sha256", "environment_sha256"))
            require(token(execution) and execution not in executions and digest(receipt) and receipt not in receipts
                    and digest(environment) and environment in environments
                    and type(row["elapsed_ns"]) is int and row["elapsed_ns"] >= 0
                    and row["verdict"] in LABELS,
                    "invalid or repeated repeatability observation identity")
            executions.add(execution)
            receipts.add(receipt)
            verdicts.add(row["verdict"])
        require(case["stable"] is (len(verdicts) == 1) and case["matched_label"] is (verdicts == {case["expected"]}),
                "repeatability case summary disagrees with its observations")
    statistics = repeatability_statistics(cases, len(executions))
    require(all(type(report.get(key)) is type(value) and report[key] == value for key, value in statistics.items()),
            "repeatability report summary disagrees with its observations")
    return "PASS" if statistics["repeatability_target_met"] else "FAIL"


def _load_panel(root, path, pin, manifest, manifest_sha):
    payload = read_bytes(private_path(root, path))
    require(digest(pin) and sha256(payload) == pin, "repeatability panel SHA-256 differs from its pin")
    panel = read_json(payload)
    fields(panel, ("schema_version", "manifest_sha256", "case_ids"))
    require(type(panel["schema_version"]) is int and panel["schema_version"] == 1
            and panel["manifest_sha256"] == manifest_sha, "panel refers to a different manifest")
    identifiers = panel["case_ids"]
    require(type(identifiers) is list and 0 < len(identifiers) <= PANEL_SIZE, "invalid repeatability panel size")
    require(manifest["classification"] != "reviewer-held" or len(identifiers) == PANEL_SIZE,
            "reviewer-held repeatability requires 30 cases")
    cases = {case["id"]: case for case in manifest["cases"]}
    selected = []
    for identifier in identifiers:
        require(type(identifier) is str and identifier in cases, "unknown or repeated repeatability case")
        selected.append(cases.pop(identifier))
    return manifest | {"cases": selected}


def bind_repeatability_panel(root, report, manifest, manifest_sha, path, pin):
    require(report.get("panel_sha256") == pin, "repeatability report used a different study panel")
    panel = _load_panel(root, path, pin, manifest, manifest_sha)
    if "cases" in report:
        require({case["id"] for case in report["cases"]} == {case["id"] for case in panel["cases"]},
                "repeatability observations differ from the planned cases")


def _report_from_receipts(panel, manifest_sha, panel_sha, store, indexes):
    attempts = {case["id"]: [] for case in panel["cases"]}
    identities, environments = set(), {}
    for index in indexes:
        rows, observed_environments = _replay_rows(panel, index, store)
        environments.update(observed_environments)
        for row in rows:
            identity = row["execution_id"]
            require(identity not in identities, "repeatability requires distinct executions")
            identities.add(identity)
            attempts[row["id"]].append({
                "evidence_sha256": row["evidence_sha256"], "execution_id": identity,
                "environment_sha256": row["environment_sha256"], **row["methods"][METHOD],
            })

    cases = []
    for case in panel["cases"]:
        observations = attempts[case["id"]]
        verdicts = {row["verdict"] for row in observations}
        cases.append({
            "id": case["id"], "family": case["family"], "group": case["group"], "risk": case["risk"],
            "expected": case["expected"], "stable": len(verdicts) == 1,
            "matched_label": verdicts == {case["expected"]}, "observations": observations,
        })
    _require_unrevoked_receipts(store, (row["evidence_sha256"] for case in cases for row in case["observations"]))
    return {
        "schema_version": 1, "classification": panel["classification"], "manifest_sha256": manifest_sha,
        "wheel_sha256": panel.get("wheel", {}).get("sha256"), "panel_sha256": panel_sha,
        **repeatability_statistics(cases, len(identities)),
        "release_qualified": False, "evidence_environments": environments, "cases": cases,
    }


def verify_repeatability_evidence(root, report, manifest, manifest_sha, plan, evidence_path):
    require("cases" in report, "repeatability evidence requires the report's receipt observations")
    panel = _load_panel(root, plan["path"], plan["sha256"], manifest, manifest_sha)
    indexes = ({case["id"]: case["observations"][attempt]["evidence_sha256"] for case in report["cases"]}
               for attempt in range(REPETITIONS))
    store = EvidenceStore(private_path(root, evidence_path))
    rebuilt = _report_from_receipts(panel, manifest_sha, plan["sha256"], store, indexes)
    require(canonical_json(rebuilt) == canonical_json(report),
            "repeatability report differs from the original replayed receipts")


def repeat(root, *, manifest_path, manifest_sha, panel_path, panel_sha, evidence_path, output):
    manifest = load_frozen(root, manifest_path, manifest_sha)
    panel = _load_panel(root, panel_path, panel_sha, manifest, manifest_sha)
    destination = private_path(root, output)
    store_path = private_path(root, evidence_path)
    require(not destination.exists() and not destination.is_relative_to(store_path),
            "repeatability report requires a new file outside its evidence store")
    prepared = _prepare_cases(root, panel)
    store_path.mkdir(mode=0o700)
    store = EvidenceStore(store_path)
    indexes = ({case["id"]: _record_case(store, case, contract, paths) for case, contract, paths in prepared}
               for _ in range(REPETITIONS))
    report = _report_from_receipts(panel, manifest_sha, panel_sha, store, indexes)
    pin = write_document(destination, report)
    return {"report_sha256": pin, "repeatability_target_met": report["repeatability_target_met"]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", required=True, type=Path)
    for name in ("manifest", "manifest-sha256", "panel", "panel-sha256", "evidence", "out"):
        parser.add_argument(f"--{name}", required=True)
    args = parser.parse_args()
    try:
        result = repeat(private_root(args.root), manifest_path=args.manifest, manifest_sha=args.manifest_sha256,
                        panel_path=args.panel, panel_sha=args.panel_sha256, evidence_path=args.evidence, output=args.out)
        print(result["report_sha256"])
        return 0 if result["repeatability_target_met"] else 1
    except (VerifyAnythingError, OSError) as error:
        print(f"reviewer repeatability: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
