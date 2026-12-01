"""Index the reports for one frozen protected evaluation."""

import argparse
from math import isfinite
from pathlib import Path
import sys

from verify_anything import VerifyAnythingError
from verify_anything.common import canonical_json, digest, fields, read_json, sha256

from .protected_comparison import BASELINES
from .reviewer import METHOD, PANEL_GATES, PANEL_GATE_SPECS, _gate, candidate_gate_specs
from .reviewer_cost import assess_cost_report, bind_cost_plan
from .reviewer_manifest import (
    CUSTOM_PROFILE, load_frozen, private_path, private_root, read_bytes, require, write_document,
)
from .reviewer_reproduction import technical_status
from .reviewer_repeatability import assess_repeatability_report, bind_repeatability_panel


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
    return "RECORDED" if all(returned) else "NOT_EVALUABLE"


def _load_report(root, path, pin, manifest, manifest_sha, role):
    raw = read_bytes(private_path(root, path))
    require(digest(pin) and sha256(raw) == pin, f"{role} report SHA-256 differs from its pin")
    report = read_json(raw)
    require(type(report) is dict and type(report.get("schema_version")) is int and report["schema_version"] == 1,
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
        primary, reproduction = report.get("primary"), report.get("reproduction")
        require(all(type(run) is dict and digest(run.get("receipt_index_sha256")) for run in (primary, reproduction))
                and primary["receipt_index_sha256"] != reproduction["receipt_index_sha256"],
                "reproduction report requires two distinct receipt indexes")
        distinct = report.get("distinct_environments")
        matches = report.get("matching_verdicts")
        replays = report.get("replay_disagreement_case_ids")
        panels = report.get("preregistered_panel_sha256", {})
        fields(panels, (), tuple(PANEL_GATES))
        require(all(digest(pin) for pin in panels.values()), "invalid reproduction panel pin")
        environments = [run.get("environments") for run in (primary, reproduction)]
        require(all(type(found) is dict and found and all(
            type(environment) is dict and pin == sha256(canonical_json(environment))
            for pin, environment in found.items()
        ) for found in environments), "reproduction environment hashes do not match their reports")
        verified_distinct = all(len(found) == 1 for found in environments) and environments[0].keys() != environments[1].keys()
        require(type(distinct) is bool and type(replays) is list and
                type(matches) is int and 0 <= matches <= len(manifest["cases"]),
                "invalid technical reproduction evidence")
        require(distinct == verified_distinct, "reproduction environment summary disagrees with its evidence")
        status = technical_status(manifest["classification"], panels, distinct,
                                  matches == len(manifest["cases"]) and not replays)
        if "preregistered_panel_sha256" not in report and manifest["classification"] == "reviewer-held":
            return "NOT_EVALUABLE"
        require(report.get("technical_reproduction") == status, "reproduction status disagrees with its results")
        return status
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


def _bind_cost_rows(cost, candidate):
    require(cost["receipt_index_sha256"] == candidate["receipt_index_sha256"],
            "cost report used different verified executions")
    if "observations" not in cost:
        return
    rows = candidate.get("observations")
    require(type(rows) is list and all(type(row) is dict and type(row.get("id")) is str for row in rows),
            "candidate report lacks observations for cost binding")
    by_id = {row["id"]: row for row in rows}
    require(len(by_id) == len(rows), "candidate report repeats observation IDs")
    for routine in cost["observations"]:
        row = by_id.get(routine["id"], {})
        methods = row.get("methods")
        result = methods.get(METHOD) if type(methods) is dict else None
        require(row.get("evidence_sha256") == routine["evidence_sha256"]
                and type(result) is dict and result.get("verdict") == routine["verdict"],
                "routine cost observation used different candidate evidence")
        if "verification_elapsed_ns" in routine:
            elapsed = result.get("elapsed_ns")
            require(type(elapsed) is int and 0 <= elapsed <= routine["verification_elapsed_ns"],
                    "routine cost latency is shorter than the recorded candidate execution")


def build_packet(root, *, manifest, manifest_sha, reports, plans=()):
    loaded, entries = {}, {}
    for role, path, pin in reports:
        require(role in (*REPORTS, LABEL_REPORT, REPRODUCTION_REPORT) and role not in loaded,
                "unknown or repeated evaluation report role")
        report = _load_report(root, path, pin, manifest, manifest_sha, role)
        entries[role] = {"path": path, "sha256": pin, "status": _status(role, report, manifest)}
        loaded[role] = report
    plan_entries = {}
    for role, path, pin in plans:
        require(role in STUDY_PLANS and role not in plan_entries, "unknown or repeated study plan role")
        require(role in loaded, "study plan requires its corresponding report")
        STUDY_PLANS[role](root, loaded[role], manifest, manifest_sha, path, pin)
        plan_entries[role] = {"path": path, "sha256": pin}
    if manifest["classification"] == "reviewer-held":
        for role in (STUDY_PLANS.keys() & entries.keys()) - plan_entries.keys():
            if entries[role]["status"] == "PASS":
                entries[role]["status"] = "NOT_EVALUABLE"
    if "candidate" in loaded:
        if "cost" in loaded:
            _bind_cost_rows(loaded["cost"], loaded["candidate"])
        if "comparison" in loaded:
            require(loaded["comparison"]["reviewer_report_sha256"] == entries["candidate"]["sha256"],
                    "comparison report used a different candidate report")
        if REPRODUCTION_REPORT in loaded:
            reproduction = loaded[REPRODUCTION_REPORT]
            require(reproduction["primary"]["receipt_index_sha256"]
                    == loaded["candidate"]["receipt_index_sha256"], "reproduction used a different primary run")
            if "preregistered_panel_sha256" in reproduction and (
                manifest["classification"] == "reviewer-held" or "preregistered_panel_sha256" in loaded["candidate"]
            ):
                require(reproduction["preregistered_panel_sha256"]
                        == loaded["candidate"].get("preregistered_panel_sha256", {}),
                        "reproduction and candidate report used different preregistered panels")
    if "labels" in loaded and "comparison" in loaded:
        require(loaded["labels"]["plan_sha256"] == loaded["comparison"].get("plan_sha256"),
                "label and comparison reports use different blinded plans")
    required = (*REPORTS, LABEL_REPORT, REPRODUCTION_REPORT) if manifest["classification"] == "reviewer-held" else REPORTS
    missing = [role for role in required if role not in entries]
    unresolved = {role: entry["status"] for role, entry in entries.items()
                  if entry["status"] in ("FAIL", "NOT_EVALUABLE")}
    return {
        "schema_version": 1, "classification": manifest["classification"], "manifest_sha256": manifest_sha,
        "acceptance_profile": manifest.get("acceptance_profile", CUSTOM_PROFILE),
        "wheel_sha256": manifest.get("wheel", {}).get("sha256"), "reports": entries, "missing_reports": missing,
        "review_packet_complete": not missing, "unresolved_reports": unresolved, "release_qualified": False,
        **({"plans": plan_entries} if plan_entries else {}),
    }


def assemble(root, *, manifest_path, manifest_sha, reports, output, plans=()):
    manifest = load_frozen(root, manifest_path, manifest_sha)
    document = build_packet(root, manifest=manifest, manifest_sha=manifest_sha, reports=reports, plans=plans)
    address = write_document(private_path(root, output), document)
    return address, document["review_packet_complete"]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", required=True, type=Path)
    for name in ("manifest", "manifest-sha256", "out"):
        parser.add_argument(f"--{name}", required=True)
    parser.add_argument("--report", action="append", nargs=3, default=[], metavar=("ROLE", "PATH", "SHA256"))
    parser.add_argument("--plan", action="append", nargs=3, default=[], metavar=("ROLE", "PATH", "SHA256"))
    args = parser.parse_args()
    try:
        address, complete = assemble(private_root(args.root), manifest_path=args.manifest,
                                     manifest_sha=args.manifest_sha256, reports=args.report, output=args.out,
                                     plans=args.plan)
        print(address)
        return 0 if complete else 1
    except (VerifyAnythingError, OSError) as error:
        print(f"reviewer packet: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
