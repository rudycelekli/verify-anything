"""Validate a preregistered panel of invalid outputs paired with valid controls."""

from collections import Counter

from verify_anything.common import digest, fields, read_json, sha256, token

from .reviewer_manifest import private_path, read_bytes, require


def load_mutations(root, path, pin, manifest, manifest_sha):
    payload = read_bytes(private_path(root, path))
    require(digest(pin) and sha256(payload) == pin, "mutation plan SHA-256 differs from its pin")
    plan = read_json(payload)
    fields(plan, ("schema_version", "manifest_sha256", "adjudicator", "pairs"))
    require(type(plan["schema_version"]) is int and plan["schema_version"] == 1
            and plan["manifest_sha256"] == manifest_sha, "mutation plan refers to a different manifest")
    require(token(plan["adjudicator"]), "invalid mutation adjudicator")
    require(type(plan["pairs"]) is list and plan["pairs"], "mutation plan requires at least one paired mutant")
    cases = {case["id"]: case for case in manifest["cases"]}
    seen = set()
    for entry in plan["pairs"]:
        fields(entry, ("mutant", "control", "operator"))
        mutant, control = entry["mutant"], entry["control"]
        require(token(mutant) and mutant in cases and mutant not in seen and token(control) and control in cases,
                "unknown or repeated mutant or unknown control")
        require(token(entry["operator"]), "invalid mutation operator")
        invalid, valid = cases[mutant], cases[control]
        require((invalid["expected"], valid["expected"]) == ("REJECTED", "ACCEPTED"),
                "mutation pair requires a rejected mutant and accepted control label")
        require(
            invalid["group"] == valid["group"]
            and invalid["contract"]["rules_sha256"] == valid["contract"]["rules_sha256"]
            and invalid["before"]["sha256"] == valid["before"]["sha256"]
            and invalid["after"]["sha256"] != valid["after"]["sha256"],
            "mutation pair requires matching group, rules, prior state and distinct outcomes",
        )
        seen.add(mutant)
    return plan


def evaluate_mutations(plan, pin, rows, method):
    outcomes = {row["id"]: row for row in rows}
    operators = {}
    pairs = []
    control_failures = set()
    for entry in plan["pairs"]:
        mutant, control = (outcomes[entry[name]] for name in ("mutant", "control"))
        invalid, valid = (row["methods"][method]["verdict"] for row in (mutant, control))
        killed = invalid == "REJECTED" and valid == "ACCEPTED"
        counts = operators.setdefault(entry["operator"], Counter())
        counts["total"] += 1
        counts["killed"] += killed
        if valid != "ACCEPTED":
            control_failures.add(control["id"])
        pairs.append(entry | {
            "risk": mutant["risk"], "killed": killed,
            "mutant_verdict": invalid, "control_verdict": valid,
            "mutant_evidence_sha256": mutant["evidence_sha256"],
            "control_evidence_sha256": control["evidence_sha256"],
        })
    survivors = [pair["mutant"] for pair in pairs if not pair["killed"]]
    critical = [pair for pair in pairs if pair["risk"] == "critical"]
    return {
        "plan_sha256": pin, "adjudicator": plan["adjudicator"],
        "total": len(pairs), "killed": len(pairs) - len(survivors),
        "operators": {name: dict(counts) for name, counts in operators.items()},
        "survivors": survivors, "critical_total": len(critical),
        "critical_survivors": [pair["mutant"] for pair in critical if not pair["killed"]],
        "control_count": len({pair["control"] for pair in pairs}), "control_failures": sorted(control_failures),
        "pairs": pairs,
    }
