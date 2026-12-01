"""Compare two complete, separately executed runs of a frozen evaluation."""

import argparse
from datetime import datetime
from pathlib import Path
import sys

from verify_anything import EvidenceStore, VerifyAnythingError
from verify_anything.common import token

from .reviewer import PANEL_GATES, _check_receipt, _load_index
from .reviewer_manifest import load_frozen, private_path, private_root, require, write_document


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


def compare(root, *, manifest_path, manifest_sha, primary, reproduction, output):
    manifest = load_frozen(root, manifest_path, manifest_sha)
    require(all(token(run[0]) for run in (primary, reproduction))
            and primary[0].casefold() != reproduction[0].casefold(), "two distinct declared operator IDs are required")
    require(primary[2] != reproduction[2], "reproduction requires a different receipt index")
    stores = [private_path(root, run[3]) for run in (primary, reproduction)]
    require(stores[0] != stores[1], "reproduction requires a separate evidence store")
    destination = private_path(root, output)
    require(not any(destination.is_relative_to(store) for store in stores),
            "reproduction report must be outside both evidence stores")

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
    disagreement = [row["id"] for row in observations if row["primary_verdict"] != row["reproduced_verdict"]]
    replay_disagreement = [row["id"] for row in observations
                           if row["primary_replay_disagreement"] or row["reproduced_replay_disagreement"]]
    environments = [set(run["environments"]) for run in references]
    distinct_environments = all(len(found) == 1 for found in environments) and environments[0] != environments[1]
    status = technical_status(manifest["classification"], first_panels, distinct_environments,
                              not (disagreement or replay_disagreement))
    report = {
        "schema_version": 1, "classification": manifest["classification"], "manifest_sha256": manifest_sha,
        "wheel_sha256": manifest.get("wheel", {}).get("sha256"), "case_count": len(observations),
        "primary": references[0], "reproduction": references[1],
        "preregistered_panel_sha256": first_panels,
        "matching_verdicts": len(observations) - len(disagreement), "disagreement_case_ids": disagreement,
        "replay_disagreement_case_ids": replay_disagreement,
        "distinct_environments": distinct_environments, "technical_reproduction": status,
        "operator_independence_verified": False, "observations": observations,
    }
    return write_document(destination, report), status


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
