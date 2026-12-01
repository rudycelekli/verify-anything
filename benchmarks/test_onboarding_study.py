"""Synthetic tests for frozen cohorts and first-use evidence accounting."""

from pathlib import Path
import platform
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from verify_anything import EvidenceStore, VerifyAnythingError
from verify_anything.common import read_json
from verify_anything.demo import run_demo

from benchmarks.onboarding_study import score
from benchmarks.reviewer_manifest import write_document


class OnboardingStudyTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.platform = {"Linux": "Linux", "Darwin": "macOS"}[platform.system()]
        self.wheel_sha = "a" * 64

    def attempt(self, participant, *, verdict="ACCEPTED", **overrides):
        store = EvidenceStore(self.root / "evidence" / participant)
        demo = run_demo(store=store)
        run_id = next(row["run_id"] for row in demo["cases"] if row["verdict"] == verdict)
        return {"participant": participant, "status": "completed", "assisted": False, "elapsed_seconds": 300,
                "python": platform.python_version(), "wheel_sha256": self.wheel_sha, "run_id": run_id} | overrides

    def report(self, roster, rows):
        plan_sha = write_document(self.root / "plan.json", {
            "schema_version": 1, "study_id": "synthetic", "classification": "synthetic-validation",
            "delivery_route": "supplied-wheel", "wheel": {"path": "test.whl", "sha256": self.wheel_sha},
            "roster": [{"participant": name, "platform": self.platform} for name in roster],
        })
        rows_sha = write_document(self.root / "observations.json", rows)
        with patch("benchmarks.onboarding_study.verify_installed_wheel"):
            score(self.root, plan="plan.json", plan_sha=plan_sha, observations="observations.json",
                  observations_sha=rows_sha, out="report.json")
        return read_json((self.root / "report.json").read_bytes())

    def test_keeps_all_preregistered_outcomes_in_denominator(self):
        rows = [
            self.attempt("on-time"), self.attempt("late", elapsed_seconds=300.01),
            self.attempt("assisted", assisted=True), self.attempt("rejected", verdict="REJECTED"),
            self.attempt("wrong-wheel", wheel_sha256="b" * 64), self.attempt("wrong-python", python="0"),
            {"participant": "abandoned", "status": "abandoned", "elapsed_seconds": 30, "assisted": False,
             "python": None, "wheel_sha256": None, "run_id": None, "failure_stage": "install"},
        ]
        report = self.report([row["participant"] for row in rows] + ["unobserved"], rows)
        result = report["platforms"][self.platform]
        self.assertEqual(result["attempts_preregistered"], 8)
        self.assertEqual(result["success_rate"], 1 / 8)
        self.assertEqual(result["outcomes"], {"success": 1, "late": 1, "assisted": 1, "replay_unverified": 2,
                                              "wheel_mismatch": 1, "abandoned": 1, "missing": 1})
        self.assertEqual(result["failure_stages"], {"install": 1})
        self.assertFalse(report["targets_met"])
        self.assertFalse(report["independence_verified"])

    def test_reused_evidence_is_rejected(self):
        first = self.attempt("p1")
        with self.assertRaisesRegex(VerifyAnythingError, "reused study evidence"):
            self.report(["p1", "p2"], [first, first | {"participant": "p2"}])
        self.assertFalse((self.root / "report.json").exists())
