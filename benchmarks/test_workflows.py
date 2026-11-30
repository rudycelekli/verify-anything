"""Regression checks for the authored workflow benchmark and paired baselines."""

from collections import Counter
import unittest

from benchmarks.run import canonical
from benchmarks.workflow_run import describe_corpus, evaluate
from benchmarks.workflows import workflows


class WorkflowBenchmarkTests(unittest.TestCase):
    def test_frozen_manifest_and_coverage(self):
        corpus = workflows()
        self.assertEqual(Counter(workflow.family for workflow in corpus), {
            "software": 2, "data": 2, "filesystem": 2,
        })
        self.assertEqual(len({workflow.id for workflow in corpus}), 6)
        self.assertEqual(canonical(describe_corpus(corpus)), canonical(describe_corpus(workflows())))
        for workflow in corpus:
            with self.subTest(workflow=workflow.id):
                self.assertEqual(Counter(variant.expected for variant in workflow.variants), {
                    "ACCEPTED": 2, "REJECTED": 3, "INCONCLUSIVE": 1,
                })
                valid, alternative = workflow.variants[:2]
                self.assertNotEqual(valid.after, alternative.after)
                self.assertEqual(len({variant.id for variant in workflow.variants}), 6)

    def test_authored_matrix_against_paired_baselines(self):
        report, exit_code = evaluate(workflows(), None)
        self.assertEqual(exit_code, 0)
        self.assertEqual(report["cases"], 36)
        sdk = report["methods"]["verify_anything"]
        visible = report["methods"]["visible_workflow_tests"]
        reference = report["methods"]["deterministic_reference"]
        self.assertEqual(sdk["confusion"], reference["confusion"])
        self.assertEqual(sdk["confusion"]["REJECTED"]["ACCEPTED"], 0)
        self.assertEqual(visible["confusion"]["REJECTED"]["REJECTED"], 7)
        self.assertEqual(visible["confusion"]["REJECTED"]["ACCEPTED"], 11)
        self.assertEqual(visible["confusion"]["INCONCLUSIVE"]["ACCEPTED"], 6)

    def test_sdk_observes_persistent_scope_failure(self):
        case = "flag-rollout/access-drift"
        report, exit_code = evaluate(workflows(), case)
        self.assertEqual(exit_code, 0)
        self.assertEqual(report["case"]["id"], case)
        result = report["case"]["methods"]["verify_anything"]
        self.assertEqual(result["verdict"], "REJECTED")
        self.assertIn(
            {"id": "@allowed_changes", "status": "FAIL", "code": "unexpected_changes"},
            result["check_results"],
        )


if __name__ == "__main__":
    unittest.main()
