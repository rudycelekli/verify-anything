"""Validate declared verdict changes against one exact contract and set of receipts."""

import os
import stat

from .common import VerifyAnythingError, canonical_json, digest, fields, read_json, sha256
from .engine import Verdict

_MAX_POLICY_BYTES = 4_194_304
_VERDICTS = tuple(verdict.value for verdict in Verdict)


class ComparisonPolicyError(VerifyAnythingError):
    """The expected-transitions document is invalid for the requested comparison."""


def load_policy(path):
    try:
        with os.fdopen(os.open(path, os.O_RDONLY | os.O_NONBLOCK), "rb") as source:
            if not stat.S_ISREG(os.fstat(source.fileno()).st_mode):
                raise ComparisonPolicyError("transition policy must be a regular file")
            data = source.read(_MAX_POLICY_BYTES + 1)
    except OSError as error:
        raise ComparisonPolicyError("cannot open transition policy") from error
    if len(data) > _MAX_POLICY_BYTES:
        raise ComparisonPolicyError("transition policy size limit exceeded")
    try:
        policy = read_json(data)
    except VerifyAnythingError as error:
        raise ComparisonPolicyError(str(error)) from error
    if type(policy) is not dict:
        raise ComparisonPolicyError("transition policy must be a JSON object")
    return policy


def policy_run_ids(policy):
    cohort = policy.get("run_ids")
    if (type(cohort) is not list or not cohort or not all(digest(run_id) for run_id in cohort)
            or len(set(cohort)) != len(cohort)):
        raise ComparisonPolicyError("transition policy run_ids must contain one or more distinct run IDs")
    return cohort


def prepare_policy(policy, identifiers, proposed):
    try:
        policy_sha256 = sha256(canonical_json(policy))
        fields(policy, ("schema_version", "proposed_contract_sha256", "run_ids", "transitions"))
        if type(policy["schema_version"]) is not int or policy["schema_version"] != 1:
            raise VerifyAnythingError("unsupported transition policy schema version")
        if policy["proposed_contract_sha256"] != proposed.sha256:
            raise VerifyAnythingError("transition policy pin does not match the proposed contract")
        allowed = set(identifiers)
        if set(policy_run_ids(policy)) != allowed:
            raise VerifyAnythingError("transition policy must pin exactly the requested run IDs")
        pairs = policy["transitions"]
        if type(pairs) is not dict:
            raise VerifyAnythingError("transitions must be an object keyed by run ID")
        result = {}
        for run_id, transition in pairs.items():
            if not digest(run_id) or run_id not in allowed:
                raise VerifyAnythingError("every declared transition must name a requested run ID")
            fields(transition, ("original", "proposed"))
            original, candidate = transition["original"], transition["proposed"]
            if original not in _VERDICTS or candidate not in _VERDICTS or original == candidate:
                raise VerifyAnythingError(f"expected two distinct verdicts for run {run_id}")
            result[run_id] = (original, candidate)
        return result, policy_sha256
    except VerifyAnythingError as error:
        raise ComparisonPolicyError(str(error)) from error


def transition_gate(expected, policy_sha256, rows, unavailable):
    mismatches = []
    for row in rows:
        if "error" in row:
            continue
        run_id = row["source_run_id"]
        original, proposed = row["original"]["verdict"], row["proposed"]["verdict"]
        wanted_original, wanted_proposed = expected.get(run_id, (original, original))
        if (original, proposed) != (wanted_original, wanted_proposed):
            mismatches.append({"source_run_id": run_id, "expected_original": wanted_original,
                               "expected_proposed": wanted_proposed, "actual_original": original,
                               "actual_proposed": proposed})
    if mismatches:
        status = "FAIL"
    elif unavailable:
        status = "INCONCLUSIVE"
    else:
        status = "PASS"
    return {"policy": "expect-transitions", "status": status, "transitions_declared": len(expected),
            "policy_sha256": policy_sha256, "mismatches": mismatches}
