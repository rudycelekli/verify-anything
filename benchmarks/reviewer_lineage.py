"""Audit declared repository, template and business-rule groups before protected evaluation."""

import argparse
from collections import Counter, defaultdict
from pathlib import Path
import sys

from verify_anything import VerifyAnythingError
from verify_anything.common import digest, fields, read_json, sha256, token

from .reviewer_manifest import case_group_conflicts, load_frozen, private_path, private_root, read_bytes, require, write_document


SPLITS = ("development", "regression", "protected")
LINEAGE = ("repository", "template", "rule")


def build_lineage_report(root, *, manifest, manifest_sha, lineage_path, lineage_sha):
    raw = read_bytes(private_path(root, lineage_path))
    require(digest(lineage_sha) and sha256(raw) == lineage_sha, "lineage ledger SHA-256 differs from its pin")
    ledger = read_json(raw)
    fields(ledger, ("schema_version", "manifest_sha256", "cases"))
    require(type(ledger["schema_version"]) is int and ledger["schema_version"] == 1
            and ledger["manifest_sha256"] == manifest_sha, "lineage ledger refers to a different manifest")
    require(type(ledger["cases"]) is list, "lineage cases must be an array")
    protected = {case["id"]: case["group"] for case in manifest["cases"]}
    identities = set()
    indexed_protected = set()
    counts = Counter()
    memberships = defaultdict(lambda: defaultdict(list))
    protected_groups = defaultdict(set)
    for row in ledger["cases"]:
        fields(row, ("id", "split", *LINEAGE))
        name, split = row["id"], row["split"]
        require(token(name) and name not in identities and split in SPLITS, "invalid or repeated lineage case")
        require(all(token(row[dimension]) for dimension in LINEAGE), "invalid lineage identifier")
        identities.add(name)
        counts[split] += 1
        if split == "protected":
            require(name in protected, "lineage ledger contains a case outside the frozen protected manifest")
            indexed_protected.add(name)
        for dimension in LINEAGE:
            key = (dimension, row[dimension].casefold())
            memberships[key][split].append(name)
            if split == "protected":
                protected_groups[key].add(protected[name])
    require(indexed_protected == protected.keys(), "lineage ledger omits frozen protected cases")

    overlaps = [
        {"dimension": dimension, "origin": origin, "cases_by_split": dict(by_split)}
        for (dimension, origin), by_split in sorted(memberships.items()) if len(by_split) > 1
    ]
    group_conflicts = [
        {"dimension": dimension, "origin": origin, "protected_groups": sorted(groups)}
        for (dimension, origin), groups in sorted(protected_groups.items()) if len(groups) > 1
    ]
    observed_conflicts = case_group_conflicts(manifest["cases"])
    missing_splits = [split for split in SPLITS if not counts[split]]
    return {
        "schema_version": 1, "classification": manifest["classification"], "manifest_sha256": manifest_sha,
        "wheel_sha256": manifest.get("wheel", {}).get("sha256"), "lineage_sha256": lineage_sha,
        "counts": {split: counts[split] for split in SPLITS}, "missing_splits": missing_splits,
        "cross_split_overlaps": overlaps, "protected_group_conflicts": group_conflicts,
        "observed_group_conflicts": observed_conflicts,
        "declared_separation_checks_passed": not (overlaps or group_conflicts or observed_conflicts or missing_splits),
        "independent_origin_verified": False,
    }


def audit(root, *, manifest_path, manifest_sha, lineage_path, lineage_sha, output):
    manifest = load_frozen(root, manifest_path, manifest_sha)
    report = build_lineage_report(root, manifest=manifest, manifest_sha=manifest_sha,
                                  lineage_path=lineage_path, lineage_sha=lineage_sha)
    return write_document(private_path(root, output), report), report["declared_separation_checks_passed"]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", required=True, type=Path)
    for name in ("manifest", "manifest-sha256", "lineage", "lineage-sha256", "out"):
        parser.add_argument(f"--{name}", required=True)
    args = parser.parse_args()
    try:
        address, passed = audit(
            private_root(args.root), manifest_path=args.manifest, manifest_sha=args.manifest_sha256,
            lineage_path=args.lineage, lineage_sha=args.lineage_sha256, output=args.out,
        )
        print(address)
        return 0 if passed else 1
    except (VerifyAnythingError, OSError) as error:
        print(f"reviewer lineage: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
