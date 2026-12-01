"""Exercise how pinned study decisions are combined for a selected release profile."""

from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from verify_anything import VerifyAnythingError
from verify_anything.common import read_json

from benchmarks.release_studies import write_status
from benchmarks.reviewer_manifest import write_document


class ReleaseStudiesTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.request = {"schema_version": 2, "wheel_sha256": "a" * 64,
                        "protected_acceptance_profile": "research-v1"}
        self.onboarding = {"declared_decision": "ACCEPT", "classification": "observer-recorded",
                           "acceptance_declared": True, "wheel_sha256": self.request["wheel_sha256"]}
        self.protected = {"declared_decision": "ACCEPT", "classification": "reviewer-held",
                          "acceptance_declared": True, "wheel_sha256": self.request["wheel_sha256"],
                          "acceptance_profile": "mvp"}
        for role, record, files in (
            ("onboarding", self.onboarding, {"plan": "plan.json", "observations": "obs.json",
                                            "report": "report.json", "review": "review.json"}),
            ("protected", self.protected, {"manifest": "manifest.json", "packet": "packet.json",
                                           "review": "review.json"}),
        ):
            directory = self.root / role
            directory.mkdir(mode=0o700)
            pin = write_document(directory / "decision.json", record)
            self.request[role] = {"root": role, "record": "decision.json", "record_sha256": pin} | files

    def status(self, request, output):
        request_path = f"request-{output}"
        request_sha = write_document(self.root / request_path, request)
        # The replay checks have separate integration tests. Use controlled
        # decision documents here to exercise the request and scoring boundary.
        with (patch("benchmarks.onboarding_review.evaluate_review", return_value=self.onboarding),
              patch("benchmarks.reviewer_decision.evaluate_review", return_value=self.protected)):
            _, matches = write_status(self.root, request_path=request_path, request_sha=request_sha, output=output)
        return matches, read_json((self.root / output).read_bytes())

    def test_mvp_declaration_cannot_satisfy_research_v1_request(self):
        accepted, report = self.status(self.request, "research.json")
        self.assertFalse(accepted)
        self.assertFalse(report["study_acceptances_declared"])
        self.assertTrue(report["studies"]["protected"]["acceptance_declared"])
        self.assertFalse(report["protected_profile_matches"])
        self.assertEqual(report["protected_acceptance_profile"], "research-v1")
        self.assertEqual(report["studies"]["protected"]["acceptance_profile"], "mvp")
        self.assertFalse(report["release_qualified"])

    def test_matching_profile_keeps_acceptances_and_missing_study_stays_pending(self):
        request = self.request | {"protected_acceptance_profile": "mvp"}
        accepted, report = self.status(request, "mvp.json")
        self.assertTrue(accepted)
        self.assertTrue(report["protected_profile_matches"])
        self.assertFalse(report["independence_verified"])
        omitted = {key: value for key, value in request.items() if key != "protected"}
        accepted, report = self.status(omitted, "missing.json")
        self.assertFalse(accepted)
        self.assertFalse(report["protected_profile_matches"])
        self.assertEqual(report["studies"]["protected"]["decision"], "MISSING")

    def test_legacy_request_and_unsupported_profile(self):
        legacy = {key: value for key, value in self.request.items() if key != "protected_acceptance_profile"}
        accepted, report = self.status(legacy | {"schema_version": 1}, "legacy.json")
        self.assertTrue(accepted)
        self.assertEqual(report["schema_version"], 1)
        self.assertNotIn("protected_profile_matches", report)

        with self.assertRaisesRegex(VerifyAnythingError, "unsupported protected acceptance profile"):
            self.status(self.request | {"protected_acceptance_profile": "custom"}, "unsupported.json")
        self.assertFalse((self.root / "unsupported.json").exists())
