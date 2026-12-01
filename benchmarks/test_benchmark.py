"""Tests for the public fixture generator and benchmark evaluator."""

from collections import Counter
import json
from math import isclose
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from verify_anything import Verdict

from benchmarks.corpus import generate_cases, manifest
from benchmarks.evaluator_audit import interventions, witness_manifest
from benchmarks.json_pointer_relations import evaluate
from benchmarks.run import (
    binomial_diagnostic, canonical, cluster_bootstrap, complete_receipt, paired_comparison, probabilities,
)


class BenchmarkTests(unittest.TestCase):
    def test_pointer_relations_reject_an_always_accept_evaluator(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            destination = root / "report.json"
            with patch("benchmarks.json_pointer_relations.verify", return_value=SimpleNamespace(verdict=Verdict.ACCEPTED)):
                self.assertFalse(evaluate(root / "manifest.json", destination))
            report = json.loads(destination.read_bytes())
            self.assertEqual(report["cases"], 192)
            self.assertEqual(report["matched"], 96)
            self.assertNotIn("remove-required-evidence", report["matched_by_transformation"])

    def test_manifest_and_reference(self):
        cases = generate_cases()
        self.assertEqual(
            Counter(case.kind for case in cases),
            {"valid": 100, "invalid": 100, "alternative": 30, "unverifiable": 60, "no-op": 10},
        )
        self.assertEqual(len({case.contract["id"] for case in cases}), 100)
        self.assertEqual(len({case.template for case in cases}), 10)
        self.assertEqual(len({case.id for case in cases}), len(cases))
        self.assertEqual(canonical(manifest(cases)), canonical(manifest(generate_cases())))
        for case in cases:
            with self.subTest(case=case.id):
                self.assertEqual(case.reference(), case.expected)

    def test_valid_alternatives_change_bytes_or_paths(self):
        cases = generate_cases()
        valid = {case.contract["id"]: case for case in cases if case.kind == "valid"}
        for alternative in (case for case in cases if case.kind == "alternative"):
            with self.subTest(case=alternative.id):
                self.assertNotEqual(alternative.after, valid[alternative.contract["id"]].after)

    def test_intervention_labels_and_manifest(self):
        groups = interventions(generate_cases())
        self.assertEqual(len(groups), 5)
        self.assertEqual(sum(len(group.cases) for group in groups), 210)
        self.assertEqual(
            canonical(witness_manifest(groups)),
            canonical(witness_manifest(interventions(generate_cases()))),
        )
        for group in groups:
            controls = [case for case in group.cases if case.expected == "ACCEPTED"]
            witnesses = [case for case in group.cases if case.expected != "ACCEPTED"]
            with self.subTest(operator=group.name):
                self.assertTrue(controls)
                self.assertTrue(witnesses)
                self.assertEqual(len({case.id for case in group.cases}), len(group.cases))
                for case in group.cases:
                    self.assertEqual(case.reference(), case.expected, case.id)

    def test_abstentions_keep_binary_denominators_and_errors_remain_visible(self):
        counts = Counter({
            ("REJECTED", "REJECTED"): 7,
            ("REJECTED", "ACCEPTED"): 1,
            ("REJECTED", "INCONCLUSIVE"): 2,
            ("ACCEPTED", "ACCEPTED"): 5,
            ("ACCEPTED", "REJECTED"): 1,
            ("ACCEPTED", "INCONCLUSIVE"): 3,
            ("ACCEPTED", "ERROR"): 1,
            ("INCONCLUSIVE", "ACCEPTED"): 1,
            ("INCONCLUSIVE", "INCONCLUSIVE"): 2,
        })
        self.assertEqual(probabilities(counts), {
            "false_acceptance": (1, 10),
            "false_rejection": (1, 10),
            "conclusive_coverage": (14, 20),
            "valid_acceptance_recall": (5, 10),
            "unverifiable_abstention": (2, 3),
        })

    def test_binomial_bound_closed_form_at_zero_events(self):
        total = 110
        result = binomial_diagnostic(0, total)
        self.assertTrue(isclose(result["upper_one_sided_95"], 1 - 0.05 ** (1 / total)))
        self.assertTrue(isclose(result["two_sided_95"][1], 1 - 0.025 ** (1 / total)))
        self.assertEqual(result["two_sided_95"][0], 0.0)
        self.assertIsNone(binomial_diagnostic(0, 0))

    def test_onboarding_design_separates_the_observed_target_from_certainty(self):
        from benchmarks.onboarding_design import assess

        current = assess(30, 0)
        self.assertTrue(current["hypothetical_rate_meets_target"])
        self.assertAlmostEqual(current["one_sided_exact_lower_95_if_independent"], 0.05 ** (1 / 30))
        self.assertEqual(current["minimum_attempts_at_fixed_unsuccessful_count_for_lower_bound"], 59)
        for unsuccessful, minimum in ((0, 59), (1, 93), (2, 124)):
            with self.subTest(unsuccessful=unsuccessful):
                current = assess(minimum, unsuccessful)
                self.assertEqual(current["minimum_attempts_at_fixed_unsuccessful_count_for_lower_bound"], minimum)
                self.assertGreaterEqual(current["one_sided_exact_lower_95_if_independent"], 0.95)
                previous = assess(minimum - 1, unsuccessful)
                self.assertLess(previous["one_sided_exact_lower_95_if_independent"], 0.95)

    def test_bootstrap_resamples_templates(self):
        rows = [
            {"template": template, "expected": "REJECTED", "methods": {"model": {"verdict": verdict}}}
            for template, verdict, count in (("first", "ACCEPTED", 30), ("second", "REJECTED", 10))
            for _ in range(count)
        ]
        result = cluster_bootstrap(rows, "model", 100)
        self.assertEqual(result["clusters"], 2)
        self.assertEqual(result["intervals"]["false_acceptance"], [0.0, 1.0])
        self.assertIsNone(result["intervals"]["false_rejection"])

    def test_paired_bootstrap_keeps_methods_and_dependent_cases_together(self):
        rows = [
            {"template": group, "expected": label, "methods": {
                "verify_anything": {"verdict": candidate}, "baseline": {"verdict": baseline},
                "identical": {"verdict": candidate},
            }}
            for group, label, candidate, baseline in (
                ("a", "REJECTED", "REJECTED", "ACCEPTED"),
                ("b", "REJECTED", "ACCEPTED", "REJECTED"),
                ("a", "ACCEPTED", "ACCEPTED", "REJECTED"),
            )
        ]
        report = paired_comparison(rows, "baseline", bootstrap=200)
        self.assertEqual(report, paired_comparison(list(reversed(rows)), "baseline", bootstrap=200))
        deltas = report["rate_delta_verify_anything_minus_baseline"]
        self.assertEqual(deltas["false_acceptance"], 0.0)
        self.assertIsNone(deltas["unverifiable_abstention"])
        diagnostics = report["paired_cluster_bootstrap_descriptive_only"]["metrics"]
        self.assertEqual(diagnostics["false_acceptance"]["interval"], [-1.0, 1.0])
        recall = diagnostics["valid_acceptance_recall"]
        self.assertEqual(recall["clusters_with_observations"], 1)
        self.assertLess(recall["defined_replicates"], 200)
        self.assertIsNone(recall["interval"])
        self.assertEqual(diagnostics["unverifiable_abstention"]["defined_replicates"], 0)
        identical = paired_comparison(rows, "identical", bootstrap=200)
        metric = identical["paired_cluster_bootstrap_descriptive_only"]["metrics"]["false_acceptance"]
        self.assertEqual(metric["interval"], [0.0, 0.0])

    def test_missing_proof_or_nonpassing_mandatory_check_invalidates_receipt(self):
        digest = "a" * 64
        result = {
            "contract": {"sha256": digest},
            "snapshots": {"before": digest, "after": digest},
            "environment": {"engine": "test"},
            "environment_sha256": digest,
            "provenance": {"observer": "test"},
            "started_at": "start",
            "finished_at": "finish",
            "checks": [{"version": "1", "status": "PASS", "mandatory": True}],
        }
        self.assertTrue(complete_receipt(result, digest))
        self.assertFalse(complete_receipt({**result, "missing_required_paths": ["receipt.txt"]}, digest))
        result["checks"][0]["status"] = "INCONCLUSIVE"
        self.assertFalse(complete_receipt(result, digest))


if __name__ == "__main__":
    unittest.main()
