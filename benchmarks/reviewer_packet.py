"""Index the reports for one frozen protected evaluation."""

import argparse
from math import isclose, isfinite
from pathlib import Path
import sys

from verify_anything import EvidenceStore
from verify_anything.common import canonical_json, digest, fields, read_json, sha256

from .protected_comparison import BASELINES, COMPARISON_REPORT_SCHEMAS, build_comparison
from .reviewer import (
    METHOD, PANEL_GATES, PANEL_GATE_SPECS, _gate, _require_unrevoked_receipts, build_score, candidate_gate_specs,
)
from .reviewer_cost import assess_cost_report, bind_cost_plan, build_cost_report
from .reviewer_labels import build_audit
from .reviewer_lineage import build_lineage_report
from .reviewer_manifest import (
    CUSTOM_PROFILE, UPPER_GATE, load_frozen, now, parse_utc, private_path, private_root, read_bytes, require,
    write_document,
)
from .reviewer_reproduction import assess_reproduction_report, build_reproduction
from .reviewer_repeatability import assess_repeatability_report, bind_repeatability_panel, verify_repeatability_evidence


REPORTS = ("lineage", "candidate", "comparison", "repeatability", "cost")
LABEL_REPORT = "labels"
REPRODUCTION_REPORT = "reproduction"
STUDY_PLANS = {"cost": bind_cost_plan, "repeatability": bind_repeatability_panel}


def _comparison_status(report, size):
    methods = report.get("methods")
    pins = report.get("baseline_sha256")
    require(digest(report.get("plan_sha256")) and type(methods) is dict
            and type(pins) is dict and pins.keys() == set(BASELINES)
            and all(digest(pin) for pin in pins.values())
            and report["paired"].keys() == pins.keys(),
            "protected comparison lacks a pinned result for each baseline")
    returned = []
    for name in BASELINES:
        method = methods.get(name)
        execution = method.get("execution") if type(method) is dict else None
        require(type(execution) is dict and type(execution.get("cases")) is int and execution["cases"] == size
                and type(execution.get("verdicts_returned")) is int and 0 <= execution["verdicts_returned"] <= size,
                f"protected comparison has invalid execution counts for {name}")
        returned.append(execution["verdicts_returned"])
    if any(gate["status"] == "FAIL" for checks in report.get("baseline_coverage", {}).values() for gate in checks.values()):
        return "FAIL"
    return "RECORDED" if all(returned) else "NOT_EVALUABLE"


def _load_report(root, path, pin, manifest, manifest_sha, role):
    raw = read_bytes(private_path(root, path))
    require(digest(pin) and sha256(raw) == pin, f"{role} report SHA-256 differs from its pin")
    report = read_json(raw)
    schemas = COMPARISON_REPORT_SCHEMAS if role == "comparison" else (1,)
    require(type(report) is dict and type(report.get("schema_version")) is int and report["schema_version"] in schemas,
            f"invalid {role} report schema")
    require(report.get("manifest_sha256") == manifest_sha
            and report.get("wheel_sha256") == manifest.get("wheel", {}).get("sha256")
            and report.get("classification") == manifest["classification"],
            f"{role} report refers to different frozen evidence")
    if role == "candidate":
        require(report.get("acceptance_profile", CUSTOM_PROFILE) == manifest.get("acceptance_profile", CUSTOM_PROFILE),
                "candidate report refers to a different acceptance profile")
    return report


def _candidate_status(report, manifest):
    gates = report.get("gates")
    require(digest(report.get("receipt_index_sha256")) and type(gates) is dict,
            "candidate report lacks a receipt index or gate results")
    require(gates and all(type(gate) is dict and gate.get("status") in ("PASS", "FAIL", "NOT_EVALUABLE")
                          for gate in gates.values()), "candidate report contains invalid gate results")
    base = candidate_gate_specs(manifest)
    for name, (comparison, threshold) in (base | PANEL_GATE_SPECS).items():
        if name not in gates:
            continue
        gate = gates[name]
        require(type(gate.get("threshold")) in (int, float) and gate["threshold"] == threshold
                and gate.get("comparison") == comparison, f"candidate gate {name} differs from the frozen thresholds")
        value = gate.get("value")
        require("value" in gate and (value is None or (
            (type(value) is int or (type(value) is float and isfinite(value))) and value >= 0
        )),
                f"candidate gate {name} has an invalid value")
        require(gate["status"] == _gate(value, comparison, threshold)["status"],
                f"candidate gate {name} status disagrees with its value")
    states = {gate["status"] for gate in gates.values()}
    require(report.get("thresholds_met") is (states == {"PASS"}), "candidate threshold summary disagrees with its gates")
    if "FAIL" in states:
        return "FAIL"
    if "NOT_EVALUABLE" in states or not base.keys() <= gates.keys():
        return "NOT_EVALUABLE"
    if report["classification"] == "reviewer-held":
        pins = report.get("preregistered_panel_sha256", {})
        if not (report.get("acceptance_profile", CUSTOM_PROFILE) != CUSTOM_PROFILE
                and PANEL_GATE_SPECS.keys() <= gates.keys() and type(pins) is dict and pins.keys() == PANEL_GATES.keys()
                and all(digest(pin) for pin in pins.values())):
            return "NOT_EVALUABLE"
    return "PASS"


def _status(role, report, manifest):
    if role in ("candidate", "comparison", LABEL_REPORT, REPRODUCTION_REPORT):
        require(type(report.get("case_count")) is int and report["case_count"] == len(manifest["cases"]),
                f"{role} report case count differs from the frozen suite")
    if role == REPRODUCTION_REPORT:
        return assess_reproduction_report(report, manifest)
    if role == LABEL_REPORT:
        require(digest(report.get("plan_sha256")), "label report lacks the blinded plan identity")
        result = report.get("label_review_passed")
        if manifest["classification"] == "reviewer-held":
            pins = report.get("reviewer_ledger_sha256")
            require(type(pins) is dict and len({key.casefold() for key in pins}) >= 2
                    and all(digest(pin) for pin in pins.values()),
                    "protected label audit requires two distinct pinned reviewer ledgers")
            dispositions = report.get("dispositions")
            require(type(dispositions) is dict and set(dispositions) <= {
                "match", "unresolved", "reviewer_disagreement", "frozen_label_conflict",
            } and all(type(count) is int and count > 0 for count in dispositions.values())
                    and sum(dispositions.values()) == len(manifest["cases"])
                    and result is (dispositions.get("match") == len(manifest["cases"])),
                    "protected label audit dispositions disagree with the frozen suite or pass status")
    elif role == "comparison":
        require(digest(report.get("reviewer_report_sha256")) and type(report.get("paired")) is dict,
                "comparison report lacks its candidate identity or paired results")
        if manifest["classification"] == "reviewer-held":
            return _comparison_status(report, len(manifest["cases"]))
        return "RECORDED"
    elif role == "cost":
        return assess_cost_report(report, manifest)
    elif role == "lineage":
        result = report.get("declared_separation_checks_passed")
    elif role == "repeatability":
        return assess_repeatability_report(report, manifest)
    else:
        return _candidate_status(report, manifest)
    require(type(result) is bool, f"{role} report lacks its assessment result")
    return "PASS" if result else "FAIL"


def _candidate_rows(candidate):
    rows = candidate.get("observations")
    require(type(rows) is list and all(type(row) is dict and type(row.get("id")) is str for row in rows),
            "candidate report lacks observations for receipt binding")
    by_id = {row["id"]: row for row in rows}
    require(len(by_id) == len(rows), "candidate report repeats observation IDs")
    return by_id


def _candidate_observation(rows, name):
    row = rows.get(name, {})
    methods = row.get("methods")
    result = methods.get(METHOD) if type(methods) is dict else None
    require(type(result) is dict, "candidate report lacks a verdict for receipt binding")
    return row.get("evidence_sha256"), result


def _bind_cost_rows(cost, candidate):
    require(cost["receipt_index_sha256"] == candidate["receipt_index_sha256"],
            "cost report used different verified executions")
    if "observations" not in cost:
        return
    rows = _candidate_rows(candidate)
    for routine in cost["observations"]:
        receipt, result = _candidate_observation(rows, routine["id"])
        require(receipt == routine["evidence_sha256"] and result.get("verdict") == routine["verdict"],
                "routine cost observation used different candidate evidence")
        if "verification_elapsed_ns" in routine:
            elapsed = result.get("elapsed_ns")
            require(type(elapsed) is int and 0 <= elapsed <= routine["verification_elapsed_ns"],
                    "routine cost latency is shorter than the recorded candidate execution")


def _bind_reproduction_rows(reproduction, candidate, protected):
    require(reproduction["primary"]["receipt_index_sha256"] == candidate["receipt_index_sha256"],
            "reproduction used a different primary run")
    if "preregistered_panel_sha256" in reproduction and (protected or "preregistered_panel_sha256" in candidate):
        require(reproduction["preregistered_panel_sha256"] == candidate.get("preregistered_panel_sha256", {}),
                "reproduction and candidate report used different preregistered panels")
    if "observations" not in reproduction:
        return
    require(reproduction["primary"]["environments"] == candidate.get("evidence_environments"),
            "reproduction primary environments differ from the candidate report")
    rows = _candidate_rows(candidate)
    for observation in reproduction["observations"]:
        receipt, result = _candidate_observation(rows, observation["id"])
        require(receipt == observation["primary_evidence_sha256"] and result.get("verdict") == observation["primary_verdict"],
                "reproduction primary observation used different candidate evidence")


def _retain_binomial_roundoff(rebuilt, recorded, *, path=()):
    # The binomial CDF uses floating-point powers that can vary across platforms.
    if type(rebuilt) is dict and type(recorded) is dict:
        return {key: _retain_binomial_roundoff(value, recorded.get(key), path=(*path, key))
                for key, value in rebuilt.items()}
    if type(rebuilt) is list and type(recorded) is list and len(rebuilt) == len(recorded):
        return [_retain_binomial_roundoff(value, prior, path=path) for value, prior in zip(rebuilt, recorded)]
    is_binomial_bound = (
        path[:-1] == ("gates", UPPER_GATE) and path[-1:] == ("value",)
    ) or (
        path[:1] in (("aggregate",), ("by_family",), ("by_risk",))
        and path[-2:] in (("exact_binomial_if_cases_were_independent", "two_sided_95"),
                          ("exact_binomial_if_cases_were_independent", "upper_one_sided_95"))
    )
    if (is_binomial_bound and type(rebuilt) is float and type(recorded) is float
            and 0 <= recorded <= 1 and isclose(rebuilt, recorded, rel_tol=0, abs_tol=1e-14)):
        return recorded
    return rebuilt


def _rebuild_candidate(root, manifest, manifest_sha, report, run, plans):
    index_path, index_sha, evidence_path = run
    require(index_sha == report["receipt_index_sha256"], "candidate score used a different receipt index")
    scored_at = report.get("scored_at")
    require(parse_utc(manifest["frozen_at"]) <= parse_utc(scored_at) <= parse_utc(now()),
            "candidate score time must follow the freeze and cannot be in the future")
    mutation, equivalence = plans.get("mutation", {}), plans.get("equivalence", {})
    rebuilt = build_score(root, manifest=manifest, manifest_sha=manifest_sha, evidence_path=evidence_path,
                          index_path=index_path, index_sha=index_sha, scored_at=scored_at,
                          mutation_plan=mutation.get("path"), mutation_plan_sha=mutation.get("sha256"),
                          equivalence_plan=equivalence.get("path"), equivalence_plan_sha=equivalence.get("sha256"))
    require(canonical_json(_retain_binomial_roundoff(rebuilt, report)) == canonical_json(report),
            "candidate score differs from the pinned receipt index and replayed evidence")
    return {"index_path": index_path, "index_sha256": index_sha, "evidence_path": evidence_path}


def _rebuild_reproduction(root, manifest, manifest_sha, report, primary, run):
    index_path, index_sha, evidence_path = run
    require(index_sha == report["reproduction"]["receipt_index_sha256"],
            "reproduction report used a different secondary receipt index")
    require(primary["index_sha256"] == report["primary"]["receipt_index_sha256"],
            "reproduction used a different primary run")
    rebuilt = build_reproduction(
        root, manifest=manifest, manifest_sha=manifest_sha,
        primary=(report["primary"]["operator"], primary["index_path"], primary["index_sha256"], primary["evidence_path"]),
        reproduction=(report["reproduction"]["operator"], index_path, index_sha, evidence_path),
    )
    require(canonical_json(rebuilt) == canonical_json(report),
            "reproduction report differs from the pinned receipt indexes and replayed evidence")
    return {"index_path": index_path, "index_sha256": index_sha, "evidence_path": evidence_path}


def _rebuild_cost(root, manifest, manifest_sha, report, plan, candidate_run, sources):
    basis, ledger_path, ledger_sha = sources
    require(ledger_sha == report.get("ledger_sha256"), "cost report used a different original ledger")
    require(candidate_run["index_sha256"] == report["receipt_index_sha256"],
            "cost report used different verified executions")
    rebuilt = build_cost_report(
        root, manifest=manifest, manifest_sha=manifest_sha,
        index_path=candidate_run["index_path"], index_sha=candidate_run["index_sha256"],
        evidence_path=candidate_run["evidence_path"], plan_path=plan["path"], plan_sha=plan["sha256"],
        basis_path=basis, ledger_path=ledger_path, ledger_sha=ledger_sha,
    )
    require(canonical_json(rebuilt) == canonical_json(report),
            "cost report differs from the original ledger, accounting basis and replayed receipts")
    return {"basis_path": basis, "ledger_path": ledger_path, "ledger_sha256": ledger_sha}


def build_packet(root, *, manifest, manifest_sha, reports, plans=(), ledgers=(), baselines=(), candidate_run=None,
                 reproduction_run=None, repeatability_evidence=None, cost_inputs=None, lineage_ledger=None):
    ledgers, baselines = tuple(ledgers), tuple(baselines)
    loaded, entries = {}, {}
    for role, path, pin in reports:
        require(role in (*REPORTS, LABEL_REPORT, REPRODUCTION_REPORT) and role not in loaded,
                "unknown or repeated evaluation report role")
        report = _load_report(root, path, pin, manifest, manifest_sha, role)
        entries[role] = {"path": path, "sha256": pin, "status": _status(role, report, manifest)}
        loaded[role] = report
    if lineage_ledger is not None:
        require("lineage" in loaded, "lineage ledger requires its audit report")
        path, pin = lineage_ledger
        require(loaded["lineage"].get("lineage_sha256") == pin, "lineage report used a different original ledger")
        audit = build_lineage_report(root, manifest=manifest, manifest_sha=manifest_sha,
                                     lineage_path=path, lineage_sha=pin)
        require(canonical_json(audit) == canonical_json(loaded["lineage"]),
                "lineage report differs from the original ledger and frozen manifest")
        lineage_ledger = {"path": path, "sha256": pin}
    plan_entries = {}
    for role, path, pin in plans:
        require(role in (*STUDY_PLANS, LABEL_REPORT, "comparison", *PANEL_GATES) and role not in plan_entries,
                "unknown or repeated study plan role")
        require(("candidate" if role in PANEL_GATES else role) in loaded, "study plan requires its corresponding report")
        if role in STUDY_PLANS:
            STUDY_PLANS[role](root, loaded[role], manifest, manifest_sha, path, pin)
        plan_entries[role] = {"path": path, "sha256": pin}
    if repeatability_evidence is not None:
        require("repeatability" in plan_entries, "repeatability evidence requires its report and original panel")
        verify_repeatability_evidence(root, loaded["repeatability"], manifest, manifest_sha,
                                      plan_entries["repeatability"], repeatability_evidence)
    if candidate_run is not None:
        require("candidate" in loaded, "candidate run requires its candidate score")
        candidate_run = _rebuild_candidate(root, manifest, manifest_sha, loaded["candidate"], candidate_run, plan_entries)
    else:
        require(not (PANEL_GATES.keys() & plan_entries.keys()), "evaluation panel plans require the original candidate run")
    if cost_inputs is not None:
        require(candidate_run is not None and "cost" in plan_entries,
                "cost evidence requires its report, original plan and candidate run")
        cost_inputs = _rebuild_cost(root, manifest, manifest_sha, loaded["cost"], plan_entries["cost"], candidate_run,
                                    cost_inputs)
    if reproduction_run is not None:
        require(candidate_run is not None and REPRODUCTION_REPORT in loaded,
                "reproduction replay requires its report and the original candidate run")
        reproduction_run = _rebuild_reproduction(root, manifest, manifest_sha, loaded[REPRODUCTION_REPORT],
                                                  candidate_run, reproduction_run)
    label_plan = plan_entries.get(LABEL_REPORT)
    if label_plan is not None:
        audit = build_audit(root, manifest=manifest, manifest_sha=manifest_sha, plan_path=label_plan["path"],
                            plan_sha=label_plan["sha256"], ledgers=ledgers)
        require(canonical_json(audit) == canonical_json(loaded[LABEL_REPORT]),
                "label report differs from the blinded plan and original reviewer ledgers")
    else:
        require(not ledgers, "reference ledgers require the blinded label plan")
    comparison_plan = plan_entries.get("comparison")
    if comparison_plan is not None:
        require("candidate" in entries, "comparison replay requires its candidate report")
        candidate = entries["candidate"]
        comparison = build_comparison(root, manifest=manifest, manifest_sha=manifest_sha,
                                      plan_path=comparison_plan["path"], plan_sha=comparison_plan["sha256"],
                                      candidate_path=candidate["path"], candidate_sha=candidate["sha256"],
                                      baselines=baselines, schema_version=loaded["comparison"]["schema_version"])
        require(canonical_json(comparison) == canonical_json(loaded["comparison"]),
                "comparison report differs from the blinded plan and original baseline results")
    else:
        require(not baselines, "baseline results require the blinded comparison plan")
    if manifest["classification"] == "reviewer-held":
        sources = {LABEL_REPORT: label_plan, "comparison": comparison_plan, "candidate": candidate_run,
                   REPRODUCTION_REPORT: reproduction_run, "repeatability": repeatability_evidence, "cost": cost_inputs,
                   "lineage": lineage_ledger}
        for role, source in sources.items():
            if source is None and entries.get(role, {}).get("status") in ("PASS", "RECORDED"):
                entries[role]["status"] = "NOT_EVALUABLE"
    if "candidate" in loaded:
        if "cost" in loaded:
            _bind_cost_rows(loaded["cost"], loaded["candidate"])
        if "comparison" in loaded:
            require(loaded["comparison"]["reviewer_report_sha256"] == entries["candidate"]["sha256"],
                    "comparison report used a different candidate report")
        if REPRODUCTION_REPORT in loaded:
            _bind_reproduction_rows(loaded[REPRODUCTION_REPORT], loaded["candidate"],
                                    manifest["classification"] == "reviewer-held")
    if "labels" in loaded and "comparison" in loaded:
        require(loaded["labels"]["plan_sha256"] == loaded["comparison"].get("plan_sha256"),
                "label and comparison reports use different blinded plans")
    if candidate_run is not None:
        store = EvidenceStore(private_path(root, candidate_run["evidence_path"]))
        _require_unrevoked_receipts(store, (row["evidence_sha256"] for row in loaded["candidate"]["observations"]))
    if reproduction_run is not None:
        store = EvidenceStore(private_path(root, reproduction_run["evidence_path"]))
        _require_unrevoked_receipts(
            store, (row["reproduced_evidence_sha256"] for row in loaded[REPRODUCTION_REPORT]["observations"]),
        )
    if repeatability_evidence is not None:
        store = EvidenceStore(private_path(root, repeatability_evidence))
        _require_unrevoked_receipts(
            store, (row["evidence_sha256"] for case in loaded["repeatability"]["cases"] for row in case["observations"]),
        )
    required = (*REPORTS, LABEL_REPORT, REPRODUCTION_REPORT) if manifest["classification"] == "reviewer-held" else REPORTS
    missing = [role for role in required if role not in entries]
    unresolved = {role: entry["status"] for role, entry in entries.items()
                  if entry["status"] in ("FAIL", "NOT_EVALUABLE")}
    return {
        "schema_version": 1, "classification": manifest["classification"], "manifest_sha256": manifest_sha,
        "acceptance_profile": manifest.get("acceptance_profile", CUSTOM_PROFILE),
        "wheel_sha256": manifest.get("wheel", {}).get("sha256"), "reports": entries, "missing_reports": missing,
        "review_packet_complete": not missing, "unresolved_reports": unresolved, "release_qualified": False,
        **({"reviewer_kit_sha256": manifest["reviewer_kit_sha256"]} if "reviewer_kit_sha256" in manifest else {}),
        **({"plans": plan_entries} if plan_entries else {}),
        **({"label_ledgers": [{"path": path, "sha256": pin} for path, pin in ledgers]} if ledgers else {}),
        **({"baseline_results": [{"path": path, "sha256": pin} for path, pin in baselines]} if baselines else {}),
        **({"candidate_run": candidate_run} if candidate_run is not None else {}),
        **({"reproduction_run": reproduction_run} if reproduction_run is not None else {}),
        **({"repeatability_evidence": repeatability_evidence} if repeatability_evidence is not None else {}),
        **({"cost_inputs": cost_inputs} if cost_inputs is not None else {}),
        **({"lineage_ledger": lineage_ledger} if lineage_ledger is not None else {}),
    }


def assemble(root, *, manifest_path, manifest_sha, reports, output, plans=(), ledgers=(), baselines=(), candidate_run=None,
             reproduction_run=None, repeatability_evidence=None, cost_inputs=None, lineage_ledger=None):
    manifest = load_frozen(root, manifest_path, manifest_sha)
    document = build_packet(root, manifest=manifest, manifest_sha=manifest_sha, reports=reports, plans=plans,
                            ledgers=ledgers, baselines=baselines, candidate_run=candidate_run,
                            reproduction_run=reproduction_run, repeatability_evidence=repeatability_evidence,
                            cost_inputs=cost_inputs, lineage_ledger=lineage_ledger)
    address = write_document(private_path(root, output), document)
    return address, document["review_packet_complete"]


def _source_references(packet, key):
    references = packet.get(key, [])
    require(type(references) is list, f"invalid {key} references")
    for entry in references:
        fields(entry, ("path", "sha256"))
    return [(entry["path"], entry["sha256"]) for entry in references]


def _named_reference(packet, key, names):
    if key not in packet:
        return None
    source = packet[key]
    fields(source, names)
    return tuple(source[name] for name in names)


def replay_packet(root, *, manifest_path, packet_path, packet_sha):
    payload = read_bytes(private_path(root, packet_path))
    require(digest(packet_sha) and sha256(payload) == packet_sha, "review packet SHA-256 differs from its pin")
    packet = read_json(payload)
    require(type(packet) is dict, "review packet must be an object")
    manifest_sha = packet.get("manifest_sha256")
    manifest = load_frozen(root, manifest_path, manifest_sha)
    entries = packet.get("reports")
    require(type(entries) is dict, "review packet lacks report references")
    for entry in entries.values():
        fields(entry, ("path", "sha256", "status"))
    reports = [(role, entry["path"], entry["sha256"]) for role, entry in entries.items()]
    plan_refs = packet.get("plans", {})
    require(type(plan_refs) is dict, "invalid study plan references")
    for entry in plan_refs.values():
        fields(entry, ("path", "sha256"))
    plans = [(role, entry["path"], entry["sha256"]) for role, entry in plan_refs.items()]
    run_fields = ("index_path", "index_sha256", "evidence_path")
    rebuilt = build_packet(root, manifest=manifest, manifest_sha=manifest_sha, reports=reports, plans=plans,
                           ledgers=_source_references(packet, "label_ledgers"),
                           baselines=_source_references(packet, "baseline_results"),
                           candidate_run=_named_reference(packet, "candidate_run", run_fields),
                           reproduction_run=_named_reference(packet, "reproduction_run", run_fields),
                           repeatability_evidence=packet.get("repeatability_evidence"),
                           cost_inputs=_named_reference(packet, "cost_inputs", ("basis_path", "ledger_path", "ledger_sha256")),
                           lineage_ledger=_named_reference(packet, "lineage_ledger", ("path", "sha256")))
    require(canonical_json(rebuilt) == canonical_json(packet), "review packet differs from its pinned reports")
    return rebuilt, manifest


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", required=True, type=Path)
    parser.add_argument("--manifest", required=True)
    parser.add_argument("--manifest-sha256")
    parser.add_argument("--out")
    parser.add_argument("--verify-packet", nargs=2, metavar=("PATH", "SHA256"),
                        help="replay an existing packet using its recorded source references")
    parser.add_argument("--report", action="append", nargs=3, default=[], metavar=("ROLE", "PATH", "SHA256"))
    parser.add_argument("--plan", action="append", nargs=3, default=[], metavar=("ROLE", "PATH", "SHA256"))
    parser.add_argument("--ledger", action="append", nargs=2, default=[], metavar=("PATH", "SHA256"))
    parser.add_argument("--baseline", action="append", nargs=2, default=[], metavar=("PATH", "SHA256"))
    parser.add_argument("--candidate-run", nargs=3, metavar=("INDEX", "SHA256", "EVIDENCE"))
    parser.add_argument("--reproduction-run", nargs=3, metavar=("INDEX", "SHA256", "EVIDENCE"))
    parser.add_argument("--repeatability-evidence", metavar="PATH")
    parser.add_argument("--cost-inputs", nargs=3, metavar=("BASIS", "LEDGER", "SHA256"))
    parser.add_argument("--lineage-ledger", nargs=2, metavar=("PATH", "SHA256"))
    args = parser.parse_args()
    assembly = (args.manifest_sha256, args.out, args.report, args.plan, args.ledger, args.baseline,
                args.candidate_run, args.reproduction_run, args.repeatability_evidence, args.cost_inputs,
                args.lineage_ledger)
    if args.verify_packet is not None and any(assembly):
        parser.error("--verify-packet cannot be combined with assembly options")
    if args.verify_packet is None and not (args.manifest_sha256 and args.out):
        parser.error("assembly requires --manifest-sha256 and --out")
    try:
        root = private_root(args.root)
        if args.verify_packet is not None:
            path, pin = args.verify_packet
            packet, _ = replay_packet(root, manifest_path=args.manifest, packet_path=path, packet_sha=pin)
            summary = {key: packet[key] for key in (
                "classification", "wheel_sha256", "review_packet_complete", "missing_reports", "unresolved_reports",
                "release_qualified",
            )}
            summary["packet_sha256"] = pin
            summary["reviewer_kit_sha256"] = packet.get("reviewer_kit_sha256")
            sys.stdout.buffer.write(canonical_json(summary) + b"\n")
            return 0 if packet["review_packet_complete"] and not packet["unresolved_reports"] else 1
        address, complete = assemble(root, manifest_path=args.manifest,
                                     manifest_sha=args.manifest_sha256, reports=args.report, output=args.out,
                                     plans=args.plan, ledgers=args.ledger, baselines=args.baseline,
                                     candidate_run=args.candidate_run, reproduction_run=args.reproduction_run,
                                     repeatability_evidence=args.repeatability_evidence, cost_inputs=args.cost_inputs,
                                     lineage_ledger=args.lineage_ledger)
        print(address)
        return 0 if complete else 1
    except (KeyError, TypeError, ValueError, OSError) as error:
        print(f"reviewer packet: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
