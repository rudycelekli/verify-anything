"""Attest a synthetic CSV outcome and replay it in a fresh reviewer store."""

from pathlib import Path
import shutil
from tempfile import TemporaryDirectory

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from verify_anything import Contract, EvidenceStore, attest_evidence, replay_attested_evidence, verify


def main():
    fixture = Path(__file__).resolve().parent / "data"
    contract = Contract.load(fixture / "contract.json")
    observed = verify(contract, before=fixture / "before", after=fixture / "after")

    # An ephemeral key serves this demonstration. Production reviewers pin an
    # independently distributed public key and exact expected run ID.
    key = Ed25519PrivateKey.generate()
    signing_key = key.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption(),
    )
    trusted_key = key.public_key().public_bytes(
        serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo,
    )
    with TemporaryDirectory(prefix="verify-anything-attested-") as directory:
        root = Path(directory)
        producer = EvidenceStore(root / "original")
        reviewer = EvidenceStore(root / "review")
        run_id = producer.write(observed)
        attestation = attest_evidence(producer, run_id, private_key_pem=signing_key)
        shutil.copytree(producer.path / run_id, reviewer.path / run_id)
        replayed = replay_attested_evidence(
            reviewer, run_id, attestation=attestation, trusted_public_key_pem=trusted_key,
        )
        print(f"{replayed.verdict} | authenticated evidence {run_id}")
        return int(replayed.verdict != observed.verdict or replayed.verdict != "ACCEPTED")


if __name__ == "__main__":
    raise SystemExit(main())
