"""Bind a declared protected evaluation decision to the exact reviewer packet."""

import argparse
from pathlib import Path
import sys

from verify_anything.common import digest, fields, read_json, sha256, token

from .reviewer_manifest import (
    CUSTOM_PROFILE, now, parse_utc, private_path, private_root, read_bytes, require, write_document,
)
from .reviewer_packet import LABEL_REPORT, replay_packet


CHECKS = (
    "contract_scope_and_thresholds", "preregistration_and_custody",
    "label_and_oracle_independence", "baseline_comparability", "reviewer_independent",
)


def _read_pinned(root, path, pin, description):
    payload = read_bytes(private_path(root, path))
    require(digest(pin) and sha256(payload) == pin, f"{description} SHA-256 differs from its pin")
    document = read_json(payload)
    require(type(document) is dict, f"{description} must be an object")
    return document


def evaluate_review(root, *, manifest_path, packet_path, packet_sha, review_path, review_sha):
    review = _read_pinned(root, review_path, review_sha, "review declaration")
    fields(review, (
        "schema_version", "packet_sha256", "reviewer", "producer", "implementation_owner",
        "decided_at", "decision", "checks",
    ))
    require(type(review["schema_version"]) is int and review["schema_version"] == 1
            and review["packet_sha256"] == packet_sha, "review declaration refers to a different packet")
    reviewer, producer, owner = (review[role] for role in ("reviewer", "producer", "implementation_owner"))
    require(all(token(role) for role in (reviewer, producer, owner))
            and reviewer.casefold() not in (producer.casefold(), owner.casefold()),
            "reviewer must be distinct from the declared producer and implementation owner")
    decision = review["decision"]
    require(decision in ("ACCEPT", "REJECT", "DEFER"), "invalid protected evaluation decision")
    checks = review["checks"]
    fields(checks, CHECKS)
    require(all(type(result) is bool for result in checks.values()), "review checks must be boolean")

    rebuilt, manifest = replay_packet(root, manifest_path=manifest_path, packet_path=packet_path, packet_sha=packet_sha)
    entries = rebuilt["reports"]

    earliest = parse_utc(manifest["frozen_at"])
    if "candidate" in entries:
        candidate = entries["candidate"]
        score = _read_pinned(root, candidate["path"], candidate["sha256"], "candidate report")
        earliest = max(earliest, parse_utc(score.get("scored_at")))
    require(earliest <= parse_utc(review["decided_at"]) <= parse_utc(now()),
            "review decision precedes the freeze or score, or is in the future")

    accepted = decision == "ACCEPT"
    if accepted:
        require("reviewer_kit_sha256" in manifest, "protected acceptance requires a frozen reviewer kit SHA-256")
        if rebuilt["classification"] == "reviewer-held" and LABEL_REPORT in entries:
            label_entry = entries[LABEL_REPORT]
            labels = _read_pinned(root, label_entry["path"], label_entry["sha256"], "label report")
            labelers = {labeler.casefold() for labeler in labels["reviewer_ledger_sha256"]}
            require(labelers.isdisjoint((producer.casefold(), owner.casefold())),
                    "label reviewer conflicts with the declared producer or implementation owner")
        require(
            rebuilt["classification"] == "reviewer-held" and rebuilt["acceptance_profile"] != CUSTOM_PROFILE
            and rebuilt["review_packet_complete"] and not rebuilt["unresolved_reports"] and all(checks.values()),
            "protected acceptance requires a complete reviewer-held packet with resolved gates and all review checks",
        )
    return {
        "schema_version": 1, "classification": rebuilt["classification"], "acceptance_profile": rebuilt["acceptance_profile"],
        "wheel_sha256": rebuilt["wheel_sha256"], "manifest_sha256": rebuilt["manifest_sha256"],
        "reviewer_kit_sha256": manifest.get("reviewer_kit_sha256"),
        "packet_sha256": packet_sha, "review_sha256": review_sha,
        "reviewer": reviewer, "producer": producer, "implementation_owner": owner,
        "decided_at": review["decided_at"], "declared_decision": decision, "declared_checks": checks,
        "missing_reports": rebuilt["missing_reports"], "unresolved_reports": rebuilt["unresolved_reports"],
        "acceptance_declared": accepted, "reviewer_identity_verified": False,
        "independence_verified": False, "release_qualified": False,
    }


def record(root, *, output, **inputs):
    document = evaluate_review(root, **inputs)
    return write_document(private_path(root, output), document), document["acceptance_declared"]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", required=True, type=Path)
    for name in ("manifest", "packet", "packet-sha256", "review", "review-sha256", "out"):
        parser.add_argument(f"--{name}", required=True)
    args = parser.parse_args()
    try:
        pin, accepted = record(private_root(args.root), manifest_path=args.manifest, packet_path=args.packet,
                               packet_sha=args.packet_sha256, review_path=args.review,
                               review_sha=args.review_sha256, output=args.out)
        print(pin)
        return 0 if accepted else 1
    except (KeyError, TypeError, ValueError, OSError) as error:
        print(f"reviewer decision: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
