import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest

from benchmarks import candidate_install_summary as summary


class CandidateInstallSummaryTests(unittest.TestCase):
    def test_unavailable_intel_extras_and_missing_rows_are_explicit(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            args = SimpleNamespace(root=root, version="0.1.0a9", commit="a" * 40, ci_run="123",
                                   harness_commit="b" * 40, wheel_sha256="c" * 64,
                                   source_sha256="d" * 64, intel_source_probe=False)
            row = root / "candidate-install-macos-15-intel-3.12"
            row.mkdir()
            (row / "candidate-identity.json").write_text(json.dumps({
                "source_commit": args.commit, "source_ci_run": args.ci_run,
                "wheel_sha256": args.wheel_sha256, "harness_commit": args.harness_commit,
            }))
            verdicts = ("ACCEPTED", "REJECTED", "INCONCLUSIVE")
            cases = [{"expected": verdict, "verdict": verdict, "run_id": digit * 64, "mandatory_checks": []}
                     for digit, verdict in zip("abc", verdicts, strict=True)]
            demo = {"synthetic": True, "passed": True, "cases": cases}
            steps = [{"name": "save_demo_evidence", "status": "PASS", "exit_code": 0, "stdout": json.dumps(demo)}]
            for code, case in enumerate(cases):
                replay = {"verdict": case["verdict"], "checks": [], "provenance": {
                    "observer": "evidence-replay/v1", "source_run_id": case["run_id"],
                }}
                steps.append({"name": f"replay_demo_{case['verdict'].lower()}", "status": "PASS",
                              "exit_code": code, "stdout": json.dumps(replay)})
            automatic = demo | {"cases": [case | {"replay": {
                "source_run_id": case["run_id"], "verdict": case["verdict"], "matched": True,
            }} for case in cases]}
            steps.append({"name": "verify_demo_with_replay", "status": "PASS", "exit_code": 0,
                          "stdout": json.dumps(automatic)})
            install = {
                "expected_version": args.version, "expected_core_wheel_sha256": args.wheel_sha256,
                "core_wheel": {"sha256": args.wheel_sha256}, "passed": True, "attempts_requested": 1,
                "attempts": [{"passed": True, "steps": steps}], "by_step": {"verify_demo_with_replay": {"samples": 1}},
                "host": {"system": "Darwin", "machine": "x86_64", "benchmark_python": "3.12.10"},
            }
            (row / "install-replay.json").write_text(json.dumps(install))
            extras = {
                "version": args.version, "wheel_sha256": args.wheel_sha256, "source_sha256": args.source_sha256,
                "python": "3.12.10", "system": "Darwin", "machine": "x86_64", "extras_scope": "no-pinned-wheel",
                "unavailable_dependency": "cryptography", "passed": False, "tests": 0, "skipped": 0,
            }
            (row / "extras-results.json").write_text(json.dumps(extras))
            report = summary.summarize(args)
            self.assertEqual((report["core_passed"], report["extras_passed"], report["extras_unavailable"]), (1, 0, 1))
            self.assertEqual(sum(item["core"] == "MISSING" for item in report["configurations"]), 15)
            self.assertFalse(report["receipts_complete"])
            self.assertFalse(report["all_extras_passed"])
            for changed_steps in (
                steps[:-1],
                [steps[0], steps[1] | {"exit_code": 1}, *steps[2:]],
                [*steps[:-1], steps[-1] | {"stdout": steps[-1]["stdout"].replace(
                    '"source_run_id": "' + "b" * 64, '"source_run_id": "' + "c" * 64,
                )}],
            ):
                modified = install | {"attempts": [{"passed": True, "steps": changed_steps}]}
                (row / "install-replay.json").write_text(json.dumps(modified))
                with self.assertRaisesRegex(ValueError, "invalid successful core replay"):
                    summary.summarize(args)
            (row / "install-replay.json").write_text(json.dumps(install))
            args.intel_source_probe = True
            with self.assertRaisesRegex(ValueError, "unexpected pinned dependency omission"):
                summary.summarize(args)
            source_build = extras | {"extras_scope": "intel-source-probe", "passed": True, "tests": 30}
            (row / "extras-results.json").write_text(json.dumps(source_build))
            self.assertEqual(summary.summarize(args)["extras_tests_passed"], 30)
            (row / "extras-results.json").write_text(json.dumps(source_build | {"source_sha256": "0" * 64}))
            with self.assertRaisesRegex(ValueError, "extras report differs"):
                summary.summarize(args)
