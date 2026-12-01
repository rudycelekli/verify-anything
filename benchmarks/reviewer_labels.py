"""Audit separately recorded reference labels for one blinded protected study."""

import argparse
from collections import Counter
from pathlib import Path
import sys

from verify_anything.common import fields, token

from .protected_comparison import _plan_cases, _read
from .reviewer_manifest import LABELS, load_frozen, private_path, private_root, require, write_document


def _labels(document, plan_sha, cases):
    fields(document, ("schema_version", "plan_sha256", "reviewer", "labels"))
    require(type(document["schema_version"]) is int and document["schema_version"] == 1
            and document["plan_sha256"] == plan_sha, "reference labels refer to a different blinded plan")
    require(token(document["reviewer"]), "invalid reference reviewer ID")
    require(type(document["labels"]) is list, "reference labels must be a list")
    labels = {}
    for entry in document["labels"]:
        fields(entry, ("id", "label"))
        identifier = entry["id"]
        require(type(identifier) is str and identifier in cases and identifier not in labels,
                "unknown or repeated reference label case")
        require(entry["label"] in (*LABELS, "UNRESOLVED"), "invalid reference label")
        labels[identifier] = entry["label"]
    require(labels.keys() == cases.keys(), "reference ledger omits blinded cases")
    return document["reviewer"], labels


def _disposition(votes, expected):
    if "UNRESOLVED" in votes:
        return "unresolved"
    if len(set(votes)) != 1:
        return "reviewer_disagreement"
    return "match" if votes[0] == expected else "frozen_label_conflict"


def build_audit(root, *, manifest, manifest_sha, plan_path, plan_sha, ledgers):
    plan = _read(root, plan_path, plan_sha)
    cases = _plan_cases(plan, manifest, manifest_sha)
    reviewer_ids, votes, pins = set(), {}, {}
    for path, digest in ledgers:
        reviewer, labels = _labels(_read(root, path, digest), plan_sha, cases)
        key = reviewer.casefold()
        require(key not in reviewer_ids, "repeated reference reviewer ID")
        reviewer_ids.add(key)
        votes[reviewer] = labels
        pins[reviewer] = digest
    require(len(votes) >= 2, "reference label audit requires at least two distinct reviewers")
    observations = []
    for identifier, (case, input_sha) in cases.items():
        labels = {reviewer: entries[identifier] for reviewer, entries in votes.items()}
        observations.append({
            "id": identifier, "input_sha256": input_sha, "risk": case["risk"], "frozen_label": case["expected"],
            "reviewer_labels": labels, "disposition": _disposition(list(labels.values()), case["expected"]),
        })
    dispositions = Counter(row["disposition"] for row in observations)
    passed = dispositions["match"] == len(cases)
    return {
        "schema_version": 1, "classification": manifest["classification"], "manifest_sha256": manifest_sha,
        "wheel_sha256": manifest.get("wheel", {}).get("sha256"), "plan_sha256": plan_sha,
        "reviewer_ledger_sha256": pins, "case_count": len(cases), "dispositions": dict(dispositions),
        "critical_cases_needing_review": [row["id"] for row in observations
                                          if row["risk"] == "critical" and row["disposition"] != "match"],
        "label_review_passed": passed, "reviewer_independence_verified": False, "observations": observations,
    }


def audit(root, *, out, **inputs):
    result = build_audit(root, **inputs)
    return write_document(private_path(root, out), result), result["label_review_passed"]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True)
    for name in ("manifest", "manifest-sha256", "plan", "plan-sha256", "out"):
        parser.add_argument(f"--{name}", required=True)
    parser.add_argument("--ledger", action="append", nargs=2, required=True, metavar=("PATH", "SHA256"))
    args = parser.parse_args()
    try:
        root = private_root(args.root)
        manifest = load_frozen(root, args.manifest, args.manifest_sha256)
        digest, passed = audit(root, manifest=manifest, manifest_sha=args.manifest_sha256,
                               plan_path=args.plan, plan_sha=args.plan_sha256, ledgers=args.ledger, out=args.out)
        print(digest)
        return 0 if passed else 1
    except (KeyError, TypeError, ValueError, OSError) as error:
        print(f"reference label audit: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
