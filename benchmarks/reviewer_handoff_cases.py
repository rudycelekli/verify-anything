"""Public synthetic cases for cross-platform reviewer handoff validation."""

from dataclasses import dataclass
from itertools import islice, permutations

from .corpus import Files
from .run import canonical


# Archived three-case CI handoff at commit 601cc0e (run 46627849005).
# Only the original contract IDs are specific to that fixture. The case IDs
# "positive", "negative" and "unknown" are generic reviewer labels.
LEGACY_BEFORE = "9c503834679c42fbee41331a2ba474dd75493875797be95fe4e43a0e5edf0d66"
LEGACY_FIXTURES = (
    ("synthetic-review-positive", "b129e39840e6d90813407b5090191f7c2201515bf25ec9467d53488df840dff9",
     "326d22fbdf84988ecbd7ac4fc3c79e8ae17d8520f7ede7ec335b6a72aabd14b2"),
    ("synthetic-review-negative", "476e1fd16331483c5d25c7f7ee7ebf2b5b3c390d950f3932d8b8c3b389836a2e",
     "021ccbf3ecd2a5af8559f0a8dce047c0653e9f35cb6fde5ddab40b2a917c3f8f"),
    ("synthetic-review-unknown", "d8b1bdc1722a65f312d4d0fed1abc5a4896976ece7f0665540430f9aff65b701",
     "f351d40933f73c15819bbabb86c42da184ae9abdb3c3d2bc103cd81cc019e6b9"),
)


@dataclass(frozen=True)
class HandoffCase:
    id: str
    expected: str
    contract: dict
    before: Files
    after: Files


def handoff_panels() -> tuple[list[HandoffCase], list[dict], list[dict]]:
    records = [{"id": str(number), "state": "ready"} for number in range(4)]
    orderings = islice(permutations(records), 11)
    samples = (
        ("software", "settings.json", "json_pointer_equal", {"pointer": "/enabled", "expected": True},
         [canonical({"enabled": True, "build": number}) for number in range(11)], b'{"enabled":false}'),
        ("data", "records.csv", "csv_records", {"key": "id", "expected": records},
         [("id,state\n" + "".join(f"{row['id']},{row['state']}\n" for row in order)).encode() for order in orderings],
         b"id,state\n"),
        ("filesystem", "output.txt", "text_contains", {"text": "artifact ready"},
         [f"artifact ready\nproducer build {number}\n".encode() for number in range(11)], b"artifact pending"),
    )
    cases, mutants, alternatives = [], [], []
    for family, path, check, params, valid, invalid in samples:
        declaration = {
            "schema_version": 1, "id": f"synthetic-handoff-{family}", "version": "1.0.0",
            "family": family, "risk": "critical", "allowed_changes": [path, "proof.txt"],
            "evidence": {"required_paths": ["proof.txt"]},
            "checks": [{"id": "outcome", "type": check, "mandatory": True, "params": params | {"path": path}}],
        }
        control, mutant = f"{family}-control", f"{family}-mutant"
        outcomes = [(control, "ACCEPTED", valid[0]), (mutant, "REJECTED", invalid),
                    (f"{family}-unknown", "INCONCLUSIVE", valid[0])]
        mutants.append({"mutant": mutant, "control": control, "operator": "wrong-output"})
        for index, payload in enumerate(valid[1:], 1):
            name = f"{family}-alternative-{index:02}"
            outcomes.append((name, "ACCEPTED", payload))
            alternatives.append({"alternative": name, "control": control, "relation": "same-required-state"})
        for name, label, payload in outcomes:
            after = {path: payload}
            if label != "INCONCLUSIVE":
                after["proof.txt"] = b"synthetic handoff evidence"
            cases.append(HandoffCase(name, label, declaration, {path: b"prior state"}, after))
    return cases, mutants, alternatives
