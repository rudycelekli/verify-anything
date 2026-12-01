"""Bind distinct valid alternatives to controls under the same frozen contract rules."""

from collections import Counter

from verify_anything.common import digest, fields, read_json, sha256, token

from .reviewer_manifest import FAMILIES, paired_inputs, private_path, read_bytes, require


def load_equivalence(root, path, pin, manifest, manifest_sha):
    payload = read_bytes(private_path(root, path))
    require(digest(pin) and sha256(payload) == pin, "equivalence plan SHA-256 differs from its pin")
    plan = read_json(payload)
    fields(plan, ("schema_version", "manifest_sha256", "adjudicator", "pairs"))
    require(type(plan["schema_version"]) is int and plan["schema_version"] == 1
            and plan["manifest_sha256"] == manifest_sha, "equivalence plan refers to a different manifest")
    require(token(plan["adjudicator"]), "invalid equivalence adjudicator")
    require(type(plan["pairs"]) is list and plan["pairs"], "equivalence plan requires a paired alternative")
    cases = {case["id"]: case for case in manifest["cases"]}
    alternatives, controls = set(), set()
    for entry in plan["pairs"]:
        fields(entry, ("alternative", "control", "relation"))
        alternative, control = entry["alternative"], entry["control"]
        require(token(alternative) and alternative in cases and alternative not in alternatives
                and token(control) and control in cases, "unknown or repeated alternative or unknown control")
        require(token(entry["relation"]), "invalid equivalence relation")
        valid, reference = cases[alternative], cases[control]
        require(valid["expected"] == reference["expected"] == "ACCEPTED",
                "equivalence pairs require two valid labels")
        require(paired_inputs(valid, reference),
                "equivalence pairs require matching group, rules, prior state and distinct outcomes")
        alternatives.add(alternative)
        controls.add(control)
    require(alternatives.isdisjoint(controls), "equivalence controls must be separate from alternatives")
    return plan


def evaluate_equivalence(plan, pin, rows, method):
    outcomes = {row["id"]: row for row in rows}
    by_family = {family: Counter(total=0, demonstrated=0) for family in FAMILIES}
    pairs = []
    for entry in plan["pairs"]:
        alternative, control = (outcomes[entry[name]] for name in ("alternative", "control"))
        actual, reference = (row["methods"][method]["verdict"] for row in (alternative, control))
        demonstrated = actual == reference == "ACCEPTED"
        counts = by_family[alternative["family"]]
        counts["total"] += 1
        counts["demonstrated"] += demonstrated
        pairs.append(entry | {
            "family": alternative["family"], "alternative_verdict": actual, "control_verdict": reference,
            "demonstrated": demonstrated, "alternative_evidence_sha256": alternative["evidence_sha256"],
            "control_evidence_sha256": control["evidence_sha256"],
        })
    return {
        "plan_sha256": pin, "adjudicator": plan["adjudicator"], "total": len(pairs),
        "demonstrated": sum(pair["demonstrated"] for pair in pairs),
        "families_demonstrated": sum(counts["demonstrated"] > 0 for counts in by_family.values()),
        "by_family": {family: dict(counts) for family, counts in by_family.items()}, "pairs": pairs,
    }
