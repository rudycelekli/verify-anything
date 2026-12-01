"""Audit the clean-install and optional-interface receipts for one candidate."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import re
import sys

from .onboarding import EXIT_CODES, canonical, check_demo, check_demo_replay, check_demo_with_replay
from .public_install_summary import PYTHONS, RUNNERS


def _read(path):
    raw = path.read_bytes()
    return json.loads(raw), sha256(raw).hexdigest()


def _verify_replays(attempt):
    steps = {}
    for step in attempt["steps"]:
        name = step["name"]
        if name in steps or step["status"] != "PASS":
            raise ValueError(f"duplicate or failed step in successful attempt: {name}")
        steps[name] = step

    def output(name, expected_exit=0):
        step = steps[name]
        if type(step["exit_code"]) is not int or step["exit_code"] != expected_exit:
            raise ValueError(f"unexpected exit code for {name}")
        return step["stdout"].encode()

    saved = check_demo(output("save_demo_evidence"), with_evidence=True)
    for case in saved["cases"]:
        verdict = case["verdict"]
        check_demo_replay(output(f"replay_demo_{verdict.lower()}", EXIT_CODES[verdict]), case)
    check_demo_with_replay(output("verify_demo_with_replay"))


def _report(args, runner, system, machine, python):
    folder = args.root / f"candidate-install-{runner}-{python}"
    row = {"runner": runner, "system": system, "machine": machine, "python_minor": python,
           "core": "MISSING", "extras": "MISSING" if args.source_sha256 else "NOT_REQUESTED"}
    if not folder.exists():
        return row
    identity, row["identity_sha256"] = _read(folder / "candidate-identity.json")
    expected = {"source_commit": args.commit, "source_ci_run": args.ci_run,
                "wheel_sha256": args.wheel_sha256, "harness_commit": args.harness_commit}
    if identity != expected:
        raise ValueError(f"{folder.name}: candidate identity differs from the selected build")
    install_path = folder / "install-replay.json"
    if install_path.exists():
        install, row["install_report_sha256"] = _read(install_path)
        host = install["host"]
        runtime = host["benchmark_python"]
        if (install["expected_version"] != args.version or install["expected_core_wheel_sha256"] != args.wheel_sha256
                or install["core_wheel"]["sha256"] != args.wheel_sha256
                or (host["system"], host["machine"]) != (system, machine)
                or type(runtime) is not str or not runtime.startswith(f"{python}.")
                or install["attempts_requested"] != 1 or len(install["attempts"]) != 1
                or type(install["passed"]) is not bool or install["attempts"][0]["passed"] is not install["passed"]):
            raise ValueError(f"{folder.name}: core report differs from its wheel or configuration")
        if install["passed"]:
            try:
                if install["by_step"]["verify_demo_with_replay"]["samples"] != 1:
                    raise ValueError("expected one automatic demo replay")
                _verify_replays(install["attempts"][0])
            except (AttributeError, KeyError, TypeError, ValueError) as error:
                raise ValueError(f"{folder.name}: invalid successful core replay: {error}") from error
        row["core"] = "PASS" if install["passed"] else "FAIL"
        row["python"] = runtime
    extras_path = folder / "extras-results.json"
    if args.source_sha256 and extras_path.exists():
        extras, row["extras_report_sha256"] = _read(extras_path)
        scope = extras["extras_scope"]
        if (extras["version"] != args.version or extras["wheel_sha256"] != args.wheel_sha256
                or extras["source_sha256"] != args.source_sha256
                or (extras["system"], extras["machine"]) != (system, machine)
                or extras["python"] != row.get("python") or type(extras["passed"]) is not bool
                or any(type(extras[key]) is not int or extras[key] < 0 for key in ("tests", "skipped"))):
            raise ValueError(f"{folder.name}: extras report differs from its wheel, source, or configuration")
        intel = system == "Darwin" and machine == "x86_64"
        if scope == "no-pinned-wheel":
            if (not intel or args.intel_source_probe or extras["passed"] or extras["tests"] or extras["skipped"]
                    or extras.get("unavailable_dependency") != "cryptography"):
                raise ValueError(f"{folder.name}: unexpected pinned dependency omission")
            row["extras"] = "UNAVAILABLE"
        elif scope in ("checked", "intel-source-probe"):
            if scope == "intel-source-probe" and not (intel and args.intel_source_probe):
                raise ValueError(f"{folder.name}: unexpected cryptography source build")
            row["extras"] = "PASS" if extras["passed"] and extras["tests"] > 0 and not extras["skipped"] else "FAIL"
        else:
            raise ValueError(f"{folder.name}: unknown extras testing scope")
        row.update({"extras_scope": scope, "extras_tests_passed": extras["tests"] if row["extras"] == "PASS" else 0})
    return row


def summarize(args):
    if (not re.fullmatch(r"[0-9a-f]{40}", args.commit) or not re.fullmatch(r"[0-9a-f]{40}", args.harness_commit)
            or not re.fullmatch(r"[0-9a-f]{64}", args.wheel_sha256)
            or (args.source_sha256 and not re.fullmatch(r"[0-9a-f]{64}", args.source_sha256))
            or not re.fullmatch(r"[1-9][0-9]*", args.ci_run)):
        raise ValueError("expected exact build, harness, and artifact pins")
    rows = [_report(args, runner, system, machine, python)
            for runner, (system, machine) in RUNNERS.items() for python in PYTHONS]
    complete = all(row["core"] == "PASS" and row["extras"] in {"PASS", "UNAVAILABLE", "NOT_REQUESTED"} for row in rows)
    return {
        "schema_version": 1, "scope": "automated-candidate-install-and-replay", "version": args.version,
        "source_revision": args.commit, "source_ci_run": args.ci_run, "harness_revision": args.harness_commit,
        "wheel_sha256": args.wheel_sha256, "source_sha256": args.source_sha256 or None,
        "receipts_complete": complete, "core_passed": sum(row["core"] == "PASS" for row in rows),
        "all_extras_passed": (all(row["extras"] == "PASS" for row in rows) if args.source_sha256 else None),
        "extras_passed": sum(row["extras"] == "PASS" for row in rows),
        "extras_unavailable": sum(row["extras"] == "UNAVAILABLE" for row in rows),
        "extras_tests_passed": sum(row.get("extras_tests_passed", 0) for row in rows), "configurations": rows,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("root", "out"):
        parser.add_argument(f"--{name}", required=True, type=Path)
    for name in ("commit", "ci-run", "harness-commit", "version", "wheel-sha256"):
        parser.add_argument(f"--{name}", required=True)
    parser.add_argument("--source-sha256", default="")
    parser.add_argument("--intel-source-probe", action="store_true")
    args = parser.parse_args()
    try:
        report = summarize(args)
        with args.out.open("xb") as out:
            out.write(canonical(report) + b"\n")
    except (OSError, ValueError, TypeError, KeyError) as error:
        print(f"candidate install summary: {error}", file=sys.stderr)
        return 2
    print(f"Core {report['core_passed']}/{len(report['configurations'])}. "
          f"Extras {report['extras_passed']} passed, {report['extras_unavailable']} unavailable.")
    return 0 if report["receipts_complete"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
