from copy import deepcopy
import unittest

from benchmarks import release_qualification
from benchmarks.public_install_summary import PYTHONS, RUNNERS


class ReleaseQualificationTests(unittest.TestCase):
    def setUp(self):
        self.pins = {"commit": "a" * 40, "ci_run": "123", "harness": "b" * 40,
                     "version": "0.1.0a9", "wheel_sha": "c" * 64, "source_sha": "d" * 64}
        self.report = {
            "schema_version": 1, "scope": "automated-candidate-install-and-replay",
            "source_revision": self.pins["commit"], "source_ci_run": self.pins["ci_run"],
            "harness_revision": self.pins["harness"], "version": self.pins["version"],
            "wheel_sha256": self.pins["wheel_sha"], "source_sha256": self.pins["source_sha"],
            "core_passed": 16, "receipts_complete": True, "extras_passed": 12, "extras_unavailable": 4,
            "all_extras_passed": False,
            "configurations": [
                {"runner": runner, "system": system, "machine": machine, "python": f"{python}.1",
                 "python_minor": python, "core": "PASS",
                 "extras": "UNAVAILABLE" if runner == "macos-15-intel" else "PASS"}
                for runner, (system, machine) in RUNNERS.items() for python in PYTHONS
            ],
        }

    def test_available_and_unavailable_extras_are_counted_separately(self):
        self.assertEqual(release_qualification.validate(self.report, **self.pins), (12, 4))

    def test_rejects_other_artifacts_and_incomplete_or_substituted_configurations(self):
        for field in ("source_revision", "source_ci_run", "harness_revision", "wheel_sha256", "source_sha256"):
            with self.subTest(field=field), self.assertRaisesRegex(ValueError, "different"):
                release_qualification.validate(self.report | {field: "other"}, **self.pins)
        missing = deepcopy(self.report)
        missing["configurations"].pop()
        with self.assertRaisesRegex(ValueError, "incomplete"):
            release_qualification.validate(missing, **self.pins)
        substituted = deepcopy(self.report)
        substituted["configurations"][-1] = substituted["configurations"][0]
        with self.assertRaisesRegex(ValueError, "invalid clean install"):
            release_qualification.validate(substituted, **self.pins)
