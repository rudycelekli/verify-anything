"""Compare two complete, separately executed runs of a frozen evaluation."""

import argparse
from datetime import datetime
from pathlib import Path
import sys

from verify_anything import EvidenceStore, VerifyAnythingError
from verify_anything.common import canonical_json, digest, fields, sha256, token

from .reviewer import PANEL_GATES, _check_receipt, _load_index, _require_unrevoked_receipts
from .reviewer_manifest import LABELS, load_frozen, private_path, private_root, require, write_document


RUN_FIELDS = ("primary", "reproduced")


def _observe_run(manifest, index, store):
    earliest = datetime.fromisoformat(manifest["frozen_at"])
    rows, environments, executions = [], {}, set()
    for case in manifest["cases"]:
        address = index[case["id"]]
        original = _check_receipt(store.read(address), case, manifest, earliest, executions)
        disagreement = None
        try:
            store.replay(address)
        except VerifyAnythingError as exc:
            # Retain a verified original observation when recomputation differs. Intake errors still abort.
            if not str(exc).startswith("evidence replay disagrees on "):
                raise
            disagreement = str(exc)
        environments[original["environment_sha256"]] = original["environment"]
        rows.append({"evidence_sha256": address, "verdict": original["verdict"], "replay_disagreement": disagreement})
    return rows, environments, executions


def technical_status(classification, panel_pins, distinct_environments, all_agree):
    if not distinct_environments or (classification == "reviewer-held" and panel_pins.keys() != PANEL_GATES.keys()):
        return "NOT_EVALUABLE"
    return "PASS" if all_agree else "FAIL"


def _agreement_summary(observations):
    disagreements = [row["id"] for row in observations if row["primary_verdict"] != row["reproduced_verdict"]]
    replay_disagreements = [row["id"] for row in observations
                            if row["primary_replay_disagreement"] or row["reproduced_replay_disagreement"]]
    return {
        "matching_verdicts": len(observations) - len(disagreements), "disagreement_case_ids": disagreements,
        "replay_disagreement_case_ids": replay_disagreements,
    }


def assess_reproduction_report(report, manifest):
    runs = [report.get("primary"), report.get("reproduction")]
    require(all(type(run) is dict and digest(run.get("receipt_index_sha256")) for run in runs)
            and runs[0]["receipt_index_sha256"] != runs[1]["receipt_index_sha256"],
            "reproduction report requires two distinct receipt indexes")
    operators = [run.get("operator") for run in runs]
    require(all(token(operator) for operator in operators) and operators[0].casefold() != operators[1].casefold(),
            "reproduction report requires two distinct declared operator IDs")
    panels = report.get("preregistered_panel_sha256", {})
    fields(panels, (), tuple(PANEL_GATES))
    require(all(digest(pin) for pin in panels.values()), "invalid reproduction panel pin")
    environments = [run.get("environments") for run in runs]
    require(all(type(found) is dict and found and all(
        type(environment) is dict and pin == sha256(canonical_json(environment))
        for pin, environment in found.items()
    ) for found in environments), "reproduction environment hashes do not match their reports")
    distinct = all(len(found) == 1 for found in environments) and environments[0].keys() != environments[1].keys()
    require(report.get("distinct_environments") is distinct,
            "reproduction environment summary disagrees with its evidence")
    if "observations" not in report:
        return "NOT_EVALUABLE"
    observations = report["observations"]
    require(type(observations) is list and len(observations) == len(manifest["cases"]),
            "reproduction observations do not cover the frozen suite")
    roster = {case["id"]: case["expected"] for case in manifest["cases"]}
    receipts = set()
    run_fields = tuple(f"{run}_{field}" for run in RUN_FIELDS
                       for field in ("verdict", "evidence_sha256", "replay_disagreement"))
    for row in observations:
        fields(row, ("id", "expected", *run_fields))
        name = row["id"]
        require(type(name) is str and name in roster and row["expected"] == roster[name],
                "reproduction case or label differs from the frozen suite")
        roster.pop(name)
        for run in RUN_FIELDS:
            receipt, disagreement = row[f"{run}_evidence_sha256"], row[f"{run}_replay_disagreement"]
            require(digest(receipt) and receipt not in receipts and row[f"{run}_verdict"] in LABELS,
                    "invalid or reused reproduction observation receipt")
            require(disagreement is None or (
                type(disagreement) is str and disagreement.startswith("evidence replay disagrees on ")
            ), "invalid reproduction replay disagreement")
            receipts.add(receipt)
    summary = _agreement_summary(observations)
    require(all(type(report.get(key)) is type(value) and report[key] == value for key, value in summary.items()),
            "reproduction agreement summary disagrees with its observations")
    all_agree = not (summary["disagreement_case_ids"] or summary["replay_disagreement_case_ids"])
    status = technical_status(manifest["classification"], panels, distinct, all_agree)
    if "preregistered_panel_sha256" not in report and manifest["classification"] == "reviewer-held":
        return "NOT_EVALUABLE"
    require(report.get("technical_reproduction") == status, "reproduction status disagrees with its results")
    return status


def build_reproduction(root, *, manifest, manifest_sha, primary, reproduction):
    require(all(token(run[0]) for run in (primary, reproduction))
            and primary[0].casefold() != reproduction[0].casefold(), "two distinct declared operator IDs are required")
    require(primary[2] != reproduction[2], "reproduction requires a different receipt index")
    stores = [private_path(root, run[3]) for run in (primary, reproduction)]
    require(stores[0] != stores[1], "reproduction requires a separate evidence store")

    plan_runs = primary, reproduction
    first_index, first_panels = _load_index(root, primary[1], primary[2], manifest_sha, manifest)
    second_index, second_panels = _load_index(root, reproduction[1], reproduction[2], manifest_sha, manifest)
    require(first_panels == second_panels, "reproduction used different preregistered panels")
    runs, references, executions = [], [], []
    for (operator, _, pin, _), store, index in zip(plan_runs, stores, (first_index, second_index), strict=True):
        rows, environments, execution_ids = _observe_run(manifest, index, EvidenceStore(store))
        runs.append(rows)
        executions.append(execution_ids)
        references.append({"operator": operator, "receipt_index_sha256": pin, "environments": environments})
    require(executions[0].isdisjoint(executions[1]), "reproduction reused execution identities")

    observations = []
    for case, first, second in zip(manifest["cases"], *runs, strict=True):
        observations.append({
            "id": case["id"], "expected": case["expected"], "primary_verdict": first["verdict"],
            "reproduced_verdict": second["verdict"], "primary_evidence_sha256": first["evidence_sha256"],
            "reproduced_evidence_sha256": second["evidence_sha256"],
            "primary_replay_disagreement": first["replay_disagreement"],
            "reproduced_replay_disagreement": second["replay_disagreement"],
        })
    summary = _agreement_summary(observations)
    environments = [set(run["environments"]) for run in references]
    distinct_environments = all(len(found) == 1 for found in environments) and environments[0] != environments[1]
    status = technical_status(manifest["classification"], first_panels, distinct_environments,
                              not (summary["disagreement_case_ids"] or summary["replay_disagreement_case_ids"]))
    for path, index in zip(stores, (first_index, second_index), strict=True):
        _require_unrevoked_receipts(EvidenceStore(path), index.values())
    return {
        "schema_version": 1, "classification": manifest["classification"], "manifest_sha256": manifest_sha,
        "wheel_sha256": manifest.get("wheel", {}).get("sha256"), "case_count": len(observations),
        "primary": references[0], "reproduction": references[1],
        "preregistered_panel_sha256": first_panels,
        **summary,
        "distinct_environments": distinct_environments, "technical_reproduction": status,
        "operator_independence_verified": False, "observations": observations,
    }


def compare(root, *, manifest_path, manifest_sha, primary, reproduction, output):
    manifest = load_frozen(root, manifest_path, manifest_sha)
    destination = private_path(root, output)
    require(not any(destination.is_relative_to(private_path(root, run[3])) for run in (primary, reproduction)),
            "reproduction report must be outside both evidence stores")
    report = build_reproduction(root, manifest=manifest, manifest_sha=manifest_sha, primary=primary,
                                reproduction=reproduction)
    return write_document(destination, report), report["technical_reproduction"]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True)
    for name in ("manifest", "manifest-sha256", "out"):
        parser.add_argument(f"--{name}", required=True)
    for name in ("primary", "reproduction"):
        parser.add_argument(f"--{name}", required=True, nargs=4, metavar=("OPERATOR", "INDEX", "SHA256", "EVIDENCE"))
    args = parser.parse_args()
    try:
        pin, status = compare(private_root(args.root), manifest_path=args.manifest, manifest_sha=args.manifest_sha256,
                              primary=args.primary, reproduction=args.reproduction, output=args.out)
        print(pin)
        return 0 if status == "PASS" else 1
    except (VerifyAnythingError, OSError) as error:
        print(f"reviewer reproduction: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
