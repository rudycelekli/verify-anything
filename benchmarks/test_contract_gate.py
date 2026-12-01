import unittest
from pathlib import Path
from unittest.mock import patch

from benchmarks import contract_gate


class ContractGateBenchmarkTests(unittest.TestCase):
    def test_oracle_rejects_a_swapped_receipt_even_with_correct_aggregates(self):
        changed, unchanged = "a" * 64, "b" * 64
        expected = [(changed, "ACCEPTED", "REJECTED"), (unchanged, "REJECTED", "REJECTED")]
        report = {
            "runs_requested": 2, "runs_compared": 2, "runs_unavailable": 0,
            "gate": {"policy": "preserve-verdicts", "status": "FAIL", "verdicts_changed": 1},
            "transitions": {
                old: {new: int(old != "INCONCLUSIVE" and new == "REJECTED") for new in contract_gate.VERDICTS}
                for old in contract_gate.VERDICTS
            },
            "comparisons": [
                {"source_run_id": run_id, "original": {"verdict": old}, "proposed": {"verdict": new}}
                for run_id, old, new in expected
            ],
        }
        args = (["python"], Path("evidence"), Path("proposal.json"), expected, "FAIL", 1)
        with patch.object(contract_gate, "run", return_value=contract_gate.encode(report)):
            self.assertEqual(contract_gate.measure(*args)["changed"], 1)
        report["comparisons"][0]["source_run_id"] = unchanged
        report["comparisons"][1]["source_run_id"] = changed
        with patch.object(contract_gate, "run", return_value=contract_gate.encode(report)):
            with self.assertRaisesRegex(ValueError, "synthetic oracle"):
                contract_gate.measure(*args)
