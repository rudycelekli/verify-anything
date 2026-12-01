"""Verify deterministic release benchmark results against retained hosted pins."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import sys


MANIFESTS = ("development-manifest.json", "evaluator-manifest.json", "workflow-manifest.json")


def _hash(value):
    return sha256(json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()).hexdigest()


def _observations(report, *, checks=False):
    rows = {}
    for row in report["observations"]:
        identifier = row["id"]
        if identifier in rows:
            raise ValueError(f"duplicate benchmark case: {identifier}")
        rows[identifier] = {
            "expected": row["expected"],
            "verdicts": {name: result["verdict"] for name, result in row["methods"].items()},
        }
        if checks:
            verifier = row["methods"]["verify_anything"]
            rows[identifier]["checks"] = verifier["check_results"]
            rows[identifier]["snapshots"] = verifier["receipt"]["snapshots"]
    if not rows or len(rows) != report["cases"]:
        raise ValueError("benchmark observations do not cover the reported cases")
    return rows


def _interventions(report):
    return [
        {**{key: value for key, value in result.items() if key != "observations"},
         "observations": [
             {**{key: value for key, value in row.items() if key not in ("original", "mutated")},
              "original": row["original"]["verdict"], "mutated": row["mutated"]["verdict"]}
             for row in result["observations"]
         ]}
        for result in report["evaluator_interventions"]["results"]
    ]


def fingerprints(root):
    development = json.loads((root / "development-report.json").read_bytes())
    workflow = json.loads((root / "workflow-report.json").read_bytes())
    manifest_pins = {name: sha256((root / name).read_bytes()).hexdigest() for name in MANIFESTS}
    for report, key, manifest in (
        (development, "corpus_manifest_sha256", MANIFESTS[0]),
        (development, "evaluator_witness_manifest_sha256", MANIFESTS[1]),
        (workflow, "corpus_manifest_sha256", MANIFESTS[2]),
    ):
        if report[key] != manifest_pins[manifest]:
            raise ValueError(f"report refers to different manifest bytes: {manifest}")
    return {
        "distribution_checksums_sha256": sha256((root / "SHA256SUMS").read_bytes()).hexdigest(),
        "manifests": manifest_pins,
        "development_sources": _hash(development["source_sha256"]),
        "workflow_sources": _hash(workflow["source_sha256"]),
        "development_case_outcomes": _hash(_observations(development)),
        "workflow_case_outcomes": _hash(_observations(workflow, checks=True)),
        "evaluator_interventions": _hash(_interventions(development)),
        "repeatability": _hash(development["repeatability"]),
        "reliability": _hash({key: value for key, value in development["reliability"].items() if key != "time"}),
        "accepted_receipt_completeness": _hash(development["accepted_receipt_completeness"]),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--results", type=Path, required=True)
    parser.add_argument("--evidence", type=Path, required=True)
    args = parser.parse_args()
    try:
        evidence = json.loads(args.evidence.read_bytes())
        expected = evidence["fingerprints"]
        if evidence.get("schema_version") != 1 or type(expected) is not dict:
            raise ValueError("expected a version 1 fingerprint record")
        observed = fingerprints(args.results)
        changed = sorted(key for key in expected.keys() | observed.keys() if expected.get(key) != observed.get(key))
        if changed:
            print(f"Changed release benchmark fingerprints: {', '.join(changed)}", file=sys.stderr)
            return 1
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as error:
        print(f"Release benchmark verification failed: {error}", file=sys.stderr)
        return 2
    print("Release benchmark fingerprints match.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
