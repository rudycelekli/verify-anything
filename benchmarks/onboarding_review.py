"""Bind a private onboarding review declaration to independently replayable study records."""

import argparse
from pathlib import Path
import sys

from verify_anything.common import canonical_json, fields, token

from .onboarding_study import _read_pinned, _utc, evaluate
from .reviewer_manifest import now, private_path, private_root, require, write_document


CHECKS = ("first_use_and_consent", "preregistration_and_custody", "timing_and_assistance", "reviewer_independent")


def evaluate_review(root, *, report_path, report_sha, review_path, review_sha, plan, observations):
    report = _read_pinned(root, report_path, report_sha)
    review = _read_pinned(root, review_path, review_sha)
    fields(review, ("schema_version", "report_sha256", "reviewer", "observer", "decision", "decided_at", "checks"))
    require(type(review["schema_version"]) is int and review["schema_version"] == 1
            and review["report_sha256"] == report_sha, "onboarding review refers to a different score report")
    reviewer, observer = review["reviewer"], review["observer"]
    require(token(reviewer) and token(observer) and reviewer.casefold() != observer.casefold(),
            "onboarding review requires distinct declared reviewer and observer IDs")
    decision = review["decision"]
    require(decision in ("ACCEPT", "REJECT", "DEFER"), "invalid onboarding review decision")
    checks = review["checks"]
    fields(checks, CHECKS)
    require(all(type(result) is bool for result in checks.values()), "onboarding review checks must be boolean")
    require(type(report) is dict, "invalid onboarding score report")
    scored_at = _utc(report.get("scored_at"))
    require(scored_at <= _utc(review["decided_at"]) <= _utc(now()), "onboarding review time precedes scoring or is in the future")
    current = evaluate(root, plan=plan, plan_sha=report.get("plan_sha256"), observations=observations,
                       observations_sha=report.get("observations_sha256"), scored_at=scored_at,
                       require_current_head=decision == "ACCEPT")
    require(canonical_json(current) == canonical_json(report), "onboarding score differs from replayed study records")
    accepted = decision == "ACCEPT"
    if accepted:
        require(report["targets_met"] and all(checks.values()), "onboarding acceptance requires met targets and all review checks")
    return {
        "schema_version": 1, "classification": report["classification"], "study_id": report["study_id"],
        "wheel_sha256": report["wheel_sha256"], "report_sha256": report_sha, "review_sha256": review_sha,
        "plan_sha256": report["plan_sha256"], "observations_sha256": report["observations_sha256"],
        "reviewer": reviewer, "observer": observer, "decided_at": review["decided_at"], "declared_decision": decision,
        "declared_checks": checks, "targets_met": report["targets_met"], "acceptance_declared": accepted,
        "reviewer_identity_verified": False, "independence_verified": False,
    }


def record(root, *, output, **inputs):
    document = evaluate_review(root, **inputs)
    return write_document(private_path(root, output), document), document["acceptance_declared"]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True)
    for name in ("report", "report-sha256", "review", "review-sha256", "plan", "observations", "out"):
        parser.add_argument(f"--{name}", required=True)
    args = parser.parse_args()
    try:
        pin, accepted = record(private_root(args.root), report_path=args.report, report_sha=args.report_sha256,
                               review_path=args.review, review_sha=args.review_sha256, plan=args.plan,
                               observations=args.observations, output=args.out)
        print(pin)
        return 0 if accepted else 1
    except (ValueError, OSError) as error:
        print(f"onboarding review: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
