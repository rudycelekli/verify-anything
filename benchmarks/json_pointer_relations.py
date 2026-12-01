"""Check JSON Pointer verdict relations on deterministic public fixtures."""

import argparse
from collections import Counter
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from verify_anything import Contract, __version__, verify
from verify_anything.common import sha256

from .corpus import PROOF, PROOF_PATH
from .run import attempt, canonical, write_tree


TARGET = "response.json"
POINTERS = (
    ("object", "/service/tier", "service", False),
    ("array", "/services/0/tier", "services", True),
    ("slash", "/profiles~1current/tier", "profiles/current", False),
    ("tilde", "/profiles~0current/tier", "profiles~current", False),
)


def fixtures():
    for family, pointer, key, array in POINTERS:
        for sample in range(8):
            value = f"révision-{sample}"

            def encode(selected, *, noise=0, formatted=False):
                nested = [selected] if array else selected
                document = {"tracking": {"sequence": noise, "decoy": value}, key: nested}
                return json.dumps(document, ensure_ascii=formatted, sort_keys=formatted,
                                  indent=4 if formatted else None).encode("utf-8")

            contract = {
                "schema_version": 1, "id": f"pointer-relation-{family}-{sample}", "version": "1",
                "family": "software", "risk": "low", "allowed_changes": [TARGET, PROOF_PATH],
                "evidence": {"required_paths": [PROOF_PATH]},
                "checks": [{"id": "selected-tier", "type": "json_pointer_equal", "mandatory": True,
                            "params": {"path": TARGET, "pointer": pointer, "expected": value}}],
            }
            selected = {"tier": value}
            baseline = encode(selected)
            changes = (
                ("baseline", baseline, True, "ACCEPTED"),
                ("reformat-and-reorder", encode(selected, formatted=True), True, "ACCEPTED"),
                ("change-unrelated-field", encode(selected, noise=sample + 1), True, "ACCEPTED"),
                ("change-selected-field", encode({"tier": "incorrect"}), True, "REJECTED"),
                ("remove-selected-field", encode({}), True, "REJECTED"),
                ("remove-required-evidence", baseline, False, "INCONCLUSIVE"),
            )
            yield contract, changes


def fixture_files(payload, proof):
    return {TARGET: payload, **({PROOF_PATH: PROOF} if proof else {})}


def evaluate(manifest_path, report_path):
    groups = list(fixtures())
    manifest = canonical([
        {"contract": contract, "before_sha256": {}, "cases": [
            {"transformation": name, "expected": verdict,
             "after_sha256": {path: sha256(data) for path, data in fixture_files(payload, proof).items()}}
            for name, payload, proof, verdict in variants
        ]} for contract, variants in groups
    ])
    with manifest_path.open("xb") as destination:
        destination.write(manifest)
    observations = []
    with TemporaryDirectory(prefix="verify-pointer-relations-") as scratch:
        root = Path(scratch)
        before = root / "before"
        before.mkdir()
        for document, variants in groups:
            contract = Contract.from_dict(document)
            case_root = root / document["id"]
            case_root.mkdir()
            for name, payload, proof, expected in variants:
                case_id = f"{document['id']}/{name}"
                after = case_root / name
                write_tree(after, fixture_files(payload, proof))
                result = attempt(lambda: verify(contract, before=before, after=after).verdict.value)
                observations.append({"case_id": case_id, "transformation": name, "expected": expected, **result})
    outcomes = Counter(row["transformation"] for row in observations if row["verdict"] == row["expected"])
    report = {
        "scope": "public authored JSON Pointer regression fixtures", "version": __version__,
        "manifest_sha256": sha256(manifest), "groups": len(groups), "cases": len(observations),
        "matched": outcomes.total(), "matched_by_transformation": dict(outcomes), "observations": observations,
    }
    with report_path.open("xb") as destination:
        destination.write(canonical(report) + b"\n")
    return report["matched"] == report["cases"]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    return 0 if evaluate(args.manifest, args.out) else 1


if __name__ == "__main__":
    raise SystemExit(main())
