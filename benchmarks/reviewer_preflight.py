"""Check a frozen reviewer study before running candidates or baselines."""

import argparse
from collections import Counter
from pathlib import Path
import sys

from .protected_comparison import _plan_cases, _read, coverage_requirements
from .reviewer import PANEL_GATE_SPECS, _prepare_cases, invalid_independence
from .reviewer_cost import load_cost_inputs
from .reviewer_equivalence import load_equivalence
from .reviewer_lineage import build_lineage_report
from .reviewer_manifest import CUSTOM_PROFILE, UPPER_GATE, load_frozen, private_root, require
from .reviewer_mutations import load_mutations
from .reviewer_repeatability import PANEL_SIZE, _load_panel
from .run import binomial_diagnostic, canonical


PLANS = ("lineage", "mutation", "equivalence", "comparison", "repeatability", "cost")


def build_preflight(root, *, manifest_path, manifest_sha, refs, accounting_basis=None):
    manifest = load_frozen(root, manifest_path, manifest_sha)
    require(("cost" in refs) == (accounting_basis is not None),
            "supply the cost plan and accounting basis together")
    _prepare_cases(root, manifest)
    cases = manifest["cases"]
    lookup = {case["id"]: case for case in cases}
    profile = manifest.get("acceptance_profile", CUSTOM_PROFILE)
    blockers = [f"missing_{role}" for role in PLANS if role not in refs]
    thresholds = manifest["thresholds"]
    by_label = Counter(case["expected"] for case in cases)
    counts = {
        "minimum_known_invalid": by_label["REJECTED"],
        "minimum_known_valid": by_label["ACCEPTED"],
        "minimum_unverifiable": by_label["INCONCLUSIVE"],
        "minimum_critical_invalid": sum(case["expected"] == "REJECTED" and case["risk"] == "critical" for case in cases),
    }
    blockers.extend(gate for gate, count in counts.items() if count < thresholds[gate])
    if manifest["classification"] == "reviewer-held":
        if profile == CUSTOM_PROFILE:
            blockers.append("published_acceptance_profile_required")
        if "reviewer_kit_sha256" not in manifest:
            blockers.append("reviewer_kit_sha256_required")
    upper = thresholds[UPPER_GATE]
    best_bound = None
    if upper is not None:
        eligible, _ = invalid_independence(manifest)
        diagnostic = binomial_diagnostic(0, counts["minimum_known_invalid"])
        best_bound = diagnostic["upper_one_sided_95"] if diagnostic else None
        if not eligible:
            blockers.append("false_acceptance_bound_requires_independent_invalid_cases")
        if best_bound is None or best_bound > upper:
            blockers.append("false_acceptance_bound_unreachable_with_frozen_sample")

    if "lineage" in refs:
        path, pin = refs["lineage"]
        lineage = build_lineage_report(root, manifest=manifest, manifest_sha=manifest_sha, lineage_path=path, lineage_sha=pin)
        if not lineage["declared_separation_checks_passed"]:
            blockers.append("declared_lineage_separation_failed")
    if "mutation" in refs:
        mutation = load_mutations(root, *refs["mutation"], manifest, manifest_sha)
        if not any(lookup[row["mutant"]]["risk"] == "critical" for row in mutation["pairs"]):
            blockers.append("no_critical_mutation_planned")
    if "equivalence" in refs:
        equivalence = load_equivalence(root, *refs["equivalence"], manifest, manifest_sha)
        families = {lookup[row["alternative"]]["family"] for row in equivalence["pairs"]}
        if len(equivalence["pairs"]) < PANEL_GATE_SPECS["minimum_demonstrated_alternatives"][1]:
            blockers.append("too_few_valid_alternatives_planned")
        if len(families) < PANEL_GATE_SPECS["minimum_equivalence_families"][1]:
            blockers.append("too_few_equivalence_families_planned")
    coverage = {}
    if "comparison" in refs:
        plan = _read(root, *refs["comparison"])
        _plan_cases(plan, manifest, manifest_sha)
        coverage = coverage_requirements(cases, plan.get("minimum_verdict_coverage", {}))
    if "repeatability" in refs:
        panel = _load_panel(root, *refs["repeatability"], manifest, manifest_sha)
        if len(panel["cases"]) < PANEL_SIZE:
            blockers.append("too_few_repeatability_cases_planned")
    if "cost" in refs:
        load_cost_inputs(root, manifest, manifest_sha, *refs["cost"], accounting_basis)
    return {
        "schema_version": 1, "classification": manifest["classification"], "acceptance_profile": profile,
        "manifest_sha256": manifest_sha, "wheel_sha256": manifest.get("wheel", {}).get("sha256"),
        "reviewer_kit_sha256": manifest.get("reviewer_kit_sha256"), "case_count": len(cases),
        "frozen_label_counts": counts, "best_case_false_acceptance_upper95_if_independent": best_bound,
        "validated_plan_sha256": {role: pin for role, (_, pin) in refs.items()},
        **({"baseline_coverage_requirements": coverage} if coverage else {}),
        "blockers": blockers, "preflight_passed": not blockers, "release_qualified": False,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", required=True, type=Path)
    parser.add_argument("--manifest", required=True)
    parser.add_argument("--manifest-sha256", required=True)
    for role in PLANS:
        parser.add_argument(f"--{role}", nargs=2, metavar=("PATH", "SHA256"))
    parser.add_argument("--accounting-basis")
    args = parser.parse_args()
    try:
        refs = {role: getattr(args, role) for role in PLANS if getattr(args, role) is not None}
        report = build_preflight(private_root(args.root), manifest_path=args.manifest, manifest_sha=args.manifest_sha256,
                                 refs=refs, accounting_basis=args.accounting_basis)
        sys.stdout.buffer.write(canonical(report) + b"\n")
        return 0 if report["preflight_passed"] else 1
    except (KeyError, TypeError, ValueError, OSError) as error:
        print(f"reviewer preflight: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
