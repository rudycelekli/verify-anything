"""Exercise the installed CLI, Docker candidate, evaluator, and evidence store together."""

import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from verify_anything import EvidenceStore, Verdict


@unittest.skipUnless(os.environ.get("VERIFY_ANYTHING_RUNNER_IMAGE"), "local candidate image not configured")
class RunnerInterfaceTests(unittest.TestCase):
    def test_cli_verifies_output_and_replays_exact_candidate_provenance(self):
        fixture = Path(__file__).resolve().parents[1] / "examples/software"
        image = os.environ["VERIFY_ANYTHING_RUNNER_IMAGE"]
        observer = os.environ.get("VERIFY_ANYTHING_RUNNER_OBSERVER_IMAGE", image)
        with TemporaryDirectory() as directory:
            argv = [
                sys.executable, "-m", "verify_anything.cli", "run", str(fixture / "contract.json"),
                "--before", str(fixture / "before"), "--image", image, "--observer-image", observer,
                "--docker", os.environ["VERIFY_ANYTHING_DOCKER"],
                "--socket", os.environ["VERIFY_ANYTHING_DOCKER_SOCKET"], "--exec", "/bin/sh",
                "--evidence-dir", directory, "--arg=-c",
            ]
            write_result = 'printf \'%s\\n\' \'{"feature_enabled":true,"protocol":2}\' > /out/settings.json'
            for code, script in ((0, write_result), (1, write_result + "; touch /out/unexpected.txt")):
                with self.subTest(exit_code=code):
                    checked = subprocess.run(
                        [*argv, f"--arg={script}"], capture_output=True, check=False, timeout=120,
                    )
                    self.assertEqual(checked.returncode, code, (checked.stdout, checked.stderr))
                    report = json.loads(checked.stdout)
                    self.assertEqual(report["provenance"]["candidate_image"], image)
                    self.assertEqual(report["provenance"]["candidate_observer_image"], observer)
                    self.assertEqual(report["provenance"]["candidate_status"], "completed")
                    store = EvidenceStore(directory)
                    self.assertEqual(store.read(report["run_id"])["result"]["provenance"], report["provenance"])
                    self.assertIs(store.replay(report["run_id"]).verdict, Verdict(report["verdict"]))
