"""Portable evidence authentication, immutable transport, and local policy fixtures."""

from dataclasses import replace
import importlib.util
from pathlib import Path
import shutil
import stat
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
import warnings
from zipfile import ZIP_DEFLATED, ZIP_STORED, ZipFile, ZipInfo

from verify_anything import Contract, EvidenceStore, Verdict, VerifyAnythingError, attest_evidence, verify
from verify_anything.evidence import _replay_loaded
from verify_anything.portable import PortableReplay, export_portable_evidence, replay_portable_evidence


@unittest.skipUnless(importlib.util.find_spec("cryptography"), "optional signing extra is absent")
class PortableEvidenceTests(unittest.TestCase):
    def setUp(self):
        from cryptography.hazmat.primitives import serialization
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        fixture = Path(__file__).resolve().parents[1] / "examples/data"
        contract = Contract.load(fixture / "contract.json")
        self.result = verify(contract, before=fixture / "before", after=fixture / "after")
        self.store = EvidenceStore(self.root / "evidence")
        self.run_id = self.store.write(self.result)
        key = Ed25519PrivateKey.generate()
        private_pem = key.private_bytes(
            serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption(),
        )
        self.public_key = key.public_key().public_bytes(
            serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo,
        )
        self.other_key = Ed25519PrivateKey.generate().public_key().public_bytes(
            serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo,
        )
        self.attestation = attest_evidence(self.store, self.run_id, private_key_pem=private_pem)
        self.bundle = self.export(self.root / "complete.zip")

    def export(self, destination, **options):
        defaults = {"attestation": self.attestation, "trusted_public_key_pem": self.public_key}
        return export_portable_evidence(self.store, self.run_id, destination, **(defaults | options))

    def replay(self, bundle=None, **options):
        defaults = {"trusted_public_key_pem": self.public_key, "allow_unchecked_revocation": True}
        return replay_portable_evidence(bundle or self.bundle, self.run_id, **(defaults | options))

    def members(self):
        with ZipFile(self.bundle) as archive:
            return [(name, archive.read(name)) for name in archive.namelist()]

    def rewritten(self, members, *, compression=ZIP_STORED, file_type=stat.S_IFREG, version=20):
        path = self.root / "rewritten.zip"
        with ZipFile(path, "w") as archive:
            with warnings.catch_warnings():
                warnings.simplefilter("ignore", UserWarning)
                for name, data in members:
                    info = ZipInfo(name)
                    info.create_system = 3
                    info.external_attr = (file_type | 0o600) << 16
                    info.extract_version = version
                    archive.writestr(info, data, compress_type=compression)
        return path

    def test_round_trip_reproducible_and_relocated(self):
        second = self.export(self.root / "second.zip")
        self.assertEqual(self.bundle.read_bytes(), second.read_bytes())
        self.assertEqual(self.bundle.stat().st_mode & 0o777, 0o600)
        online = self.replay(allow_unchecked_revocation=False, revocation_store=self.store)
        self.assertIsInstance(online, PortableReplay)
        self.assertIs(online.result.verdict, Verdict.ACCEPTED)
        self.assertEqual(online.attestation, self.attestation)
        self.assertEqual(online.revocation_policy, "selected_local_store")
        self.assertEqual(online.to_dict()["authentication"], {
            "algorithm": "Ed25519",
            "run_id": self.run_id,
            "key_sha256": self.attestation.key_sha256,
            "revocation_policy": "selected_local_store",
        })
        moved = self.root / "moved.zip"
        second.rename(moved)
        shutil.rmtree(self.store.path)
        offline = self.replay(moved)
        self.assertEqual(offline.revocation_policy, "unchecked")
        self.assertEqual(offline.result.after.manifest(), self.result.after.manifest())

    def test_authentication_reads_only_the_attestation_until_pinned_key_and_id_match(self):
        original_read = ZipFile.read
        for run_id, trusted_key, error in (
            (self.run_id, self.other_key, "trusted key"),
            ("0" * 64, self.public_key, "different evidence run"),
        ):
            with self.subTest(error=error):
                reads = []

                def note_read(archive, member, *args, **kwargs):
                    reads.append(member.filename)
                    return original_read(archive, member, *args, **kwargs)

                with patch.object(ZipFile, "read", note_read), self.assertRaisesRegex(VerifyAnythingError, error):
                    replay_portable_evidence(
                        self.bundle, run_id, trusted_public_key_pem=trusted_key,
                        allow_unchecked_revocation=True,
                    )
                self.assertEqual(reads, ["attestation.json"])

    def test_existing_destination_and_publication_error_are_exclusive(self):
        original = self.bundle.read_bytes()
        with self.assertRaisesRegex(VerifyAnythingError, "destination already exists"):
            self.export(self.bundle)
        self.assertEqual(self.bundle.read_bytes(), original)
        absent = self.root / "absent.zip"
        with patch("verify_anything.portable.os.link", side_effect=OSError), self.assertRaisesRegex(
            VerifyAnythingError, "could not be written",
        ):
            self.export(absent)
        self.assertFalse(absent.exists())
        self.assertEqual(list(self.root.glob(".verify-anything-portable-*")), [])

    def test_revocation_requires_explicit_policy_and_is_checked_again_before_export(self):
        for options in ({"allow_unchecked_revocation": False}, {"revocation_store": self.store}):
            with self.subTest(options=options), self.assertRaisesRegex(VerifyAnythingError, "select one"):
                self.replay(**options)

        def revoke_after_replay(*args):
            result = _replay_loaded(*args)
            self.store.revoke(self.run_id, "fixture policy updated")
            return result

        unused = self.root / "not-published.zip"
        with patch("verify_anything.portable._replay_loaded", side_effect=revoke_after_replay), self.assertRaisesRegex(
            VerifyAnythingError, "revoked",
        ):
            self.export(unused)
        self.assertFalse(unused.exists())
        with self.assertRaisesRegex(VerifyAnythingError, "revoked"):
            self.replay(allow_unchecked_revocation=False, revocation_store=self.store)
        self.assertEqual(self.replay().revocation_policy, "unchecked")

    def test_selected_policy_rechecks_revocation_after_portable_replay(self):
        def revoke_after_replay(*args):
            result = _replay_loaded(*args)
            self.store.revoke(self.run_id, "fixture policy updated")
            return result

        with patch("verify_anything.portable._replay_loaded", side_effect=revoke_after_replay), self.assertRaisesRegex(
            VerifyAnythingError, "revoked",
        ):
            self.replay(allow_unchecked_revocation=False, revocation_store=self.store)

    def test_invalid_archive_members_and_structural_bounds(self):
        members = self.members()
        for label, output, options, match in (
            ("duplicate", [*members, members[0]], {}, "duplicate"),
            ("unknown", [*members, ("notes.txt", b"fixture")], {}, "unexpected"),
            ("unreferenced", [*members, ("blobs/" + "0" * 64, b"unused")], {}, "unreferenced"),
            ("compressed", members, {"compression": ZIP_DEFLATED}, "member type"),
            ("special", members, {"file_type": stat.S_IFLNK}, "member type"),
            ("unsupported version", members, {"version": 99}, "format version is unsupported"),
        ):
            with self.subTest(label=label):
                candidate = self.rewritten(output, **options)
                with self.assertRaisesRegex(VerifyAnythingError, match):
                    self.replay(candidate)
        with (
            patch("verify_anything.portable._MAX_MEMBERS", 2),
            patch("verify_anything.portable.ZipFile") as zip_reader,
            self.assertRaisesRegex(VerifyAnythingError, "invalid portable ZIP directory"),
        ):
            self.replay()
        zip_reader.assert_not_called()
        with patch("verify_anything.portable._MAX_BLOB_BYTES", 0), self.assertRaisesRegex(
            VerifyAnythingError, "oversized members",
        ):
            self.replay()

    def test_zip_initialization_reads_stay_bounded(self):
        def read_beyond_bounds(file, *args, **kwargs):
            file.read(file.read_limit + 1)

        with patch("verify_anything.portable.ZipFile", side_effect=read_beyond_bounds), self.assertRaisesRegex(
            VerifyAnythingError, "ZIP read exceeds its bounds",
        ):
            self.replay()

    def test_exact_manifest_and_blobs_are_still_checked_after_authentication(self):
        members = self.members()
        blob = next(name for name, _ in members if name.startswith("blobs/"))
        missing = [(name, data) for name, data in members if name != blob]
        with self.assertRaisesRegex(VerifyAnythingError, "missing or inconsistent blob"):
            self.replay(self.rewritten(missing))
        damaged = [(name, bytes((data[0] ^ 1,)) + data[1:] if name == blob else data) for name, data in members]
        with self.assertRaisesRegex(VerifyAnythingError, "blob digest mismatch"):
            self.replay(self.rewritten(damaged))
        changed = [(name, data + b" " if name == "manifest.json" else data) for name, data in members]
        with self.assertRaisesRegex(VerifyAnythingError, "manifest digest mismatch"):
            self.replay(self.rewritten(changed))

    def test_modified_source_descriptor_withholds_decision(self):
        def changed_after_replay(*args):
            result = _replay_loaded(*args)
            self.bundle.chmod(0o644)
            return result

        with (
            patch("verify_anything.portable._replay_loaded", side_effect=changed_after_replay),
            self.assertRaisesRegex(VerifyAnythingError, "changed during replay"),
        ):
            self.replay()

    def test_export_checks_the_supplied_signature(self):
        bad = self.root / "unauthenticated.zip"
        changed = "0" if self.attestation.signature[0] != "0" else "1"
        attestation = replace(self.attestation, signature=changed + self.attestation.signature[1:])
        with self.assertRaisesRegex(VerifyAnythingError, "signature is invalid"):
            self.export(bad, attestation=attestation)
        self.assertFalse(bad.exists())
