# Signed evidence

An Ed25519 attestation authenticates the exact Verify Anything run ID using a public key selected by the reviewer. Authenticated replay verifies the signature, loads the manifest by its SHA-256 address, checks every referenced blob, evaluates the contract, and consults the selected store's revocation policy.

Install the optional signing extra with `python -m pip install '.[signing]'`. The base package has no cryptography dependency.

## Operator workflow

Keep the signing key outside the evidence store and source tree. The CLI accepts an unencrypted PKCS#8 Ed25519 PEM private key. The SDK also accepts encrypted PEM keys with a separately supplied password. Give the reviewing operator the public key through a trusted channel. The verifier's expected run ID must come from an independently selected approval record or other trusted channel.

After generating evidence and checking the result, the signer can create the detached JSON receipt.

```sh
verify-anything attest "$RUN_ID" --evidence-dir "$STORE" \
  --private-key "$SIGNING_KEY" > run.attestation.json
```

Copy the run directory named by the SHA-256 run ID and the detached receipt to the reviewer. The reviewer uses a separately trusted public key and the expected run ID.

```sh
verify-anything replay-attested "$EXPECTED_RUN_ID" --evidence-dir "$REVIEW_STORE" \
  --attestation run.attestation.json --public-key "$TRUSTED_PUBLIC_KEY"
```

An authentication failure yields `INCONCLUSIVE`. After checking authentication and the local policy, authenticated replay uses the usual accepted, rejected, or inconclusive result. The authentication section identifies the exact run and public-key fingerprint. Contracts with trusted SDK adapters can use `attest_evidence` and `replay_attested_evidence` with the same checker registry and versions.

Use [portable signed evidence](PORTABLE.md) to transfer the manifest, referenced blobs, and this attestation as one file. The reviewer chooses a local revocation store or explicitly requests offline replay.

## Wire format

The JSON object has fields `schema_version` (integer 1), `algorithm` (`Ed25519`), `run_id`, `key_sha256`, and `signature`. Digests are 64 lowercase hexadecimal characters. The fingerprint is SHA-256 of the raw 32-byte public key. The Ed25519 signature is 128 lowercase hexadecimal characters.

The bytes submitted to Ed25519 are the UTF-8 domain string `verify-anything/evidence-attestation/v1`, one zero byte, the 32 decoded run-ID bytes, and the 32 decoded public-key fingerprint bytes, in that order. The run ID commits to the exact existing manifest bytes. The envelope keeps the project-specific evidence and canonical JSON formats intact. Test coverage includes the RFC 8032 test vector and the project-specific framing vector. [RFC 8032](https://www.rfc-editor.org/rfc/rfc8032.html#section-7.1)

## Trust and revocation

The signature authenticates a chosen key's attestation to a manifest. The reviewer determines whether that key has authority for the project and whether the contract represents the intended outcome. Key distribution, rotation, information access, and retention remain operator policies.

Replay uses the local operator's revocation ledger on the same store descriptor as the manifest. A signed receipt can remain cryptographically valid after revocation. A copy of a run directory carries the run's evidence and can be replayed in another store. For current authorization, the reviewer needs an independently current revocation policy for that store. The detached envelope carries no timestamp authority or revocation freshness proof.
