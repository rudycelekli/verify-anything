"""Bind a declared protected evaluation decision to the exact reviewer packet."""

import argparse
from pathlib import Path
import sys

from verify_anything.common import canonical_json, digest, fields, read_json, sha256, token

from .reviewer_manifest import (
    CUSTOM_PROFILE, load_frozen, now, parse_utc, private_path, private_root, read_bytes, require, write_document,
)
from .reviewer_packet import build_packet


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


def _source_references(packet, key):
    references = packet.get(key, [])
    require(type(references) is list, f"invalid {key} references")
    for entry in references:
        fields(entry, ("path", "sha256"))
    return [(entry["path"], entry["sha256"]) for entry in references]


def _named_reference(packet, key, names):
    if key not in packet:
        return None
    source = packet[key]
    fields(source, names)
    return tuple(source[name] for name in names)


def evaluate_review(root, *, manifest_path, packet_path, packet_sha, review_path, review_sha):
    packet = _read_pinned(root, packet_path, packet_sha, "review packet")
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

    manifest_sha = packet.get("manifest_sha256")
    manifest = load_frozen(root, manifest_path, manifest_sha)
    entries = packet.get("reports")
    require(type(entries) is dict, "review packet lacks report references")
    for entry in entries.values():
        fields(entry, ("path", "sha256", "status"))
    reports = [(role, entry["path"], entry["sha256"]) for role, entry in entries.items()]
    plan_refs = packet.get("plans", {})
    require(type(plan_refs) is dict, "invalid study plan references")
    for entry in plan_refs.values():
        fields(entry, ("path", "sha256"))
    plans = [(role, entry["path"], entry["sha256"]) for role, entry in plan_refs.items()]
    run_fields = ("index_path", "index_sha256", "evidence_path")
    rebuilt = build_packet(root, manifest=manifest, manifest_sha=manifest_sha, reports=reports, plans=plans,
                           ledgers=_source_references(packet, "label_ledgers"),
                           baselines=_source_references(packet, "baseline_results"),
                           candidate_run=_named_reference(packet, "candidate_run", run_fields),
                           reproduction_run=_named_reference(packet, "reproduction_run", run_fields),
                           repeatability_evidence=packet.get("repeatability_evidence"),
                           cost_inputs=_named_reference(packet, "cost_inputs", ("basis_path", "ledger_path", "ledger_sha256")),
                           lineage_ledger=_named_reference(packet, "lineage_ledger", ("path", "sha256")))
    require(canonical_json(rebuilt) == canonical_json(packet), "review packet differs from its pinned reports")

    earliest = parse_utc(manifest["frozen_at"])
    if "candidate" in entries:
        candidate = entries["candidate"]
        score = _read_pinned(root, candidate["path"], candidate["sha256"], "candidate report")
        earliest = max(earliest, parse_utc(score.get("scored_at")))
    require(earliest <= parse_utc(review["decided_at"]) <= parse_utc(now()),
            "review decision precedes the freeze or score, or is in the future")

    accepted = decision == "ACCEPT"
    if accepted:
        require(
            rebuilt["classification"] == "reviewer-held" and rebuilt["acceptance_profile"] != CUSTOM_PROFILE
            and rebuilt["review_packet_complete"] and not rebuilt["unresolved_reports"] and all(checks.values()),
            "protected acceptance requires a complete reviewer-held packet with resolved gates and all review checks",
        )
    return {
        "schema_version": 1, "classification": rebuilt["classification"], "acceptance_profile": rebuilt["acceptance_profile"],
        "wheel_sha256": rebuilt["wheel_sha256"], "manifest_sha256": manifest_sha,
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
