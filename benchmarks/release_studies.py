"""Revalidate both study decisions for one exact wheel and write their private status record."""

import argparse
from pathlib import Path
import sys

from verify_anything.common import canonical_json, digest, fields, read_json, sha256

from . import onboarding_review, reviewer_decision
from .reviewer_manifest import (
    ACCEPTANCE_PROFILES, CUSTOM_PROFILE, private_path, private_root, read_bytes, require, write_document,
)


STUDIES = {
    "onboarding": ("plan", "observations", "report", "review"),
    "protected": ("manifest", "packet", "review"),
}


def _pinned_document(root, path, pin, label):
    payload = read_bytes(private_path(root, path))
    require(digest(pin) and sha256(payload) == pin, f"{label} SHA-256 differs from its pin")
    document = read_json(payload)
    require(type(document) is dict, f"{label} must be an object")
    return document


def _revalidate(root, role, inputs, wheel_sha):
    fields(inputs, ("root", "record", "record_sha256", *STUDIES[role]))
    study = private_root(private_path(root, inputs["root"]))
    prior = _pinned_document(study, inputs["record"], inputs["record_sha256"], f"{role} decision record")
    require(prior.get("wheel_sha256") == wheel_sha, f"{role} decision refers to a different wheel")
    shared = {"review_path": inputs["review"], "review_sha": prior.get("review_sha256")}
    if role == "onboarding":
        current = onboarding_review.evaluate_review(
            study, **shared, report_path=inputs["report"], report_sha=prior.get("report_sha256"),
            plan=inputs["plan"], observations=inputs["observations"],
        )
    else:
        current = reviewer_decision.evaluate_review(
            study, **shared, manifest_path=inputs["manifest"], packet_path=inputs["packet"],
            packet_sha=prior.get("packet_sha256"),
        )
    require(canonical_json(current) == canonical_json(prior), f"{role} decision record differs from its pinned review")
    return {
        "decision": current["declared_decision"], "classification": current["classification"],
        "decision_record_sha256": inputs["record_sha256"], "acceptance_declared": current["acceptance_declared"],
        **({"acceptance_profile": current["acceptance_profile"]} if role == "protected" else {}),
    }


def write_status(root, *, request_path, request_sha, output):
    request = _pinned_document(root, request_path, request_sha, "study status request")
    version = request.get("schema_version")
    require(type(version) is int and version in (1, 2), "invalid study status request schema")
    required = ("schema_version", "wheel_sha256")
    if version == 2:
        required += ("protected_acceptance_profile",)
    fields(request, required, tuple(STUDIES))
    wheel = request["wheel_sha256"]
    require(digest(wheel), "invalid study status request wheel digest")
    profile = request.get("protected_acceptance_profile")
    if version == 2:
        require(type(profile) is str and profile in ACCEPTANCE_PROFILES and profile != CUSTOM_PROFILE,
                "unsupported protected acceptance profile")
    statuses = {}
    for role in STUDIES:
        inputs = request.get(role)
        statuses[role] = (
            _revalidate(root, role, inputs, wheel)
            if inputs is not None
            else {"decision": "MISSING", "acceptance_declared": False}
        )
    both_accepted = all(study["acceptance_declared"] for study in statuses.values())
    profile_details = {}
    if version == 2:
        profile_matches = statuses["protected"].get("acceptance_profile") == profile
        both_accepted = both_accepted and profile_matches
        profile_details = {"protected_acceptance_profile": profile, "protected_profile_matches": profile_matches}
    document = {
        "schema_version": version, "request_sha256": request_sha, "wheel_sha256": wheel, "studies": statuses,
        "study_acceptances_declared": both_accepted, "independence_verified": False, "release_qualified": False,
        **profile_details,
    }
    return write_document(private_path(root, output), document), both_accepted


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", required=True, type=Path)
    for name in ("request", "request-sha256", "out"):
        parser.add_argument(f"--{name}", required=True)
    args = parser.parse_args()
    try:
        pin, accepted = write_status(private_root(args.root), request_path=args.request,
                                     request_sha=args.request_sha256, output=args.out)
        print(pin)
        return 0 if accepted else 1
    except (ValueError, OSError) as error:
        print(f"release studies: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
