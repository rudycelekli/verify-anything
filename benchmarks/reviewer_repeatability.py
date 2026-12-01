"""Repeat a preregistered reviewer panel with fresh observations and replayed receipts."""

import argparse
from pathlib import Path
import sys

from verify_anything import EvidenceStore, VerifyAnythingError
from verify_anything.common import digest, fields, read_json, sha256

from .reviewer import METHOD, _prepare_cases, _record_case, _replay_rows
from .reviewer_manifest import load_frozen, private_path, private_root, read_bytes, require, write_document


PANEL_SIZE = 30
REPETITIONS = 10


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
    attempts = {case["id"]: [] for case in panel["cases"]}
    identities, environments = set(), {}
    for _ in range(REPETITIONS):
        index = {case["id"]: _record_case(store, case, contract, paths)
                 for case, contract, paths in prepared}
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
    stable = sum(case["stable"] for case in cases)
    report = {
        "schema_version": 1, "classification": manifest["classification"], "manifest_sha256": manifest_sha,
        "wheel_sha256": manifest.get("wheel", {}).get("sha256"), "panel_sha256": panel_sha,
        "case_count": len(cases), "repetitions_per_case": REPETITIONS, "verified_executions": len(identities),
        "stable_cases": stable, "cases_matching_label_on_every_repetition": sum(case["matched_label"] for case in cases),
        "repeatability_target_met": len(cases) == PANEL_SIZE and stable == len(cases),
        "release_qualified": False, "evidence_environments": environments, "cases": cases,
    }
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
