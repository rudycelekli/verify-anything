"""Freeze, observe and score a reviewer-held local evaluation without releasing its labels."""

import argparse
from datetime import datetime, timedelta
from fcntl import LOCK_EX, LOCK_NB, flock
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

from verify_anything import Contract, EvidenceStore, verify
from verify_anything.common import digest, fields, read_json, sha256, token

from .reviewer_equivalence import evaluate_equivalence, load_equivalence
from .reviewer_manifest import (
    COUNT_GATES, CUSTOM_PROFILE, FAMILIES, SCHEMA, UPPER_GATE, bind_case, case_group_conflicts,
    exclude_development, freeze, load_frozen, now, private_path, private_root, read_bytes, require,
    rules_sha256, write_document,
)
from .reviewer_mutations import evaluate_mutations, load_mutations
from .run import canonical, complete_receipt, summary

METHOD = "reviewer_replayed_verifier"
BOOTSTRAP_REPLICATES = 1_000
RATE_METRICS = {
    "maximum_false_acceptance": ("false_acceptance", "<="),
    "maximum_false_rejection": ("false_rejection", "<="),
    "minimum_conclusive_coverage": ("conclusive_coverage", ">="),
    "minimum_valid_acceptance_recall": ("valid_acceptance_recall", ">="),
    "minimum_unverifiable_abstention": ("unverifiable_abstention", ">="),
}
FIXED_GATES = {
    "zero_critical_false_acceptance": ("<=", 0),
    "zero_unverifiable_acceptance": ("<=", 0),
    "minimum_accepted_receipt_completeness": (">=", 1.0),
}
PANEL_GATES = {
    "mutation": (
        ("minimum_mutant_detection", ">=", 0.85),
        ("zero_critical_mutant_survivors", "<=", 0),
        ("all_mutation_controls_accepted", "<=", 0),
    ),
    "equivalence": (
        ("minimum_demonstrated_alternatives", ">=", 30),
        ("minimum_equivalence_families", ">=", len(FAMILIES)),
    ),
}
PANEL_GATE_SPECS = {name: (comparison, threshold) for definitions in PANEL_GATES.values()
                    for name, comparison, threshold in definitions}


def candidate_gate_specs(manifest):
    thresholds = manifest["thresholds"]
    return (
        {name: (comparison, thresholds[name]) for name, (_, comparison) in RATE_METRICS.items()}
        | {name: (">=", thresholds[name]) for name in COUNT_GATES}
        | ({UPPER_GATE: ("<=", thresholds[UPPER_GATE])} if thresholds[UPPER_GATE] is not None else {})
        | FIXED_GATES
    )


def _load_panels(root, manifest, manifest_sha, mutation, equivalence):
    panels, pins = {}, {}
    for name, loader, (path, pin) in (
        ("mutation", load_mutations, mutation),
        ("equivalence", load_equivalence, equivalence),
    ):
        require((path is None) == (pin is None), f"a {name} plan and its SHA-256 are both required")
        if path is not None:
            panels[name] = loader(root, path, pin, manifest, manifest_sha)
            pins[name] = pin
    return panels, pins


def _assert_receipt_binding(result: dict, case: dict) -> None:
    require(result["contract"]["sha256"] == case["contract"]["sha256"], "receipt contract digest differs")
    require(
        (result["contract"]["family"], result["contract"]["risk"]) == (case["family"], case["risk"]),
        "receipt family or risk differs",
    )
    require(
        result["snapshots"] == {phase: case[phase]["sha256"] for phase in ("before", "after")},
        "receipt snapshots differ from frozen digests",
    )


def _prepare_cases(root, manifest):
    cases = []
    protected = manifest["classification"] == "reviewer-held"
    # Complete preflight before creating any run artifacts.
    for case in manifest["cases"]:
        contract, paths, _ = bind_case(root, case, frozen=True)
        if protected:
            exclude_development(case, contract)
        cases.append((case, contract, paths))
    return cases


def _record_case(store, case, contract, paths):
    result = verify(contract, before=paths["before"], after=paths["after"])
    _assert_receipt_binding(result.to_dict(), case)
    return store.write(result)


def _publish_document(destination, document):
    with TemporaryDirectory(prefix=".review-publish-", dir=destination.parent) as temporary:
        staged = Path(temporary) / "document.json"
        address = write_document(staged, document)
        os.link(staged, destination)
    directory = os.open(destination.parent, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(directory)
    finally:
        os.close(directory)
    return address


def _case_input(contract_sha, snapshots):
    return contract_sha, snapshots["before"], snapshots["after"]


def _recover_receipts(store, manifest, started_at):
    cases = {
        _case_input(case["contract"]["sha256"], {phase: case[phase]["sha256"] for phase in ("before", "after")}): case
        for case in manifest["cases"]
    }
    recovered, executions = {}, set()
    for path in sorted(store.path.iterdir()):
        if path.name in ("_revocations", ".review-run.json") or path.name.startswith((".staging-", ".review-publish-")):
            continue
        require(digest(path.name), "unexpected resource in reviewer evidence store")
        bundle = store.read(path.name)
        result = bundle["result"]
        key = _case_input(result["contract"]["sha256"], result["snapshots"])
        case = cases.get(key)
        require(case is not None and case["id"] not in recovered, "unexpected or repeated frozen case receipt")
        _check_receipt(bundle, case, manifest, started_at, executions)
        store.replay(path.name)
        recovered[case["id"]] = path.name
    return recovered


def run_cases(
    root: Path, manifest_path: str, manifest_sha: str, evidence_path: str, index_path: str, *,
    mutation_plan=None, mutation_plan_sha=None, equivalence_plan=None, equivalence_plan_sha=None, resume=False,
) -> str:
    manifest = load_frozen(root, manifest_path, manifest_sha)
    _, pins = _load_panels(root, manifest, manifest_sha, (mutation_plan, mutation_plan_sha),
                           (equivalence_plan, equivalence_plan_sha))
    destination = private_path(root, index_path)
    store_path = private_path(root, evidence_path)
    require(resume or not destination.exists(), "receipt index must use a new file")
    require(not destination.is_relative_to(store_path), "receipt index must be separate from its evidence store")
    cases = _prepare_cases(root, manifest)
    index = {
        "schema_version": SCHEMA, "manifest_sha256": manifest_sha,
    }
    if "wheel" in manifest:
        index["wheel_sha256"] = manifest["wheel"]["sha256"]
    if pins:
        index["panel_sha256"] = pins
    identity = index | {"index": index_path, "runner_sha256": sha256(Path(__file__).read_bytes())}
    if not resume:
        store_path.mkdir(mode=0o700)
    private_root(store_path)
    lock = os.open(store_path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        try:
            flock(lock, LOCK_EX | LOCK_NB)
        except BlockingIOError:
            require(False, "reviewer evidence store is already in use")
        marker = private_path(store_path, ".review-run.json")
        store = EvidenceStore(store_path)
        if resume:
            record = read_json(read_bytes(marker, single_link=False))
            fields(record, ("identity", "started_at"))
            require(record["identity"] == identity, "reviewer run identity differs from this evidence store")
            require(type(record["started_at"]) is str, "invalid reviewer run start time")
            started = datetime.fromisoformat(record["started_at"])
            require(started.utcoffset() == timedelta(0), "invalid reviewer run start time")
            require(started >= datetime.fromisoformat(manifest["frozen_at"]), "reviewer run precedes the frozen plan")
            recovered = _recover_receipts(store, manifest, started)
        else:
            _publish_document(marker, {"identity": identity, "started_at": now()})
            recovered = {}
        if destination.exists():
            require(resume and len(recovered) == len(cases), "published receipt index has incomplete evidence")
        receipts = []
        for case, contract, paths in cases:
            identifier = case["id"]
            address = recovered.get(identifier) or _record_case(store, case, contract, paths)
            receipts.append({"id": identifier, "evidence_sha256": address})
        index["cases"] = receipts
        if destination.exists():
            original = read_bytes(destination, single_link=False)
            require(original == canonical(index), "published receipt index differs from recovered evidence")
            return sha256(original)
        return _publish_document(destination, index)
    finally:
        os.close(lock)


def _load_index(root: Path, path: str, expected_sha: str, manifest_sha: str, manifest: dict, *,
                panel_pins=None) -> tuple[dict[str, str], dict]:
    require(bool(digest(expected_sha)), "expected receipt-index SHA-256 must be provided")
    raw = read_bytes(private_path(root, path), single_link=False)
    require(sha256(raw) == expected_sha, "receipt index digest mismatch")
    index = read_json(raw)
    require(canonical(index) == raw, "receipt index uses an unexpected encoding")
    optional = ("panel_sha256",) + (("wheel_sha256",) if "wheel" in manifest else ())
    fields(index, ("schema_version", "manifest_sha256", "cases"), optional)
    require(type(index["schema_version"]) is int and index["schema_version"] == SCHEMA, "bad receipt schema")
    require(index["manifest_sha256"] == manifest_sha, "receipt index refers to a different manifest")
    require(index.get("wheel_sha256") == manifest.get("wheel", {}).get("sha256"),
            "receipt index wheel identity differs from frozen manifest")
    recorded = index.get("panel_sha256", {})
    fields(recorded, (), tuple(PANEL_GATES))
    require(all(digest(pin) for pin in recorded.values()), "invalid evaluation panel pin")
    if panel_pins is not None and (recorded or manifest["classification"] == "reviewer-held"):
        require(panel_pins == recorded, "evaluation panels differ from those recorded before execution")
    require(type(index["cases"]) is list, "receipt index cases must be a list")
    result: dict[str, str] = {}
    used_evidence: set[str] = set()
    for reference in index["cases"]:
        fields(reference, ("id", "evidence_sha256"))
        name, address = reference["id"], reference["evidence_sha256"]
        require(token(name) and digest(address), "invalid receipt index entry")
        require(name not in result, "duplicate case receipt")
        require(address not in used_evidence, "duplicated evidence receipt")
        result[name] = address
        used_evidence.add(address)
    require(result.keys() == {case["id"] for case in manifest["cases"]},
            "receipt index case set differs from frozen manifest")
    return result, recorded


def _check_receipt(bundle, case, manifest, earliest, execution_ids):
    original = bundle["result"]
    _assert_receipt_binding(original, case)
    declaration = bundle["contract"]
    require(rules_sha256(declaration) == case["contract"]["rules_sha256"], "receipt rules digest differs")
    if manifest["classification"] == "reviewer-held":
        exclude_development(case, Contract.from_dict(declaration))
    require(original["provenance"]["engine"] == manifest["engine_version"],
            "receipt engine version differs from frozen manifest")
    started = datetime.fromisoformat(original["started_at"])
    finished = datetime.fromisoformat(original["finished_at"])
    require(earliest <= started <= finished, "receipt timestamps precede freeze or run start or violate run ordering")
    require(original["execution_id"] not in execution_ids, "duplicate execution identity")
    execution_ids.add(original["execution_id"])
    return original


def _replay_rows(manifest: dict, index: dict, store: EvidenceStore) -> tuple[list[dict], dict]:
    rows, environments = [], {}
    frozen_at = datetime.fromisoformat(manifest["frozen_at"])
    execution_ids: set[str] = set()
    for case in manifest["cases"]:
        address = index[case["id"]]
        original = _check_receipt(store.read(address), case, manifest, frozen_at, execution_ids)
        replayed = store.replay(address)  # Recomputes built-ins and consults the evidence revocation ledger.
        environment = original["environment"]
        verdict = replayed.verdict.value
        environments[original["environment_sha256"]] = environment
        row = {
            "id": case["id"], "group": case["group"], "template": case["group"],
            "family": case["family"], "risk": case["risk"],
            "expected": case["expected"], "evidence_sha256": address,
            "execution_id": original["execution_id"],
            "environment_sha256": original["environment_sha256"],
            "methods": {METHOD: {"verdict": verdict, "elapsed_ns": original["timing_ns"]["total"]}},
        }
        if verdict == "ACCEPTED":
            row["acceptance_receipt_complete"] = complete_receipt(original, case["contract"]["sha256"]) and all(
                environment.get(name)
                for name in ("engine", "python", "implementation", "system", "system_release", "machine")
            )
        rows.append(row)
    return rows, environments


def _require_unrevoked_receipts(store, addresses):
    require(store.path.is_dir(), "evidence store is missing before the final revocation check")
    for address in addresses:
        require(store.revocation(address) is None, "evidence run has been revoked")
    require(store.path.is_dir(), "evidence store is missing after the final revocation check")


def _gate(value, comparison: str, threshold, *, observations=None, detail=None) -> dict:
    passed = False
    if value is not None:
        passed = value >= threshold if comparison == ">=" else value <= threshold
    return {
        "status": "NOT_EVALUABLE" if value is None else "PASS" if passed else "FAIL",
        "value": value, "comparison": comparison, "threshold": threshold,
        "observations": observations, "detail": detail,
    }


def invalid_independence(manifest):
    invalid = [case for case in manifest["cases"] if case["expected"] == "REJECTED"]
    groups = {case["group"].casefold() for case in invalid}
    conflicts = case_group_conflicts(invalid)
    eligible = manifest["independence"] == "independent-cases" and len(groups) == len(invalid) and not conflicts
    return eligible, conflicts


def _thresholds_report(manifest: dict, matrix: dict, rows: list[dict]) -> dict:
    definitions = candidate_gate_specs(manifest)
    rates = matrix["rates"]
    gates = {
        name: _gate(rates[metric]["rate"], *definitions[name], observations=rates[metric]["observations"])
        for name, (metric, _) in RATE_METRICS.items()
    }
    invalid = [row for row in rows if row["expected"] == "REJECTED"]
    critical_invalid = sum(row["risk"] == "critical" for row in invalid)
    counts = {
        "minimum_known_invalid": len(invalid),
        "minimum_known_valid": rates["false_rejection"]["observations"],
        "minimum_unverifiable": rates["unverifiable_abstention"]["observations"],
        "minimum_critical_invalid": critical_invalid,
    }
    gates.update({
        name: _gate(count, *definitions[name], observations=count) for name, count in counts.items()
    })
    gates["zero_critical_false_acceptance"] = _gate(
        matrix["critical_invalid_accepted"] if critical_invalid else None,
        *definitions["zero_critical_false_acceptance"], observations=critical_invalid,
    )
    unknown = counts["minimum_unverifiable"]
    gates["zero_unverifiable_acceptance"] = _gate(
        matrix["unverifiable_accepted"] if unknown else None,
        *definitions["zero_unverifiable_acceptance"], observations=unknown,
    )
    if UPPER_GATE in definitions:
        eligible, shared_inputs = invalid_independence(manifest)
        diagnostic = rates["false_acceptance"]["exact_binomial_if_cases_were_independent"]
        value = diagnostic["upper_one_sided_95"] if eligible and diagnostic else None
        gates[UPPER_GATE] = _gate(
            value, *definitions[UPPER_GATE], observations=len(invalid),
            detail="Requires independently sampled invalid cases, distinct groups and no shared pinned input identities",
        ) | {"observed_group_conflicts": shared_inputs}
    return gates


def build_score(
    root: Path, *, manifest: dict, manifest_sha: str, evidence_path: str, index_path: str, index_sha: str,
    mutation_plan=None, mutation_plan_sha=None, equivalence_plan=None, equivalence_plan_sha=None, scored_at=None,
) -> dict:
    panels, pins = _load_panels(root, manifest, manifest_sha, (mutation_plan, mutation_plan_sha),
                                (equivalence_plan, equivalence_plan_sha))
    index, _ = _load_index(root, index_path, index_sha, manifest_sha, manifest, panel_pins=pins)
    store = EvidenceStore(private_path(root, evidence_path))
    rows, environments = _replay_rows(manifest, index, store)

    def describe(records):
        return summary(records, METHOD, bootstrap=BOOTSTRAP_REPLICATES, diagnostics=True)

    matrix = describe(rows)
    gates = _thresholds_report(manifest, matrix, rows)
    accepted = [row for row in rows if row["methods"][METHOD]["verdict"] == "ACCEPTED"]
    incomplete = [row["id"] for row in accepted if not row["acceptance_receipt_complete"]]
    complete = len(accepted) - len(incomplete)
    gates["minimum_accepted_receipt_completeness"] = _gate(
        complete / len(accepted) if accepted else None,
        *FIXED_GATES["minimum_accepted_receipt_completeness"], observations=len(accepted),
    )
    if manifest["classification"] == "reviewer-held":
        for panel, specifications in PANEL_GATES.items():
            if panel not in panels:
                for name, comparison, threshold in specifications:
                    gates[name] = _gate(None, comparison, threshold, observations=0,
                                        detail=f"No {panel} panel was recorded before execution")
    mutations = evaluate_mutations(panels["mutation"], mutation_plan_sha, rows, METHOD) if "mutation" in panels else None
    if mutations:
        total = mutations["total"]
        critical_total = mutations["critical_total"]
        gates["minimum_mutant_detection"] = _gate(
            mutations["killed"] / total, *PANEL_GATE_SPECS["minimum_mutant_detection"], observations=total,
        )
        gates["zero_critical_mutant_survivors"] = _gate(
            len(mutations["critical_survivors"]) if critical_total else None,
            *PANEL_GATE_SPECS["zero_critical_mutant_survivors"], observations=critical_total,
        )
        gates["all_mutation_controls_accepted"] = _gate(
            len(mutations["control_failures"]), *PANEL_GATE_SPECS["all_mutation_controls_accepted"],
            observations=mutations["control_count"],
        )
    equivalence = (
        evaluate_equivalence(panels["equivalence"], equivalence_plan_sha, rows, METHOD)
        if "equivalence" in panels else None
    )
    if equivalence:
        gates["minimum_demonstrated_alternatives"] = _gate(
            equivalence["demonstrated"], *PANEL_GATE_SPECS["minimum_demonstrated_alternatives"],
            observations=equivalence["total"],
        )
        gates["minimum_equivalence_families"] = _gate(
            equivalence["families_demonstrated"], *PANEL_GATE_SPECS["minimum_equivalence_families"],
            observations=equivalence["total"],
        )
    report = {
        "schema_version": SCHEMA, "manifest_sha256": manifest_sha, "receipt_index_sha256": index_sha,
        "suite_id": manifest["suite_id"], "suite_version": manifest["suite_version"],
        "classification": manifest["classification"], "reviewer": manifest["reviewer"],
        "acceptance_profile": manifest.get("acceptance_profile", CUSTOM_PROFILE),
        "engine_version": manifest["engine_version"], "frozen_at": manifest["frozen_at"],
        "scored_at": now() if scored_at is None else scored_at,
        "evidence_environments": environments, "case_count": len(rows),
        "aggregate": matrix, "gates": gates,
        "accepted_receipt_completeness": {
            "accepted": len(accepted), "complete": complete, "incomplete_case_ids": incomplete,
        },
        "by_family": {
            family: describe([row for row in rows if row["family"] == family])
            for family in sorted({row["family"] for row in rows})
        },
        "by_risk": {
            risk: describe([row for row in rows if row["risk"] == risk])
            for risk in sorted({row["risk"] for row in rows})
        },
        "thresholds_met": all(gate["status"] == "PASS" for gate in gates.values()),
        "release_qualified": False,
        "limitations": [
            "Private labels, provenance and statistical independence remain reviewer attestations",
            "Cluster intervals are descriptive; exact intervals assume independent sampling",
            "Intake and replay cover this frozen case set and built-in data checks",
            "Independent sign-off and all remaining release gates require review outside this report",
        ],
        "observations": rows,
    }
    if manifest["classification"] == "reviewer-held" or pins:
        report["preregistered_panel_sha256"] = pins
    if "wheel" in manifest:
        report["wheel_sha256"] = manifest["wheel"]["sha256"]
    if mutations:
        report["mutations"] = mutations
    if equivalence:
        report["equivalence"] = equivalence
    _require_unrevoked_receipts(store, index.values())
    return report


def score(
    root: Path, manifest_path: str, manifest_sha: str, evidence_path: str,
    index_path: str, index_sha: str, report_path: str, *, mutation_plan=None, mutation_plan_sha=None,
    equivalence_plan=None, equivalence_plan_sha=None,
) -> dict:
    manifest = load_frozen(root, manifest_path, manifest_sha)
    output = private_path(root, report_path)
    require(not output.exists(), "review report must use a new file")
    report = build_score(root, manifest=manifest, manifest_sha=manifest_sha, evidence_path=evidence_path,
                         index_path=index_path, index_sha=index_sha, mutation_plan=mutation_plan,
                         mutation_plan_sha=mutation_plan_sha, equivalence_plan=equivalence_plan,
                         equivalence_plan_sha=equivalence_plan_sha)
    return {
        "report_sha256": write_document(output, report),
        "thresholds_met": report["thresholds_met"], "release_qualified": False,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", required=True, type=Path, help="private directory owned by the reviewer")
    commands = parser.add_subparsers(dest="action", required=True)
    freeze_parser = commands.add_parser("freeze", help="validate and bind a reviewer-authored draft")
    freeze_parser.add_argument("--draft", required=True)
    freeze_parser.add_argument("--out", required=True)
    for action in ("run", "score"):
        command = commands.add_parser(action)
        command.add_argument("--manifest", required=True)
        command.add_argument("--manifest-sha256", required=True)
        command.add_argument("--evidence", required=True)
        command.add_argument("--index", required=True)
        command.add_argument("--mutation-plan")
        command.add_argument("--mutation-plan-sha256")
        command.add_argument("--equivalence-plan")
        command.add_argument("--equivalence-plan-sha256")
        if action == "score":
            command.add_argument("--index-sha256", required=True)
            command.add_argument("--out", required=True)
        else:
            command.add_argument("--resume", action="store_true", help="recover committed receipts from this run's store")
    args = parser.parse_args()
    try:
        root = private_root(args.root)
        if args.action == "freeze":
            print(f"manifest_sha256={freeze(root, args.draft, args.out)}")
            return 0
        common = (root, args.manifest, args.manifest_sha256, args.evidence, args.index)
        panel_options = dict(mutation_plan=args.mutation_plan, mutation_plan_sha=args.mutation_plan_sha256,
                             equivalence_plan=args.equivalence_plan, equivalence_plan_sha=args.equivalence_plan_sha256)
        if args.action == "run":
            print(f"receipt_index_sha256={run_cases(*common, **panel_options, resume=args.resume)}")
            return 0
        outcome = score(*common, args.index_sha256, args.out, **panel_options)
        sys.stdout.write(canonical(outcome).decode())
        return 0 if outcome["thresholds_met"] else 1
    except (OSError, ValueError) as exc:
        print(f"reviewer: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
