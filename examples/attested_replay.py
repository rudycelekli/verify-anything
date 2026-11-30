"""Transfer and authenticate one synthetic signed evidence file."""

from pathlib import Path
from tempfile import TemporaryDirectory

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from verify_anything import (
    Contract, EvidenceStore, attest_evidence, export_portable_evidence, replay_portable_evidence, verify,
)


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
        portable = Path(directory) / "evidence.va.zip"
        with TemporaryDirectory(prefix="verify-anything-producer-") as original:
            producer = EvidenceStore(original)
            run_id = producer.write(observed)
            attestation = attest_evidence(producer, run_id, private_key_pem=signing_key)
            export_portable_evidence(
                producer, run_id, portable, attestation=attestation, trusted_public_key_pem=trusted_key,
            )
        replay = replay_portable_evidence(
            portable, run_id, trusted_public_key_pem=trusted_key, allow_unchecked_revocation=True,
        )
        print(f"{replay.result.verdict} | authenticated evidence {run_id} | revocation {replay.revocation_policy}")
        return int(replay.result.verdict != "ACCEPTED")


if __name__ == "__main__":
    raise SystemExit(main())
