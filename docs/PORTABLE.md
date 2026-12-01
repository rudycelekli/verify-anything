# Portable signed evidence

A portable file carries one evidence manifest, its referenced blobs, and a detached Ed25519 attestation. Exchange the file through an authorized channel. Give the reviewer the expected run ID and trusted public key through an independent channel or existing approval record. The signing extra supplies the cryptography support.

Both signing and the pinned MCP dependency chain use cryptography, which publishes macOS wheels for ARM64. Intel Mac users can use local verification and unsigned replay with the core package. Signing and MCP on Intel macOS require a separately qualified cryptography build. [Cryptography platform support](https://cryptography.io/en/50.0.2/changelog/#v49-0-0)

## Export and replay

Generate evidence with the normal verifier and sign the exact run. [Signed evidence](ATTESTATIONS.md)

```sh
verify-anything export-portable "$RUN_ID" --evidence-dir "$STORE" \
  --attestation run.attestation.json --public-key "$TRUSTED_PUBLIC_KEY" \
  --output run.va.zip
```

The exporter authenticates the attestation and replays the original bundle under the selected local policy before publishing. Supply an existing output parent directory. Publication creates a complete file with owner-only access. An existing destination is preserved.

For a policy-checked replay, choose an existing reviewer-controlled evidence store whose revocation policy is current for the run.

```sh
verify-anything replay-portable "$EXPECTED_RUN_ID" --bundle run.va.zip \
  --public-key "$TRUSTED_PUBLIC_KEY" --revocation-store "$REVIEW_STORE"
```

For an offline reproduction where current policy is unavailable, explicitly use `--offline`. The result reports `authentication.revocation_policy` as `unchecked`. Policy-checked replay reports `selected_local_store`. Use the separately managed policy store when current authorization is required. The archive carries observation evidence and a signature. Its timestamp and signature alone cannot establish the freshness of an operator's revocation policy.

Replay authenticates the supplied key fingerprint and expected run ID before reading the manifest or blob payloads. It evaluates the original contract, compares the new and recorded decisions, and reports the authenticated run, key fingerprint, and policy mode. The command follows the usual verification exit codes. Export's exit code 0 reports successful transfer. Both commands report unusable evidence as inconclusive.

SDK callers can use `export_portable_evidence` and `replay_portable_evidence`. The latter returns a `PortableReplay` with the replayed result, authenticated attestation, and revocation policy. Always read the policy alongside the verdict. Use the same trusted checker registry for custom SDK contracts.

## Version one container

The transport is a single-disk ZIP with uncompressed regular file members. It has one `attestation.json`, one `manifest.json`, and exactly one `blobs/<sha256>` per distinct referenced blob. The attestation and manifest reuse the existing canonical JSON encodings and protocol versions. The signature commits to the exact manifest bytes and the manifest commits to the blobs. Container metadata is outside the signed commitment. [ZIP specification](https://pkware.cachefly.net/webdocs/casestudies/APPNOTE.TXT)

The verifier uses bounded reads on an opened file descriptor and never extracts the archive. It rejects extra or duplicate members, unsupported member types or encoding features, missing payloads, inconsistent headers, broken content digests, incomplete layout, and source changes during replay. The output of the exporter is deterministic for the same manifest, attestation, and blobs.

| Limit | Maximum |
| --- | ---: |
| Archive entries | 20,002 |
| Central directory | 2,320,232 bytes |
| Attestation | 4,096 bytes |
| Manifest | 33,554,432 bytes |
| Each blob | 16,777,216 bytes |
| All blob payloads | 134,217,728 bytes |
| Container | 172,096,710 bytes |

Contract limits further bound file counts and blob bytes. Portable files contain the original observed data. Stage sanitized and authorized inputs for sharing and apply the recipient's data-retention controls.
