"""Index the reports for one frozen protected evaluation."""

import argparse
from pathlib import Path
import sys

from verify_anything import VerifyAnythingError
from verify_anything.common import digest, read_json, sha256

from .reviewer import PANEL_GATES
from .reviewer_manifest import (
    ACCEPTANCE_PROFILES, CUSTOM_PROFILE, load_frozen, private_path, private_root, read_bytes, require, write_document,
)


REPORTS = ("lineage", "candidate", "comparison", "repeatability", "cost")
OPTIONAL_REPORTS = ("labels",)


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


def _status(role, report, manifest):
    if role in ("candidate", "comparison", "labels"):
        require(type(report.get("case_count")) is int and report["case_count"] == len(manifest["cases"]),
                f"{role} report case count differs from the frozen suite")
    if role == "labels":
        require(digest(report.get("plan_sha256")), "label report lacks the blinded plan identity")
        result = report.get("label_review_passed")
    elif role == "comparison":
        require(digest(report.get("reviewer_report_sha256")) and type(report.get("paired")) is dict,
                "comparison report lacks its candidate identity or paired results")
        return "RECORDED"
    elif role == "cost":
        status = report.get("routine_cost_target")
        require(status in ("PASS", "FAIL", "NOT_EVALUABLE") and digest(report.get("receipt_index_sha256")),
                "invalid cost target or receipt index identity")
        return status
    elif role == "lineage":
        result = report.get("declared_separation_checks_passed")
    elif role == "repeatability":
        result = report.get("repeatability_target_met")
    else:
        require(digest(report.get("receipt_index_sha256")) and type(report.get("gates")) is dict,
                "candidate report lacks a receipt index or gate results")
        result = report.get("thresholds_met")
        gates = report["gates"]
        require(gates and all(type(gate) is dict and gate.get("status") in ("PASS", "FAIL", "NOT_EVALUABLE")
                              for gate in gates.values()), "candidate report contains invalid gate results")
        profile = manifest.get("acceptance_profile", CUSTOM_PROFILE)
        for name, (comparison, _) in ACCEPTANCE_PROFILES[profile].items():
            gate = gates.get(name, {})
            require(gate.get("threshold") == manifest["thresholds"][name] and gate.get("comparison") == comparison,
                    f"candidate gate {name} differs from the frozen thresholds")
        states = {gate["status"] for gate in gates.values()}
        require(result is (states == {"PASS"}), "candidate threshold summary disagrees with its gates")
        if "FAIL" in states:
            return "FAIL"
        required = {name for specifications in PANEL_GATES.values() for name, _, _ in specifications}
        if "NOT_EVALUABLE" in states:
            return "NOT_EVALUABLE"
        if report["classification"] == "reviewer-held":
            pins = report.get("preregistered_panel_sha256", {})
            if not (report.get("acceptance_profile", CUSTOM_PROFILE) != CUSTOM_PROFILE
                    and required <= gates.keys() and type(pins) is dict and pins.keys() == PANEL_GATES.keys()
                    and all(digest(pin) for pin in pins.values())):
                return "NOT_EVALUABLE"
    require(type(result) is bool, f"{role} report lacks its assessment result")
    return "PASS" if result else "FAIL"


def assemble(root, *, manifest_path, manifest_sha, reports, output):
    manifest = load_frozen(root, manifest_path, manifest_sha)
    loaded, entries = {}, {}
    for role, path, pin in reports:
        require(role in (*REPORTS, *OPTIONAL_REPORTS) and role not in loaded, "unknown or repeated evaluation report role")
        report = _load_report(root, path, pin, manifest, manifest_sha, role)
        entries[role] = {"path": path, "sha256": pin, "status": _status(role, report, manifest)}
        loaded[role] = report
    if "candidate" in loaded:
        if "cost" in loaded:
            require(loaded["cost"]["receipt_index_sha256"] == loaded["candidate"]["receipt_index_sha256"],
                    "cost report used different verified executions")
        if "comparison" in loaded:
            require(loaded["comparison"]["reviewer_report_sha256"] == entries["candidate"]["sha256"],
                    "comparison report used a different candidate report")
    if "labels" in loaded and "comparison" in loaded:
        require(loaded["labels"]["plan_sha256"] == loaded["comparison"].get("plan_sha256"),
                "label and comparison reports use different blinded plans")
    missing = [role for role in REPORTS if role not in entries]
    document = {
        "schema_version": 1, "classification": manifest["classification"], "manifest_sha256": manifest_sha,
        "acceptance_profile": manifest.get("acceptance_profile", CUSTOM_PROFILE),
        "wheel_sha256": manifest.get("wheel", {}).get("sha256"), "reports": entries, "missing_reports": missing,
        "review_packet_complete": not missing, "release_qualified": False,
    }
    address = write_document(private_path(root, output), document)
    return address, document["review_packet_complete"]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", required=True, type=Path)
    for name in ("manifest", "manifest-sha256", "out"):
        parser.add_argument(f"--{name}", required=True)
    parser.add_argument("--report", action="append", nargs=3, default=[], metavar=("ROLE", "PATH", "SHA256"))
    args = parser.parse_args()
    try:
        address, complete = assemble(private_root(args.root), manifest_path=args.manifest,
                                     manifest_sha=args.manifest_sha256, reports=args.report, output=args.out)
        print(address)
        return 0 if complete else 1
    except (VerifyAnythingError, OSError) as error:
        print(f"reviewer packet: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
