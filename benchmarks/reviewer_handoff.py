"""Produce and score the synthetic reviewer handoff from a pinned installed wheel."""

import argparse
from pathlib import Path
from shutil import copyfile, copytree
import sys
from tempfile import TemporaryDirectory
from unittest.mock import patch

from verify_anything import EvidenceStore, VerifyAnythingError
from verify_anything.common import read_json, sha256

from .protected_comparison import BASELINES, prepare_plan
from .reviewer import run_cases, score
from .reviewer_handoff_cases import handoff_panels
from .reviewer_manifest import freeze, load_frozen, private_root, require, verify_installed_wheel, write_bytes, write_document
from .reviewer_preflight import build_preflight
from .reviewer_repeatability import PANEL_SIZE
from .run import canonical, write_tree


def _late_withdrawal_control(root, manifest_sha, index_sha, panels):
    first, later, *_ = read_json((root / "primary.json").read_bytes())["cases"]
    original_replay = EvidenceStore.replay
    outcome = {"schema_version": 1, "classification": "synthetic-validation", "receipt_index_sha256": index_sha}
    with TemporaryDirectory(prefix=".late-withdrawal-", dir=root) as temp:
        work = Path(temp)
        store_path = work / "evidence"
        copytree(root / "primary-evidence", store_path)

        def replay_and_withdraw(store, address):
            result = original_replay(store, address)
            if address == later["evidence_sha256"]:
                store.revoke(first["evidence_sha256"], "synthetic withdrawal after an earlier replay")
            return result

        destination = work / "uncertain-score.json"
        with patch.object(EvidenceStore, "replay", replay_and_withdraw):
            try:
                score(root, "manifest.json", manifest_sha, store_path.relative_to(root).as_posix(),
                      "primary.json", index_sha, destination.relative_to(root).as_posix(), **panels)
            except VerifyAnythingError as error:
                require(str(error) == "evidence run has been revoked", "late withdrawal failed for another reason")
                require(not destination.exists(), "a score was published for a withdrawn receipt")
                outcome.update({"withdrawal_detected": True, "score_created": False})
            else:
                require(False, "late withdrawal was missed")
    write_document(root / "late-withdrawal-control.json", outcome)


def _preflight(root, cases, manifest_sha, mutation_sha, equivalence_sha):
    def pinned(path, document):
        return path, write_document(root / path, document)

    header = {"schema_version": 1, "manifest_sha256": manifest_sha}
    protected = [{"id": case["id"], "split": "protected"} |
                 dict.fromkeys(("repository", "template", "rule"), case["group"]) for case in cases]
    other = [{"id": f"origin-{split}", "split": split} |
             dict.fromkeys(("repository", "template", "rule"), f"origin-{split}") for split in ("development", "regression")]
    method_pins = {name: {"implementation_sha256": sha256(name.encode()), "protocol_sha256": sha256(b"synthetic")}
                   for name in BASELINES}
    write_document(root / "preflight-methods.json", method_pins)
    manifest = load_frozen(root, "manifest.json", manifest_sha)
    comparison = prepare_plan(root, manifest, manifest_sha, "preflight-methods.json", "preflight-comparison.json")
    basis = b"Synthetic accounting basis for preflight validation."
    write_bytes(root / "preflight-accounting.md", basis)
    refs = {
        "lineage": pinned("preflight-lineage.json", header | {"cases": [*other, *protected]}),
        "mutation": ("mutation.json", mutation_sha),
        "equivalence": ("equivalence.json", equivalence_sha),
        "comparison": ("preflight-comparison.json", comparison),
        "repeatability": pinned("preflight-repeatability.json", header | {"case_ids": [case["id"] for case in cases[:PANEL_SIZE]]}),
        "cost": pinned("preflight-cost.json", header | {"case_ids": [cases[0]["id"]], "currency": "USD",
                                                       "accounting_basis_sha256": sha256(basis)}),
    }
    report = build_preflight(root, manifest_path="manifest.json", manifest_sha=manifest_sha,
                             refs=refs, accounting_basis="preflight-accounting.md")
    require(report["preflight_passed"], f"synthetic reviewer preflight blocked: {report['blockers']}")
    incomplete = build_preflight(root, manifest_path="manifest.json", manifest_sha=manifest_sha,
                                 refs={role: pin for role, pin in refs.items() if role != "comparison"},
                                 accounting_basis="preflight-accounting.md")
    require(not incomplete["preflight_passed"] and incomplete["blockers"] == ["missing_comparison"],
            "preflight did not identify the missing comparison plan")
    equivalence = read_json((root / "equivalence.json").read_bytes())
    smaller = pinned("preflight-small-equivalence.json", equivalence | {"pairs": equivalence["pairs"][:1]})
    underpowered = build_preflight(root, manifest_path="manifest.json", manifest_sha=manifest_sha,
                                   refs=refs | {"equivalence": smaller}, accounting_basis="preflight-accounting.md")
    require(not underpowered["preflight_passed"] and underpowered["blockers"] == [
        "too_few_valid_alternatives_planned", "too_few_equivalence_families_planned",
    ], "preflight did not identify insufficient valid-alternative coverage")
    require(not (root / "primary-evidence").exists(), "preflight was checked after evidence creation")
    write_document(root / "preflight-report.json", report)
    write_document(root / "preflight-controls.json", {
        "manifest_sha256": manifest_sha,
        "missing_comparison": incomplete["blockers"],
        "underpowered_equivalence": underpowered["blockers"],
        "evidence_created_before_preflight": False,
    })


def qualify(wheel: Path, wheel_sha: str, output: Path) -> dict:
    output.mkdir(mode=0o700)
    root = private_root(output)
    copyfile(wheel, root / wheel.name)
    wheel_pin = {"path": wheel.name, "sha256": wheel_sha}
    verify_installed_wheel(root, wheel_pin)

    fixtures, mutants, alternatives = handoff_panels()
    cases = []
    for fixture in fixtures:
        folder = root / "inputs" / fixture.id
        folder.mkdir(parents=True)
        contract = folder / "contract.json"
        write_document(contract, fixture.contract)
        write_tree(folder / "before", fixture.before)
        write_tree(folder / "after", fixture.after)
        family = fixture.contract["family"]
        cases.append({
            "id": fixture.id, "group": family, "family": family,
            "risk": fixture.contract["risk"], "expected": fixture.expected,
            "contract": contract.relative_to(root).as_posix(),
            "before": (folder / "before").relative_to(root).as_posix(),
            "after": (folder / "after").relative_to(root).as_posix(),
        })
    write_document(root / "draft.json", {
        "schema_version": 1, "suite_id": "synthetic-example", "suite_version": "1",
        "reviewer": "synthetic-test", "classification": "synthetic-validation",
        "independence": "clustered", "wheel": wheel_pin, "cases": cases,
        "thresholds": {
            "maximum_false_acceptance": 0.02, "maximum_false_rejection": 0.10,
            "minimum_conclusive_coverage": 0.85, "minimum_valid_acceptance_recall": 0.85,
            "minimum_unverifiable_abstention": 0.95, "maximum_false_acceptance_upper95": None,
            "minimum_known_invalid": 1, "minimum_known_valid": 1,
            "minimum_unverifiable": 1, "minimum_critical_invalid": 1,
        },
    })
    manifest_sha = freeze(root, "draft.json", "manifest.json")
    header = {"schema_version": 1, "manifest_sha256": manifest_sha, "adjudicator": "synthetic-handoff"}
    mutation_sha = write_document(root / "mutation.json", header | {"pairs": mutants})
    equivalence_sha = write_document(root / "equivalence.json", header | {"pairs": alternatives})
    _preflight(root, cases, manifest_sha, mutation_sha, equivalence_sha)
    panels = dict(mutation_plan="mutation.json", mutation_plan_sha=mutation_sha,
                  equivalence_plan="equivalence.json", equivalence_plan_sha=equivalence_sha)
    index_sha = run_cases(root, "manifest.json", manifest_sha, "primary-evidence", "primary.json", **panels)
    result = score(root, "manifest.json", manifest_sha, "primary-evidence", "primary.json", index_sha,
                   "primary-score.json", **panels)
    _late_withdrawal_control(root, manifest_sha, index_sha, panels)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--wheel", type=Path, required=True)
    parser.add_argument("--wheel-sha256", required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    try:
        require(args.wheel.suffix == ".whl", "expected a .whl file")
        outcome = qualify(args.wheel, args.wheel_sha256, args.out)
        sys.stdout.buffer.write(canonical(outcome))
        return 0 if outcome["thresholds_met"] else 1
    except (VerifyAnythingError, OSError) as error:
        print(f"reviewer handoff: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
