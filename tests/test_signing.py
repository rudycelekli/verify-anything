import importlib.util
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock

from verify_anything import (
    Contract, EvidenceAttestation, EvidenceStore, Verdict, VerifyAnythingError,
    attest_evidence, replay_attested_evidence, verify, verify_attestation,
)
from verify_anything.common import sha256
from verify_anything.signing import _message


@unittest.skipUnless(importlib.util.find_spec("cryptography"), "optional signing extra is absent")
class AttestationTests(unittest.TestCase):
    def setUp(self):
        from cryptography.hazmat.primitives import serialization
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.store = EvidenceStore(self.root / "evidence")
        fixture = Path(__file__).resolve().parents[1] / "examples/data"
        contract = Contract.load(fixture / "contract.json")
        self.result = verify(contract, before=fixture / "before", after=fixture / "after")
        self.run_id = self.store.write(self.result)
        self.key = Ed25519PrivateKey.generate()
        self.private_pem = self.key.private_bytes(
            serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption(),
        )
        self.public_pem = self.key.public_key().public_bytes(
            serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo,
        )
        self.attestation = attest_evidence(self.store, self.run_id, private_key_pem=self.private_pem)

    def test_attestation_and_replay_bind_exact_run(self):
        signed = EvidenceAttestation.from_dict(self.attestation.to_dict())
        self.assertEqual(signed, self.attestation)
        self.assertEqual(signed.key_sha256, sha256(self.key.public_key().public_bytes_raw()))
        output = replay_attested_evidence(
            self.store, self.run_id, attestation=signed, trusted_public_key_pem=self.public_pem,
        )
        self.assertIs(output.verdict, Verdict.ACCEPTED)
        with self.assertRaisesRegex(VerifyAnythingError, "different evidence run"):
            verify_attestation(
                signed, expected_run_id="0"*64, trusted_public_key_pem=self.public_pem,
            )

    def test_invalid_signature_and_wrong_key_never_open_store(self):
        from cryptography.hazmat.primitives import serialization
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

        alternate = Ed25519PrivateKey.generate().public_key()
        alternate_pem = alternate.public_bytes(
            serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo,
        )
        swapped = self.attestation.to_dict() | {"key_sha256": sha256(alternate.public_bytes_raw())}
        flipped = self.attestation.to_dict() | {
            "signature": ("1" if self.attestation.signature[0] == "0" else "0") + self.attestation.signature[1:]
        }
        store = Mock()
        for envelope, key in ((swapped, alternate_pem), (flipped, self.public_pem)):
            with self.subTest(envelope=envelope), self.assertRaisesRegex(VerifyAnythingError, "signature is invalid"):
                replay_attested_evidence(
                    store, self.run_id, attestation=EvidenceAttestation.from_dict(envelope),
                    trusted_public_key_pem=key,
                )
        store.replay.assert_not_called()

    def test_authentication_cannot_override_revocation_or_blob_integrity(self):
        self.store.revoke(self.run_id, "oracle corrected")
        verify_attestation(
            self.attestation, expected_run_id=self.run_id, trusted_public_key_pem=self.public_pem,
        )
        with self.assertRaisesRegex(VerifyAnythingError, "revoked"):
            replay_attested_evidence(
                self.store, self.run_id, attestation=self.attestation, trusted_public_key_pem=self.public_pem,
            )
        with self.assertRaisesRegex(VerifyAnythingError, "revoked"):
            attest_evidence(self.store, self.run_id, private_key_pem=self.private_pem)

        # A new store copy has its own policy. Content integrity still applies.
        copy = EvidenceStore(self.root / "copy")
        self.assertEqual(copy.write(self.result), self.run_id)
        blob = next((copy.path / self.run_id / "blobs").iterdir())
        content = blob.read_bytes()
        blob.write_bytes(bytes([content[0] ^ 1]) + content[1:])
        with self.assertRaisesRegex(VerifyAnythingError, "blob digest mismatch"):
            replay_attested_evidence(
                copy, self.run_id, attestation=self.attestation, trusted_public_key_pem=self.public_pem,
            )

    def test_attestation_parser_rejects_ambiguous_values(self):
        for patch in ({"schema_version": True}, {"algorithm": "other"}, {"signature": "01"},
                      {"run_id": self.run_id.upper()}, {"key_sha256": "0"*63}, {"extra": 1}):
            with self.subTest(patch=patch), self.assertRaises(VerifyAnythingError):
                EvidenceAttestation.from_dict(self.attestation.to_dict() | patch)
        envelope = self.root / "bad.json"
        envelope.write_text('{"schema_version": 1, "schema_version": 1}')
        with self.assertRaisesRegex(VerifyAnythingError, "duplicate JSON field"):
            EvidenceAttestation.load(envelope)

    def test_ed25519_and_project_framing_vectors(self):
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

        # RFC 8032 section 7.1, TEST 1. This public fixture is never a signing credential.
        key = Ed25519PrivateKey.from_private_bytes(bytes.fromhex(
            "9d61b19deffd5a60ba844af492ec2cc44449c5697b326919703bac031cae7f60"
        ))
        public = key.public_key().public_bytes_raw()
        self.assertEqual(public.hex(), "d75a980182b10ab7d54bfed3c964073a0ee172f3daa62325af021a68f707511a")
        self.assertEqual(key.sign(b"").hex(), (
            "e5564300c360ac729086e2cc806e828a84877f1eb8e5d974d873e06522490155"
            "5fb8821590a33bacc61e39701cf9b46bd25bf5f0595bbe24655141438e7a100b"
        ))
        self.assertEqual(key.sign(_message("0"*64, sha256(public))).hex(), (
            "000e9d3f891391df52f93aa3c7c6b0cef124df051dfb985aaf8128922f0647c6e451c"
            "685dd468f20b7c8391ba50073c555117547f835f0f371bee0cd8aab7000"
        ))

    def test_cli_authenticates_and_replays(self):
        private = self.root / "private.pem"
        private.write_bytes(self.private_pem)
        private.chmod(0o600)
        public = self.root / "public.pem"
        public.write_bytes(self.public_pem)
        envelope = self.root / "attestation.json"
        command = [sys.executable, "-m", "verify_anything.cli"]
        location = [self.run_id, "--evidence-dir", str(self.store.path)]
        signed = subprocess.run(
            [*command, "attest", *location, "--private-key", str(private)], capture_output=True,
            check=False, timeout=10,
        )
        self.assertEqual(signed.returncode, 0, signed.stderr)
        envelope.write_bytes(signed.stdout)
        self.assertEqual(EvidenceAttestation.load(envelope), self.attestation)
        replay_args = [
            *command, "replay-attested", *location, "--public-key", str(public),
            "--attestation", str(envelope),
        ]
        replay = subprocess.run(replay_args, capture_output=True, check=False, timeout=10)
        self.assertEqual(replay.returncode, 0, replay.stderr)
        self.assertEqual(json.loads(replay.stdout)["authentication"]["run_id"], self.run_id)
        envelope.unlink()
        unavailable = subprocess.run(replay_args, capture_output=True, check=False, timeout=10)
        self.assertEqual(unavailable.returncode, 2)
        self.assertEqual(json.loads(unavailable.stdout)["verdict"], "INCONCLUSIVE")
