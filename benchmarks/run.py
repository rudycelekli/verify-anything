"""Run Verify Anything and deterministic baselines on the public development corpus."""

import argparse
from collections import Counter, defaultdict
from datetime import datetime, timezone
import json
import math
from pathlib import Path
import platform
import random
import re
import sys
import tempfile
from time import perf_counter_ns
from typing import Any

from .corpus import Case, Files, check, digest, generate_cases, manifest
from .evaluator_audit import audit_evaluator, interventions, witness_manifest


VERDICTS = ("ACCEPTED", "REJECTED", "INCONCLUSIVE", "ERROR")
METRICS = (
    "false_acceptance", "false_rejection", "conclusive_coverage",
    "valid_acceptance_recall", "unverifiable_abstention",
)
BOOTSTRAP_SEED = 64129
HEX_DIGEST = re.compile(r"[0-9a-f]{64}\Z")


def canonical(value: Any) -> bytes:
    return (json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")) + "\n").encode()


def percentile(values: list[int | float], fraction: float) -> int | float | None:
    if not values:
        return None
    return sorted(values)[max(0, math.ceil(fraction * len(values)) - 1)]


def timings(values: list[int]) -> dict[str, int | float | None]:
    return {
        "samples": len(values),
        "total_ms": round(sum(values) / 1e6, 6),
        "p50_ms": None if not values else round(percentile(values, 0.50) / 1e6, 6),
        "p95_ms": None if not values else round(percentile(values, 0.95) / 1e6, 6),
    }


def probabilities(confusion: Counter) -> dict[str, tuple[int, int]]:
    invalid = sum(confusion["REJECTED", verdict] for verdict in VERDICTS)
    valid = sum(confusion["ACCEPTED", verdict] for verdict in VERDICTS)
    unverifiable = sum(confusion["INCONCLUSIVE", verdict] for verdict in VERDICTS)
    conclusive = sum(
        confusion[label, verdict]
        for label in ("ACCEPTED", "REJECTED")
        for verdict in ("ACCEPTED", "REJECTED")
    )
    return {
        "false_acceptance": (confusion["REJECTED", "ACCEPTED"], invalid),
        "false_rejection": (confusion["ACCEPTED", "REJECTED"], valid),
        "conclusive_coverage": (conclusive, invalid + valid),
        "valid_acceptance_recall": (confusion["ACCEPTED", "ACCEPTED"], valid),
        "unverifiable_abstention": (confusion["INCONCLUSIVE", "INCONCLUSIVE"], unverifiable),
    }


def rate(successes: int, total: int) -> float | None:
    return successes / total if total else None


def binomial_cdf(successes: int, total: int, p: float) -> float:
    if successes == total or p == 0.0:
        return 1.0
    if p == 1.0:
        return 0.0
    return min(1.0, math.fsum(
        math.exp(math.log(math.comb(total, k)) + k * math.log(p) + (total - k) * math.log1p(-p))
        for k in range(successes + 1)
    ))


def cdf_root(successes: int, total: int, target: float) -> float:
    low, high = 0.0, 1.0
    for _ in range(52):
        p = (low + high) / 2
        if binomial_cdf(successes, total, p) > target:
            low = p
        else:
            high = p
    return (low + high) / 2


def binomial_diagnostic(successes: int, total: int) -> dict | None:
    if not total:
        return None
    return {
        "two_sided_95": [
            0.0 if successes == 0 else cdf_root(successes - 1, total, 0.975),
            1.0 if successes == total else cdf_root(successes, total, 0.025),
        ],
        "upper_one_sided_95": 1.0 if successes == total else cdf_root(successes, total, 0.05),
    }


def confusion_for(rows: list[dict], method: str) -> Counter:
    return Counter((row["expected"], row["methods"][method]["verdict"]) for row in rows)


def _grouped_rows(rows: list[dict]) -> list[list[dict]]:
    groups = defaultdict(list)
    for row in rows:
        groups[row["template"]].append(row)
    return [groups[name] for name in sorted(groups)]


def cluster_bootstrap(rows: list[dict], method: str, replicates: int) -> dict | None:
    groups = _grouped_rows(rows)
    if len(groups) < 2 or not replicates:
        return None
    clusters = [confusion_for(group, method) for group in groups]
    rng = random.Random(BOOTSTRAP_SEED)
    draws: dict[str, list[float]] = {metric: [] for metric in METRICS}
    for _ in range(replicates):
        confusion: Counter = Counter()
        for group in rng.choices(clusters, k=len(clusters)):
            confusion.update(group)
        for metric, counts in probabilities(confusion).items():
            estimate = rate(*counts)
            if estimate is not None:
                draws[metric].append(estimate)
    return {
        "clusters": len(clusters),
        "replicates": replicates,
        "seed": BOOTSTRAP_SEED,
        "intervals": {
            metric: [percentile(values, 0.025), percentile(values, 0.975)]
            if values else None
            for metric, values in draws.items()
        },
    }


def summary(rows: list[dict], method: str, *, bootstrap: int = 0, diagnostics: bool = False) -> dict:
    confusion = confusion_for(rows, method)
    rates = {
        metric: {"events": events, "observations": total, "rate": rate(events, total)}
        for metric, (events, total) in probabilities(confusion).items()
    }
    if diagnostics:
        for values in rates.values():
            values["exact_binomial_if_cases_were_independent"] = binomial_diagnostic(
                values["events"], values["observations"]
            )
    return {
        "confusion": {
            expected: {observed: confusion[expected, observed] for observed in VERDICTS}
            for expected in VERDICTS[:3]
        },
        "rates": rates,
        "unverifiable_accepted": confusion["INCONCLUSIVE", "ACCEPTED"],
        "critical_invalid_accepted": sum(
            row["risk"] == "critical" and row["expected"] == "REJECTED"
            and row["methods"][method]["verdict"] == "ACCEPTED"
            for row in rows
        ),
        "time": timings([row["methods"][method]["elapsed_ns"] for row in rows]),
        "cluster_bootstrap_descriptive_only": cluster_bootstrap(rows, method, bootstrap),
    }


def write_tree(root: Path, files: Files, directories: tuple[str, ...] = ()) -> None:
    root.mkdir()
    for directory in directories:
        (root / directory).mkdir(parents=True, exist_ok=True)
    for relative, data in files.items():
        path = root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        path.chmod(0o644)
    for path in root.rglob("*"):
        if path.is_dir():
            path.chmod(0o755)


def stage_case(folder: Path, case: Case) -> tuple[Case, Path, Path]:
    folder.mkdir()
    before, after = folder / "before", folder / "after"
    write_tree(before, case.before, case.directories)
    write_tree(after, case.after, case.directories)
    return case, before, after


def attempt(run) -> dict:
    start = perf_counter_ns()
    try:
        result = run()
        if isinstance(result, str):
            result = {"verdict": result}
        if result["verdict"] not in VERDICTS[:3]:
            raise ValueError(f"invalid verdict: {result['verdict']!r}")
        return {**result, "elapsed_ns": perf_counter_ns() - start}
    except Exception as exc:
        return {
            "verdict": "ERROR", "elapsed_ns": perf_counter_ns() - start,
            "error": f"{type(exc).__name__}: {exc}",
        }


def engine_run(case: Case, before: Path, after: Path, *, return_evidence: bool = False):
    from verify_anything import Contract, verify

    contract = Contract.from_dict(case.contract)
    result = verify(contract, before=before, after=after)
    structured = result.to_dict()
    if not isinstance(structured, dict) or structured.get("verdict") != result.verdict:
        raise ValueError("SDK verdict disagrees with the serialized result")
    json.dumps(structured, allow_nan=False)
    result_data = {
        "verdict": str(result.verdict),
        "timing_ns": structured["timing_ns"],
        "execution_id": structured["execution_id"],
    }
    if result.verdict == "ACCEPTED":
        result_data["acceptance_receipt_complete"] = complete_receipt(structured, contract.sha256)
    if return_evidence:
        result_data["evidence"] = structured
    return result_data


def complete_receipt(result: dict, contract_digest: str) -> bool:
    snapshots = result.get("snapshots", {})
    checks = result.get("checks", [])
    return (
        result.get("contract", {}).get("sha256") == contract_digest
        and all(
            HEX_DIGEST.fullmatch(snapshots.get(phase) or "")
            for phase in ("before", "after")
        )
        and bool(result.get("environment"))
        and bool(HEX_DIGEST.fullmatch(result.get("environment_sha256") or ""))
        and bool(result.get("provenance"))
        and bool(result.get("started_at"))
        and bool(result.get("finished_at"))
        and bool(checks)
        and any(check.get("mandatory") for check in checks)
        and all(
            bool(check.get("version"))
            and bool(check.get("status"))
            and (not check.get("mandatory") or check.get("status") == "PASS")
            for check in checks
        )
        and not result.get("missing_required_paths")
    )


def compare(case: Case, before: Path, after: Path, *, return_evidence: bool = False) -> dict:
    return {
        "id": case.id,
        "template": case.template,
        "family": case.contract["family"],
        "risk": case.contract["risk"],
        "kind": case.kind,
        "expected": case.expected,
        "operator": case.operator,
        "methods": {
            "verify_anything": attempt(
                lambda: engine_run(case, before, after, return_evidence=return_evidence)
            ),
            "producer_self_report": attempt(lambda: "ACCEPTED"),
            "visible_smoke_test": attempt(
                lambda: "ACCEPTED" if (after / case.target).is_file() else "REJECTED"
            ),
            "deterministic_reference": attempt(case.reference),
        },
    }


def repeatability(staged: list[tuple], repeats: int) -> dict:
    selected: dict[str, list[tuple]] = defaultdict(list)
    for entry in staged:
        selected[entry[0].template].append(entry)
    representatives = [
        next(entry for entry in entries if entry[0].kind == kind)
        for entries in selected.values()
        for kind in ("valid", "invalid", "unverifiable")
    ]
    details = []
    for case, before, after in representatives:
        runs = [attempt(lambda: engine_run(case, before, after)) for _ in range(repeats)]
        verdicts = Counter(run["verdict"] for run in runs)
        agreement = len(verdicts) == 1 and "ERROR" not in verdicts
        details.append({
            "id": case.id, "expected": case.expected, "agreement": agreement,
            "all_correct": verdicts == {case.expected: repeats}, "observed": dict(verdicts),
            "errors": [{"attempt": i, **run} for i, run in enumerate(runs, 1) if "error" in run],
        })
    return {
        "cases": len(details), "repeats_per_case": repeats,
        "verdict_agreement": rate(sum(item["agreement"] for item in details), len(details)),
        "all_correct_cases": sum(item["all_correct"] for item in details),
        "details": details,
    }


def reliability(staged: list[tuple], invocations: int) -> dict:
    observed: Counter = Counter()
    errors: list[dict] = []
    mismatches: list[dict] = []
    elapsed: list[int] = []
    execution_ids: set[str] = set()
    duplicate_ids = 0
    incomplete_acceptances: list[str] = []
    for index in range(invocations):
        case, before, after = staged[index % len(staged)]
        result = attempt(lambda: engine_run(case, before, after))
        observed[result["verdict"]] += 1
        elapsed.append(result["elapsed_ns"])
        if result["verdict"] == "ERROR":
            errors.append({"attempt": index + 1, "id": case.id, **result})
        else:
            execution_id = result["execution_id"]
            duplicate_ids += execution_id in execution_ids
            execution_ids.add(execution_id)
            if result.get("acceptance_receipt_complete") is False:
                incomplete_acceptances.append(execution_id)
            if result["verdict"] != case.expected:
                mismatches.append({
                    "attempt": index + 1, "id": case.id, "expected": case.expected, **result,
                })
    return {
        "requested_invocations": invocations,
        "unique_cases": min(invocations, len(staged)),
        "well_formed_results": invocations - len(errors),
        "well_formed_result_rate": rate(invocations - len(errors), invocations),
        "unique_execution_ids": len(execution_ids),
        "duplicate_execution_ids": duplicate_ids,
        "incomplete_acceptance_ids": incomplete_acceptances,
        "observed_verdicts": dict(observed), "errors": errors, "mismatches": mismatches,
        "time": timings(elapsed), "fault_injection": "unmeasured",
    }


def _paired_counts(rows: list[dict], baseline: str) -> dict[str, tuple[int, int]]:
    candidate = probabilities(confusion_for(rows, "verify_anything"))
    other = probabilities(confusion_for(rows, baseline))
    return {metric: (events - other[metric][0], total) for metric, (events, total) in candidate.items()}


def paired_cluster_bootstrap(rows: list[dict], baseline: str, replicates: int) -> dict | None:
    groups = _grouped_rows(rows)
    if len(groups) < 2 or not replicates:
        return None
    clusters = [_paired_counts(group, baseline) for group in groups]
    rng = random.Random(BOOTSTRAP_SEED)
    draws: dict[str, list[float]] = {metric: [] for metric in METRICS}
    for _ in range(replicates):
        sampled = rng.choices(clusters, k=len(clusters))
        for metric in METRICS:
            total = sum(cluster[metric][1] for cluster in sampled)
            if total:
                draws[metric].append(sum(cluster[metric][0] for cluster in sampled) / total)

    metrics = {}
    for metric, values in draws.items():
        supporting = sum(cluster[metric][1] > 0 for cluster in clusters)
        metrics[metric] = {
            "clusters_with_observations": supporting,
            "defined_replicates": len(values),
            "interval": [percentile(values, 0.025), percentile(values, 0.975)]
            if supporting >= 2 and values else None,
        }
    return {"clusters": len(clusters), "replicates": replicates, "seed": BOOTSTRAP_SEED, "metrics": metrics}


def paired_comparison(rows: list[dict], baseline: str, *, bootstrap: int = 0) -> dict:
    situations = Counter(
        (
            row["methods"]["verify_anything"]["verdict"] == row["expected"],
            row["methods"][baseline]["verdict"] == row["expected"],
        )
        for row in rows
    )
    report = {
        "both_match_expected": situations[True, True],
        "verify_anything_only_matches_expected": situations[True, False],
        "baseline_only_matches_expected": situations[False, True],
        "neither_matches_expected": situations[False, False],
        "rate_delta_verify_anything_minus_baseline": {
            metric: rate(*counts) for metric, counts in _paired_counts(rows, baseline).items()
        },
    }
    if bootstrap:
        report["paired_cluster_bootstrap_descriptive_only"] = paired_cluster_bootstrap(rows, baseline, bootstrap)
    return report


def orchestration_profile(root: Path, iterations: int = 30) -> dict:
    files = {f"record-{index:03}.txt": b"fixture\n" for index in range(100)}
    contract = {
        "schema_version": 1,
        "id": "hundred-mandatory-checks",
        "version": "1.0.0",
        "family": "filesystem",
        "risk": "low",
        "checks": [
            {**check("exists", path=path), "id": f"exists-{index:03}"}
            for index, path in enumerate(files)
        ],
        "allowed_changes": list(files),
    }
    case = Case(
        contract["id"], "orchestration-profile", "valid", "ACCEPTED",
        "Observe 100 files with 100 mandatory existence checks",
        next(iter(files)), contract, {}, files, lambda before, after: after == files,
    )
    before, after = root / "profile-before", root / "profile-after"
    write_tree(before, case.before)
    write_tree(after, case.after)
    attempts = [attempt(lambda: engine_run(case, before, after)) for _ in range(iterations)]
    completed = [item for item in attempts if item["verdict"] == "ACCEPTED"]
    return {
        "checks_per_invocation": len(files),
        "attempts": iterations,
        "accepted": len(completed),
        "core": {
            key: timings([item["timing_ns"][key] for item in completed])
            for key in ("total", "checks", "overhead")
        },
        "external_wall": timings([item["elapsed_ns"] for item in attempts]),
        "nonaccepted": [item for item in attempts if item["verdict"] != "ACCEPTED"],
        "incomplete_acceptance_ids": [
            item["execution_id"] for item in completed if not item["acceptance_receipt_complete"]
        ],
    }


def evaluate(cases: list[Case], bootstrap: int, stress: int, audit_groups=()) -> tuple[dict, int]:
    import verify_anything

    started_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
    with tempfile.TemporaryDirectory(prefix="verify-anything-dev-") as temporary:
        root = Path(temporary)
        staged = [stage_case(root / str(index), case) for index, case in enumerate(cases)]
        if len(staged) == 1:
            row = compare(*staged[0], return_evidence=True)
            evidence = row["methods"]["verify_anything"].pop("evidence", None)
            single_case = {"case": row, "evidence": evidence}
            return single_case, int(any(
                value["verdict"] != row["expected"]
                for method, value in row["methods"].items()
                if method in ("verify_anything", "deterministic_reference")
            ) or evidence is None or (
                row["methods"]["verify_anything"].get("acceptance_receipt_complete") is False
            ))
        rows = [compare(*entry) for entry in staged]
        repeats = repeatability(staged, 10)
        stress_results = reliability(staged, stress)
        orchestration = orchestration_profile(root)
        available = {entry[0].id: entry for entry in staged}

        def stage_witness(case):
            if case.id not in available:
                available[case.id] = stage_case(root / str(len(available)), case)
            return available[case.id]

        evaluator = audit_evaluator(
            audit_groups, stage_witness, lambda *entry: attempt(lambda: engine_run(*entry)),
        )

    methods = tuple(rows[0]["methods"])
    engine = "verify_anything"
    invalid = [row for row in rows if row["operator"]]
    mutant_survivors = [
        row["id"] for row in invalid if row["methods"][engine]["verdict"] != "REJECTED"
    ]
    mutant_total = len(invalid)
    accepted = [row["methods"][engine] for row in rows if row["methods"][engine]["verdict"] == "ACCEPTED"]
    incomplete_receipts = [
        result["execution_id"] for result in accepted if not result["acceptance_receipt_complete"]
    ]
    report = {
        "started_at": started_at,
        "cases": len(cases),
        "distinct_contracts": len({case.contract["id"] for case in cases}),
        "template_clusters": len({case.template for case in cases}),
        "case_counts": dict(Counter(case.kind for case in cases)),
        "dataset_class": "synthetic public development fixtures",
        "environment": {
            "python": platform.python_version(),
            "system": platform.system(),
            "release": platform.release(),
            "architecture": platform.machine(),
            "verify_anything": verify_anything.__version__,
        },
        "source_sha256": {
            **source_digests(Path(verify_anything.__file__).parent, "verify_anything"),
            **source_digests(Path(__file__).parent, "benchmarks"),
        },
        "methods": {
            method: summary(rows, method, bootstrap=bootstrap, diagnostics=True) for method in methods
        },
        "paired_baselines": {
            method: paired_comparison(rows, method) for method in methods if method != engine
        },
        "by_family": {
            family: {
                method: summary([row for row in rows if row["family"] == family], method)
                for method in methods
            }
            for family in sorted({row["family"] for row in rows})
        },
        "by_risk": {
            risk: {
                method: summary([row for row in rows if row["risk"] == risk], method)
                for method in methods
            }
            for risk in sorted({row["risk"] for row in rows})
        },
        "mutations": {
            "adjudication": "fixture-authored labels cross-checked by a deterministic reference",
            "detected": mutant_total - len(mutant_survivors),
            "total": mutant_total,
            "detection_rate": rate(mutant_total - len(mutant_survivors), mutant_total),
            "operators": dict(Counter(row["operator"] for row in invalid)),
            "survivors": mutant_survivors,
        },
        "evaluator_interventions": evaluator,
        "repeatability": repeats,
        "reliability": stress_results,
        "accepted_receipt_completeness": {
            "observations": len(accepted),
            "complete": len(accepted) - len(incomplete_receipts),
            "incomplete_execution_ids": incomplete_receipts,
        },
        "orchestration_profile": orchestration,
        "unmeasured": [
            "external protected holdout and independent reviewers",
            "LLM-only baseline and original-task cost",
            "candidate execution, resource isolation and worker or storage fault injection",
        ],
        "observations": rows,
    }
    failed = (
        any(
            row["methods"][method]["verdict"] != row["expected"]
            for row in rows for method in (engine, "deterministic_reference")
        ) or repeats["all_correct_cases"] != repeats["cases"]
        or bool(stress_results["errors"] or stress_results["mismatches"])
        or bool(stress_results["duplicate_execution_ids"])
        or bool(stress_results["incomplete_acceptance_ids"])
        or bool(orchestration["nonaccepted"])
        or bool(orchestration["incomplete_acceptance_ids"])
        or bool(incomplete_receipts)
        or evaluator["operators_exposed"] != evaluator["operators"]
    )
    return report, int(failed)


def source_digests(directory: Path, package: str) -> dict[str, str]:
    return {
        f"{package}/{path.name}": digest(path.read_bytes())
        for path in sorted(directory.glob("*.py"))
    }


def nonnegative(text: str) -> int:
    value = int(text)
    if value < 0:
        raise argparse.ArgumentTypeError("must be nonnegative")
    return value


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, help="write the JSON report to this file")
    parser.add_argument("--manifest", type=Path, help="save the corpus manifest before evaluation")
    parser.add_argument(
        "--audit-manifest", type=Path, help="save the evaluator witness manifest before evaluation",
    )
    parser.add_argument("--case", help="replay one case by ID, returning detailed verifier evidence")
    parser.add_argument("--stress", type=nonnegative, default=1000, help="mixed reliability invocations")
    parser.add_argument("--bootstrap", type=nonnegative, default=1000, help="template bootstrap draws")
    options = parser.parse_args()
    destinations = [
        path.resolve() for path in (options.out, options.manifest, options.audit_manifest) if path
    ]
    if len(set(destinations)) != len(destinations):
        parser.error("output and manifest options must identify different files")

    cases = generate_cases()
    if options.case:
        if options.audit_manifest:
            parser.error("--audit-manifest requires the full corpus")
        cases = [case for case in cases if case.id == options.case]
        if not cases:
            parser.error(f"unknown case: {options.case!r}")

    encoded = canonical(manifest(cases))
    manifest_sha256 = digest(encoded)
    if options.manifest:
        options.manifest.write_bytes(encoded)
    groups = () if options.case else interventions(cases)
    witness_digest = None
    if groups:
        witnesses = canonical(witness_manifest(groups))
        witness_digest = digest(witnesses)
        if options.audit_manifest:
            options.audit_manifest.write_bytes(witnesses)
    data, exit_code = evaluate(cases, options.bootstrap, options.stress, groups)
    data["corpus_manifest_sha256"] = manifest_sha256
    if witness_digest:
        data["evaluator_witness_manifest_sha256"] = witness_digest
    output = json.dumps(data, indent=2, sort_keys=True, allow_nan=False) + "\n"
    if options.out:
        options.out.write_text(output, encoding="utf-8")
    else:
        sys.stdout.write(output)
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
