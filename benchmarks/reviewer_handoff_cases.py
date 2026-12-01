"""Public synthetic cases for cross-platform reviewer handoff validation."""

from dataclasses import dataclass
from itertools import islice, permutations

from .corpus import Files
from .run import canonical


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
