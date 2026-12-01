"""Installed command contracts for demo and portable evidence transfer."""

import importlib.util
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from verify_anything import Contract, EvidenceStore, attest_evidence, verify


class DemoCliTests(unittest.TestCase):
    def test_installed_demo_runs_all_three_verdicts(self):
        result = subprocess.run(
            [sys.executable, "-m", "verify_anything", "demo"], capture_output=True, check=False, timeout=10,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        demonstration = json.loads(result.stdout)
        self.assertTrue(demonstration["synthetic"])
        self.assertTrue(demonstration["passed"])
        self.assertEqual(
            [row["verdict"] for row in demonstration["cases"]],
            ["ACCEPTED", "REJECTED", "INCONCLUSIVE"],
        )
        self.assertTrue(all("run_id" not in row for row in demonstration["cases"]))

    def test_installed_demo_can_save_and_replay_each_verdict(self):
        with TemporaryDirectory() as temporary:
            store = Path(temporary) / "demo-evidence"

            def command(*args):
                return subprocess.run(
                    [sys.executable, "-m", "verify_anything", *args],
                    capture_output=True, check=False, timeout=10,
                )

            demo = command("demo", "--evidence-dir", str(store))
            self.assertEqual(demo.returncode, 0, demo.stderr)
            cases = json.loads(demo.stdout)["cases"]
            self.assertEqual(len({row["run_id"] for row in cases}), 3)
            for code, verdict in enumerate(("ACCEPTED", "REJECTED", "INCONCLUSIVE")):
                with self.subTest(verdict=verdict):
                    row = cases[code]
                    self.assertEqual(row["verdict"], verdict)
                    replay = command("replay", row["run_id"], "--evidence-dir", str(store))
                    self.assertEqual(replay.returncode, code, replay.stderr)
                    copied = json.loads(replay.stdout)
                    self.assertEqual(copied["verdict"], verdict)
                    self.assertEqual(copied["provenance"]["source_run_id"], row["run_id"])
                    self.assertEqual([check for check in copied["checks"] if check["mandatory"]],
                                     row["mandatory_checks"])

    def test_demo_reports_unavailable_store_as_inconclusive(self):
        with TemporaryDirectory() as temporary:
            store = Path(temporary) / "file"
            store.touch()
            result = subprocess.run(
                [sys.executable, "-m", "verify_anything", "demo", "--evidence-dir", str(store)],
                capture_output=True, check=False, timeout=10,
            )
            self.assertEqual(result.returncode, 2, result.stderr)
            outcome = json.loads(result.stdout)
            self.assertEqual(outcome["verdict"], "INCONCLUSIVE")
            self.assertEqual(outcome["error"]["code"], "DEMO_UNAVAILABLE")

    def test_demo_can_save_and_check_all_three_replays_in_one_invocation(self):
        with TemporaryDirectory() as temporary:
            store_path = Path(temporary) / "demo-evidence"
            result = subprocess.run(
                [sys.executable, "-m", "verify_anything", "demo", "--evidence-dir", str(store_path), "--replay"],
                capture_output=True, check=False, timeout=10,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            demonstration = json.loads(result.stdout)
            self.assertTrue(demonstration["passed"])
            self.assertEqual([row["verdict"] for row in demonstration["cases"]],
                             ["ACCEPTED", "REJECTED", "INCONCLUSIVE"])
            store = EvidenceStore(store_path)
            for row in demonstration["cases"]:
                self.assertEqual(row["replay"], {
                    "source_run_id": row["run_id"], "verdict": row["expected"], "matched": True,
                })
                self.assertEqual(store.replay(row["run_id"]).verdict.value, row["verdict"])

    def test_demo_replay_requires_an_evidence_directory(self):
        result = subprocess.run(
            [sys.executable, "-m", "verify_anything", "demo", "--replay"],
            capture_output=True, check=False, timeout=10,
        )
        self.assertEqual(result.returncode, 3, result.stderr)
        self.assertIn(b"requires --evidence-dir", result.stderr)


@unittest.skipUnless(importlib.util.find_spec("cryptography"), "optional signing extra is absent")
class PortableCliTests(unittest.TestCase):
    def test_portable_cli_requires_policy_choice_and_respects_revocation(self):
        from cryptography.hazmat.primitives import serialization
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

        with TemporaryDirectory() as temporary:
            directory = Path(temporary)
            store = EvidenceStore(directory / "local")
            fixture = Path(__file__).resolve().parents[1] / "examples/data"
            result = verify(
                Contract.load(fixture / "contract.json"), before=fixture / "before", after=fixture / "after",
            )
            run_id = store.write(result)
            key = Ed25519PrivateKey.generate()
            pem = key.private_bytes(
                serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption(),
            )
            attestation = attest_evidence(store, run_id, private_key_pem=pem)
            receipt_path = directory / "attestation.json"
            receipt_path.write_text(json.dumps(attestation.to_dict()))
            trusted_key = directory / "trusted.pem"
            trusted_key.write_bytes(key.public_key().public_bytes(
                serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo,
            ))
            bundle = directory / "proof.va.zip"
            prefix = [sys.executable, "-m", "verify_anything.cli"]
            exported = subprocess.run(
                [*prefix, "export-portable", run_id, "--evidence-dir", str(store.path),
                 "--attestation", str(receipt_path), "--public-key", str(trusted_key),
                 "--output", str(bundle)],
                capture_output=True, check=False, timeout=10,
            )
            self.assertEqual(exported.returncode, 0, (exported.stdout, exported.stderr))
            self.assertEqual(json.loads(exported.stdout)["exported"], str(bundle))
            command = [*prefix, "replay-portable", run_id, "--bundle", str(bundle),
                       "--public-key", str(trusted_key)]
            policy = ["--revocation-store", str(store.path)]
            for flags, code in (([], 3), (["--offline", *policy], 3),
                                (["--offline"], 0), (policy, 0)):
                with self.subTest(flags=flags):
                    replay = subprocess.run(
                        [*command, *flags], capture_output=True, check=False, timeout=10,
                    )
                    self.assertEqual(replay.returncode, code, (replay.stdout, replay.stderr))
                    if code == 0:
                        data = json.loads(replay.stdout)
                        self.assertEqual(data["verdict"], "ACCEPTED")
                        self.assertEqual(data["authentication"]["algorithm"], "Ed25519")
                        self.assertEqual(data["authentication"]["key_sha256"], attestation.key_sha256)
                        expected_policy = "unchecked" if flags == ["--offline"] else "selected_local_store"
                        self.assertEqual(data["authentication"]["revocation_policy"], expected_policy)
            store.revoke(run_id, "synthetic policy update")
            blocked = subprocess.run(
                [*command, *policy], capture_output=True, check=False, timeout=10,
            )
            self.assertEqual(blocked.returncode, 2)
            self.assertIn("revoked", json.loads(blocked.stdout)["error"]["message"])
