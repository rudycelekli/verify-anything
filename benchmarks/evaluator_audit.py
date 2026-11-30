"""Controlled counterfactuals for the evaluator on harmless local fixtures."""

from collections.abc import Callable
from dataclasses import dataclass, replace
import csv
import io
from unittest.mock import patch

from .corpus import Case, PROOF_PATH, manifest


def ignore_policy(policy: str):
    from verify_anything import engine
    from verify_anything.checks import CheckStatus

    original = engine._policy_result

    def evaluate(name, status, code):
        if name == policy:
            return original(name, CheckStatus.PASS, "audit_counterfactual")
        return original(name, status, code)

    return patch.object(engine, "_policy_result", evaluate)


def coerce_json_boolean():
    from verify_anything import checks

    original = checks._equivalent

    def evaluate(actual, expected, tolerance, depth=0):
        if {type(actual), type(expected)} == {bool, int}:
            return actual == expected
        return original(actual, expected, tolerance, depth)

    return patch.object(checks, "_equivalent", evaluate)


def coalesce_identical_csv_rows():
    from verify_anything import checks
    from verify_anything.checks import CheckOutcome, CheckStatus

    original = checks._BUILTINS["csv_records"]

    def evaluate(context, params):
        outcome = original.evaluate(context, params)
        if outcome.code != "unexpected_csv_record":
            return outcome
        expected = {row[params["key"]]: row for row in params["expected"]}
        payload = context.after.read(params["path"])
        rows = list(csv.DictReader(io.StringIO(payload.decode("utf-8"), newline=""), strict=True))
        if all(expected.get(row[params["key"]]) == row for row in rows):
            keys = {row[params["key"]] for row in rows}
            if keys == expected.keys() and len(rows) > len(keys):
                return CheckOutcome(CheckStatus.PASS, "audit_counterfactual")
        return outcome

    replacement = replace(original, version="audit-coalesce-identical-rows", evaluate=evaluate)
    return patch.dict(checks._BUILTINS, {"csv_records": replacement})


def drop_freshness_requirement():
    from verify_anything import checks
    from verify_anything.checks import CheckOutcome, CheckStatus

    original = checks._BUILTINS["changed"]
    replacement = replace(
        original, version="audit-omit-freshness",
        evaluate=lambda context, params: CheckOutcome(CheckStatus.PASS, "audit_counterfactual"),
    )
    return patch.dict(checks._BUILTINS, {"changed": replacement})


@dataclass(frozen=True)
class Intervention:
    name: str
    change: str
    cases: tuple[Case, ...]
    patcher: Callable


def interventions(cases: list[Case]) -> tuple[Intervention, ...]:
    def selected(template, outcomes):
        return tuple(case for case in cases if case.template == template and case.kind in outcomes)

    missing_receipt = {case.contract["id"] for case in cases if case.kind == "unverifiable"}
    proof_cases = tuple(
        case for case in cases
        if case.contract["id"] in missing_receipt and case.kind in ("valid", "unverifiable")
    )
    fresh_cases = selected("promoted-pointer", ("valid",))
    stale_cases = tuple(
        replace(
            case,
            id=case.id.replace("/valid", "/stale-matching-bytes"),
            kind="stale-matching-bytes",
            expected="REJECTED",
            before={path: data for path, data in case.after.items() if path != PROOF_PATH},
        )
        for case in fresh_cases
    )
    return (
        Intervention(
            "ignore-allowed-change-policy", "Treat the mandatory allowed-change result as passing",
            selected("scoped-marker", ("valid", "invalid")),
            lambda: ignore_policy("@allowed_changes"),
        ),
        Intervention(
            "weaken-json-type-equality", "Allow a JSON boolean to equal an integer",
            selected("inventory-histogram", ("valid", "invalid")), coerce_json_boolean,
        ),
        Intervention(
            "weaken-csv-record-uniqueness", "Treat identical records with duplicate keys as one row",
            selected("reconciled-records", ("valid", "invalid", "alternative")),
            coalesce_identical_csv_rows,
        ),
        Intervention(
            "ignore-required-evidence", "Treat the mandatory evidence-presence result as passing",
            proof_cases, lambda: ignore_policy("@required_evidence"),
        ),
        Intervention(
            "skip-freshness-comparison", "Treat unchanged target bytes as a passed freshness check",
            (*fresh_cases, *stale_cases), drop_freshness_requirement,
        ),
    )


def witness_manifest(groups: tuple[Intervention, ...]) -> list[dict]:
    return [
        {
            "operator": group.name, "mutation": group.change,
            "expected_mutant_verdict": "ACCEPTED", "cases": manifest(list(group.cases)),
        }
        for group in groups
    ]


def audit_evaluator(groups: tuple[Intervention, ...], stage, run) -> dict:
    """Observe original and mutated verdicts against identical staged states."""
    results = []
    for group in groups:
        staged = {case.id: stage(case) for case in group.cases}
        originals = {case.id: run(*staged[case.id]) for case in group.cases}
        with group.patcher():
            mutated = {case.id: run(*staged[case.id]) for case in group.cases}
        observations = []
        for case in group.cases:
            baseline = originals[case.id]
            mutant = mutated[case.id]
            witness = case.expected != "ACCEPTED"
            observations.append({
                "case_id": case.id, "role": "witness" if witness else "valid_control",
                "label": case.expected, "original": baseline, "mutated": mutant,
                "matched_counterfactual": baseline["verdict"] == case.expected
                and mutant["verdict"] == "ACCEPTED",
            })
        witness_count = sum(row["role"] == "witness" for row in observations)
        exposed = sum(
            row["role"] == "witness" and row["matched_counterfactual"] for row in observations
        )
        results.append({
            "operator": group.name, "mutation": group.change,
            "witnesses": witness_count, "exposed_witnesses": exposed,
            "valid_controls": len(observations) - witness_count,
            "qualified_on_selected_fixtures": witness_count > 0 and all(
                row["matched_counterfactual"] for row in observations
            ),
            "observations": observations,
        })
    return {
        "scope": "targeted synthetic evaluator interventions",
        "operators": len(results),
        "operators_exposed": sum(
            result["qualified_on_selected_fixtures"] for result in results
        ),
        "results": results,
    }
