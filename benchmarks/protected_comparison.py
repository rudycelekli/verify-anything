"""Join independently pinned baseline outcomes to reviewer-only verdict labels."""

import argparse
from collections import Counter
from pathlib import Path
import re
from secrets import SystemRandom, token_hex
import sys

from verify_anything.common import digest, fields, read_json, sha256

from .reviewer import BOOTSTRAP_REPLICATES, METHOD
from .reviewer_manifest import load_frozen, private_path, private_root, read_bytes, require, write_document
from .run import canonical, confusion_for, paired_comparison, probabilities, rate, summary, timings


BASELINES = ("task_tests", "independent_reference", "model_judge")
VERDICTS = ("ACCEPTED", "REJECTED", "INCONCLUSIVE", "ERROR")
METHOD_PINS = ("implementation_sha256", "protocol_sha256")
ERROR_KINDS = ("timeout", "execution-failed", "invalid-output", "unavailable", "not-run", "interrupted")
UNTIMED_ERRORS = ("not-run", "interrupted")
COMPARISON_REPORT_SCHEMAS = (1, 2, 3, 4)
ANSWER_STATES = ("correct", "incorrect", "no_verdict")
COVERAGE_GROUPS = ("overall", *VERDICTS[:-1])


def _read(root, path, identity):
    require(digest(identity), "a pinned SHA-256 is required")
    payload = read_bytes(private_path(root, path))
    require(sha256(payload) == identity, "comparison document SHA-256 differs from its pin")
    return read_json(payload)


def _methods(document):
    fields(document, BASELINES)
    for pins in document.values():
        fields(pins, METHOD_PINS)
        require(all(digest(pins[name]) for name in METHOD_PINS), "invalid baseline method SHA-256")
    return document


def _coverage_policy(document):
    fields(document, (), BASELINES)
    require(bool(document), "coverage policy must name a baseline")
    for limits in document.values():
        fields(limits, (), COVERAGE_GROUPS)
        require(limits and all(type(value) is int and 1 <= value <= 100 for value in limits.values()),
                "baseline coverage floors must be integer percentages from 1 to 100")
    return document


def _validate_coverage_groups(policy, manifest):
    represented = {"overall", *(case["expected"] for case in manifest["cases"])}
    require(all(limits.keys() <= represented for limits in policy.values()),
            "baseline coverage floor names a label absent from the frozen suite")


def _input_pins(case):
    return {name: case[name]["sha256"] for name in ("contract", "before", "after")}


def _case_pins(manifest):
    return {sha256(canonical(_input_pins(case))): case for case in manifest["cases"]}


def prepare_plan(root, manifest, manifest_sha, methods, output, *, coverage=None):
    cases = []
    for input_sha, case in _case_pins(manifest).items():
        cases.append({"id": token_hex(16), "input_sha256": input_sha, "input": _input_pins(case)})
    SystemRandom().shuffle(cases)
    plan = {
        "schema_version": 1, "manifest_sha256": manifest_sha,
        "methods": _methods(read_json(read_bytes(private_path(root, methods)))), "cases": cases,
    }
    if coverage is not None:
        policy = _coverage_policy(read_json(read_bytes(private_path(root, coverage))))
        _validate_coverage_groups(policy, manifest)
        plan["minimum_verdict_coverage"] = policy
    return write_document(private_path(root, output), plan)


def _packet_cases(plan):
    fields(plan, ("schema_version", "manifest_sha256", "methods", "cases"), ("minimum_verdict_coverage",))
    require(type(plan["schema_version"]) is int and plan["schema_version"] == 1
            and digest(plan["manifest_sha256"]), "invalid comparison plan identity")
    _methods(plan["methods"])
    if "minimum_verdict_coverage" in plan:
        _coverage_policy(plan["minimum_verdict_coverage"])
    identifiers = {}
    seen_inputs = set()
    require(type(plan["cases"]) is list and plan["cases"], "comparison plan cases must be a nonempty list")
    for row in plan["cases"]:
        fields(row, ("id", "input_sha256", "input"))
        identifier, input_sha = row["id"], row["input_sha256"]
        require(type(identifier) is str and re.fullmatch(r"[0-9a-f]{32}", identifier)
                and identifier not in identifiers, "invalid or repeated comparison ID")
        pins = row["input"]
        fields(pins, ("contract", "before", "after"))
        require(all(digest(pin) for pin in pins.values()) and input_sha == sha256(canonical(pins)),
                "invalid comparison input identity")
        require(input_sha not in seen_inputs, "repeated comparison input")
        seen_inputs.add(input_sha)
        identifiers[identifier] = row
    return identifiers


def _plan_cases(plan, manifest, manifest_sha):
    packet = _packet_cases(plan)
    require(plan["manifest_sha256"] == manifest_sha, "comparison plan refers to a different manifest")
    _validate_coverage_groups(plan.get("minimum_verdict_coverage", {}), manifest)
    originals = _case_pins(manifest)
    identifiers = {}
    for identifier, row in packet.items():
        input_sha = row["input_sha256"]
        require(input_sha in originals, "unknown comparison input")
        original = originals.pop(input_sha)
        require(row["input"] == _input_pins(original), "comparison input differs from the frozen case")
        identifiers[identifier] = (original, input_sha)
    require(not originals, "comparison plan omits frozen cases")
    return identifiers


def _observation(row):
    verdict, elapsed = row["verdict"], row["elapsed_ns"]
    require(verdict in VERDICTS and type(elapsed) is int and elapsed >= 0, "invalid observed verdict or duration")
    result = {"verdict": verdict, "elapsed_ns": elapsed}
    if "error_kind" in row:
        kind = row["error_kind"]
        require(verdict == "ERROR" and kind in ERROR_KINDS, "invalid baseline error kind")
        require(kind not in UNTIMED_ERRORS or elapsed == 0, "an unattempted or interrupted baseline cannot report runtime")
        result["error_kind"] = kind
    return result


def _baseline(document, plan, plan_sha, cases):
    fields(document, ("schema_version", "plan_sha256", "method", *METHOD_PINS, "observations"))
    require(type(document["schema_version"]) is int and document["schema_version"] == 1
            and document["plan_sha256"] == plan_sha, "baseline refers to a different comparison plan")
    method = document["method"]
    require(method in BASELINES, "unknown baseline method")
    require(all(document[name] == plan["methods"][method][name] for name in METHOD_PINS),
            "baseline implementation or protocol differs from its preregistered pin")
    require(type(document["observations"]) is list, "baseline observations must be a list")
    rows = {}
    for row in document["observations"]:
        fields(row, ("id", "input_sha256", "verdict", "elapsed_ns"), ("error_kind",))
        identifier = row["id"]
        require(type(identifier) is str and identifier in cases and identifier not in rows,
                "unknown or repeated baseline case")
        require(row["input_sha256"] == cases[identifier][1], "baseline input identity differs")
        rows[identifier] = _observation(row)
    require(rows.keys() == cases.keys(), "baseline omits cases from the comparison plan")
    return method, rows


def _method_report(rows, method):
    outcomes = [row["methods"][method] for row in rows]
    errors = Counter(item.get("error_kind", "unspecified") for item in outcomes if item["verdict"] == "ERROR")
    timed = [item for item in outcomes if item.get("error_kind") not in UNTIMED_ERRORS]
    return summary(rows, method, bootstrap=BOOTSTRAP_REPLICATES) | {
        "time": timings([item["elapsed_ns"] for item in timed]),
        "execution": {
            "cases": len(outcomes), "verdicts_returned": len(outcomes) - errors.total(), "errors": dict(errors),
            "error_time": timings([item["elapsed_ns"] for item in timed if item["verdict"] == "ERROR"]),
        },
    }


def _answer_state(row, method):
    verdict = row["methods"][method]["verdict"]
    if verdict == "ERROR":
        return "no_verdict"
    return "correct" if verdict == row["expected"] else "incorrect"


def _metric_contributions(partitions, baseline):
    counts = {
        name: (probabilities(confusion_for(rows, "verify_anything")), probabilities(confusion_for(rows, baseline)))
        for name, rows in partitions.items()
    }
    contributions = {}
    for metric in counts["both_returned"][0]:
        total = sum(candidate[metric][1] for candidate, _ in counts.values())
        slices = {}
        for name, (candidate, other) in counts.items():
            events, observations = candidate[metric]
            baseline_events, _ = other[metric]
            slices[name] = {
                "observations": observations, "verify_anything_events": events, "baseline_events": baseline_events,
                "contribution_to_all_case_delta": rate(events - baseline_events, total),
            }
        contributions[metric] = slices
    return contributions


def _paired_report(rows, baseline, *, schema_version):
    matched = [
        row for row in rows
        if row["methods"]["verify_anything"]["verdict"] == row["methods"][baseline]["verdict"] == row["expected"]
    ]
    report = paired_comparison(rows, baseline, bootstrap=BOOTSTRAP_REPLICATES) | {
        "time_on_same_correct_cases": {
            method: timings([row["methods"][method]["elapsed_ns"] for row in matched])
            for method in ("verify_anything", baseline)
        },
    }
    if schema_version >= 3:
        states = Counter((_answer_state(row, "verify_anything"), _answer_state(row, baseline)) for row in rows)
        jointly_returned, missing_verdict = [], []
        for row in rows:
            if all(row["methods"][method]["verdict"] != "ERROR" for method in ("verify_anything", baseline)):
                jointly_returned.append(row)
            else:
                missing_verdict.append(row)
        report["answer_states"] = {
            candidate: {other: states[candidate, other] for other in ANSWER_STATES} for candidate in ANSWER_STATES
        }
        report["both_returned"] = {"case_count": len(jointly_returned), **paired_comparison(jointly_returned, baseline)}
        if schema_version >= 4:
            report["paired_metric_contributions"] = _metric_contributions(
                {"both_returned": jointly_returned, "missing_verdict": missing_verdict}, baseline,
            )
    return report


def _summaries(rows, *, schema_version):
    return {
        "case_count": len(rows),
        "methods": {name: _method_report(rows, name) for name in ("verify_anything", *BASELINES)},
        "paired": {name: _paired_report(rows, name, schema_version=schema_version) for name in BASELINES},
    }


def coverage_requirements(cases, policy):
    totals = Counter(case["expected"] for case in cases)
    totals["overall"] = len(cases)
    return {
        method: {
            group: {"minimum_percent": floor, "cases": totals[group], "minimum_verdicts": (floor * totals[group] + 99) // 100}
            for group, floor in limits.items()
        }
        for method, limits in policy.items()
    }


def _coverage_results(rows, policy):
    report = {}
    for method, limits in coverage_requirements(rows, policy).items():
        returned = Counter(row["expected"] for row in rows if row["methods"][method]["verdict"] != "ERROR")
        returned["overall"] = returned.total()
        report[method] = {}
        for group, demand in limits.items():
            count = returned[group]
            report[method][group] = {
                "minimum_percent": demand["minimum_percent"], "verdicts_returned": count, "cases": demand["cases"],
                "status": "PASS" if count >= demand["minimum_verdicts"] else "FAIL",
            }
    return report


def build_comparison(root, *, manifest, manifest_sha, plan_path, plan_sha, candidate_path, candidate_sha, baselines,
                     schema_version=COMPARISON_REPORT_SCHEMAS[-1]):
    require(type(schema_version) is int and schema_version in COMPARISON_REPORT_SCHEMAS,
            "invalid protected comparison report schema")
    plan = _read(root, plan_path, plan_sha)
    cases = _plan_cases(plan, manifest, manifest_sha)
    candidate = _read(root, candidate_path, candidate_sha)
    require(type(candidate) is dict and type(candidate.get("observations")) is list, "invalid reviewer report")
    require(candidate.get("manifest_sha256") == manifest_sha and
            candidate.get("wheel_sha256") == manifest.get("wheel", {}).get("sha256"),
            "reviewer report uses a different manifest or wheel")
    candidate_rows = {row["id"]: row for row in candidate["observations"]}
    require(len(candidate_rows) == len(candidate["observations"]) and
            candidate_rows.keys() == {case["id"] for case, _ in cases.values()},
            "reviewer report cases differ from the comparison plan")
    methods = {}
    for path, identity in baselines:
        method, rows = _baseline(_read(root, path, identity), plan, plan_sha, cases)
        require(method not in methods, "repeated baseline method")
        methods[method] = (identity, rows)
    require(methods.keys() == set(BASELINES), "a baseline report is required for each preregistered method")

    rows = []
    for identifier, (case, _) in cases.items():
        candidate_row = candidate_rows[case["id"]]
        require(candidate_row["expected"] == case["expected"], "reviewer report label differs from frozen case")
        rows.append({
            "id": identifier, "expected": case["expected"], "template": case["group"], "risk": case["risk"],
            **({"family": case["family"]} if schema_version >= 2 else {}),
            "methods": {"verify_anything": _observation(candidate_row["methods"][METHOD]),
                        **{name: values[identifier] for name, (_, values) in methods.items()}},
        })
    report = {
        "schema_version": schema_version, "classification": manifest["classification"], "manifest_sha256": manifest_sha,
        "plan_sha256": plan_sha, "reviewer_report_sha256": candidate_sha,
        "wheel_sha256": candidate.get("wheel_sha256"),
        "baseline_sha256": {name: identity for name, (identity, _) in methods.items()},
        **_summaries(rows, schema_version=schema_version),
        "observations": rows, "release_qualified": False,
    }
    if "minimum_verdict_coverage" in plan:
        report["baseline_coverage"] = _coverage_results(rows, plan["minimum_verdict_coverage"])
    if schema_version >= 2:
        for dimension in ("family", "risk"):
            buckets = {}
            for row in rows:
                buckets.setdefault(row[dimension], []).append(row)
            report[f"by_{dimension}"] = {
                label: _summaries(subset, schema_version=schema_version) for label, subset in buckets.items()
            }
    return report


def compare(root, *, output, **inputs):
    return write_document(private_path(root, output), build_comparison(root, **inputs))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", required=True, type=Path)
    parser.add_argument("--manifest", required=True)
    parser.add_argument("--manifest-sha256", required=True)
    commands = parser.add_subparsers(dest="command", required=True)
    prepare = commands.add_parser("plan")
    prepare.add_argument("--methods", required=True)
    prepare.add_argument("--coverage", help="private JSON document with baseline verdict coverage floors")
    prepare.add_argument("--out", required=True)
    scoring = commands.add_parser("compare")
    for name in ("plan", "plan-sha256", "candidate", "candidate-sha256", "out"):
        scoring.add_argument(f"--{name}", required=True)
    scoring.add_argument("--baseline", action="append", nargs=2, required=True, metavar=("PATH", "SHA256"))
    args = parser.parse_args()
    try:
        root = private_root(args.root)
        manifest = load_frozen(root, args.manifest, args.manifest_sha256)
        if args.command == "plan":
            address = prepare_plan(root, manifest, args.manifest_sha256, args.methods, args.out, coverage=args.coverage)
        else:
            address = compare(root, manifest=manifest, manifest_sha=args.manifest_sha256,
                              plan_path=args.plan, plan_sha=args.plan_sha256, candidate_path=args.candidate,
                              candidate_sha=args.candidate_sha256, baselines=args.baseline, output=args.out)
        print(address)
        return 0
    except (KeyError, TypeError, ValueError, OSError) as error:
        print(f"protected comparison: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
