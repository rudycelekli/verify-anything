"""Synthetic tests for frozen cohorts and first-use evidence accounting."""

from pathlib import Path
import platform
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from verify_anything import EvidenceStore, VerifyAnythingError, __version__
from verify_anything.common import read_json
from verify_anything.demo import run_demo

from benchmarks.onboarding_study import freeze_plan, score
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

    def installation(self, participant, environment=None):
        directory = self.root / "install-reports"
        directory.mkdir(exist_ok=True)
        return write_document(directory / f"{participant}.json", {
            "version": "1",
            "install": [{
                "metadata": {"name": "verify-anything", "version": __version__},
                "requested": True,
                "is_yanked": False,
                "download_info": {"archive_info": {"hashes": {"sha256": self.wheel_sha}}},
            }],
            "environment": environment or {
                "python_full_version": platform.python_version(), "platform_system": platform.system(),
            },
        })

    def replay_output(self, row, **overrides):
        participant = row["participant"]
        store = EvidenceStore(self.root / "evidence" / participant)
        directory = self.root / "replay-outputs"
        directory.mkdir(exist_ok=True)
        pin = write_document(directory / f"{participant}.json", store.replay(row["run_id"]).to_dict() | overrides)
        return row | {"replay_output_sha256": pin}

    def write_plan(self, path, roster, classification):
        return write_document(self.root / path, {
            "schema_version": 1, "study_id": "synthetic", "classification": classification,
            "delivery_route": "supplied-wheel", "wheel": {"path": "test.whl", "sha256": self.wheel_sha},
            "roster": [{"participant": name, "platform": self.platform} for name in roster],
        })

    def report(self, roster, rows, *, classification="synthetic-validation", plan_sha=None):
        if plan_sha is None:
            plan_sha = self.write_plan("plan.json", roster, classification)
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

    def test_observed_completions_require_pinned_installation_reports(self):
        valid = self.installation("observed")
        wrong_host = self.installation("wrong-host", {
            "python_full_version": platform.python_version(),
            "platform_system": "Darwin" if platform.system() == "Linux" else "Linux",
        })
        self.installation("changed")
        rows = [
            self.attempt("observed", install_report_sha256=valid),
            self.attempt("missing-install"),
            self.attempt("wrong-host", install_report_sha256=wrong_host),
            self.attempt("changed", install_report_sha256="0" * 64),
        ]
        report = self.report([row["participant"] for row in rows], rows, classification="observer-recorded")
        self.assertEqual(report["participant_outcomes"], {
            "observed": "success", "missing-install": "install_unverified",
            "wrong-host": "install_unverified", "changed": "install_unverified",
        })

    def test_freeze_pins_protocol_and_excludes_pre_registration_receipts(self):
        roster = ["early", "on-time"]
        self.write_plan("draft.json", roster, "observer-recorded")
        protocol = self.root / "quick-start.md"
        protocol.write_text("Install the approved wheel and replay the accepted demo.\n")
        early = self.attempt("early", install_report_sha256=self.installation("early"))
        with patch("benchmarks.onboarding_study.verify_installed_wheel"):
            pin = freeze_plan(self.root, draft="draft.json", protocol=protocol.name, out="plan.json")
            with self.assertRaises(FileExistsError):
                freeze_plan(self.root, draft="draft.json", protocol=protocol.name, out="plan.json")
        on_time = self.replay_output(self.attempt("on-time", install_report_sha256=self.installation("on-time")))
        report = self.report(roster, [early, on_time], plan_sha=pin)
        frozen = read_json((self.root / "plan.json").read_bytes())
        self.assertEqual(report["plan_frozen_at"], frozen["frozen_at"])
        self.assertEqual(report["protocol_sha256"], frozen["protocol"]["sha256"])
        self.assertEqual(report["participant_outcomes"], {"early": "receipt_time_unverified", "on-time": "success"})

        protocol.write_text("Changed instructions.\n")
        with self.assertRaisesRegex(VerifyAnythingError, "SHA-256 differs"):
            score(self.root, plan="plan.json", plan_sha=pin, observations="observations.json",
                  observations_sha="0" * 64, out="changed-report.json")
        self.assertFalse((self.root / "changed-report.json").exists())

    def test_replay_output_must_match_recomputed_result_and_appear_in_frozen_study(self):
        roster = ["matched", "changed-checks", "absent"]
        self.write_plan("draft.json", roster, "observer-recorded")
        (self.root / "protocol.md").write_text("Record the replay output.\n")
        with patch("benchmarks.onboarding_study.verify_installed_wheel"):
            pin = freeze_plan(self.root, draft="draft.json", protocol="protocol.md", out="plan.json")
        rows = [self.attempt(name, install_report_sha256=self.installation(name)) for name in roster]
        rows[0] = self.replay_output(rows[0])
        rows[1] = self.replay_output(rows[1], checks=[])
        report = self.report(roster, rows, plan_sha=pin)
        self.assertEqual(report["participant_outcomes"], {
            "matched": "success", "changed-checks": "replay_output_unverified", "absent": "replay_output_unverified",
        })

    def test_reused_evidence_is_rejected(self):
        first = self.attempt("p1")
        with self.assertRaisesRegex(VerifyAnythingError, "reused study evidence"):
            self.report(["p1", "p2"], [first, first | {"participant": "p2"}])
        self.assertFalse((self.root / "report.json").exists())
