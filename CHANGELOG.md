# Changelog

## 0.1.0a9

- Compare a proposed contract with the original decision using the same saved evidence snapshots.
- Preview a contract change across multiple saved runs, with verdict transitions and unavailable runs listed separately.
- Gate contract changes in CI with `compare-contract --preserve-verdicts`.
- Declare intentional verdict changes in CI with a policy that pins the proposed contract and supplies the complete receipt set.
- Added `demo --evidence-dir DIRECTORY --replay` to save and check replay of all three demo verdicts in one command.
- Report common evidence storage failures, including occupied paths, permission errors, and full or read-only filesystems.
- Report contract numbers outside the supported numeric range as invalid contract input through the CLI and SDK.
- Distinguish missing evidence stores, unknown run IDs, and incomplete bundles during evidence reads and replay.
- Isolate JSON checks and replay from the application's decimal settings.
- Apply a consistent integer digit limit to observed JSON files across Python settings.
- Preserve large contract integers and their receipt bytes across Python integer settings.

## 0.1.0a8

- The installed demo can save replayable evidence for all three example verdicts with `demo --evidence-dir`.
- Added `json_pointer_equal` to verify a field or array item in a JSON artifact with the same strict comparison used for whole documents.
- Reuse snapshot digests across result serialization and evidence storage while preserving existing manifest and replay formats.
- Pin protected reviews to the exact installed wheel and score independent first-use studies against a preregistered roster.
- Run the development, workflow, and clean-room benchmarks on the same verified wheel on Linux and macOS.

## 0.1.0a7

- Added `python -m verify_anything` as an entry point for the installed CLI and demo.
- Added a PyPI Trusted Publishing workflow that uploads only bytes matching a successful tagged GitHub CI build.

## 0.1.0a6

- Aligned the onboarding benchmark with the explicit signature algorithm field in portable replay receipts.
- Updated the signed replay example to work from one file after the original evidence store is gone.

## 0.1.0a5

- Added authenticated single-file evidence export and replay with an explicit revocation choice.
- Added a self-contained installed demo for the three verification verdicts.
- Added an offline clean-room onboarding benchmark and public release readiness packet.
- Retained byte-verified distribution files and checksums with main-branch CI runs.

## 0.1.0a4

- Added explicit local Docker candidate execution with bounded scratch and verifier-controlled output capture.
- Added detached Ed25519 signing and replay under an independently configured public key.
- Pinned workspace descriptors across observation sessions and evidence store descriptors across replay and revocation lookups.
- Added a reviewer kit for freezing private cases and scoring standalone evidence receipts.

## 0.1.0a3

- Added a reproducible local-model baseline over the authored workflow matrix.
- Added a process-exit regression at both edges of evidence publication.
- Limited the experimental MCP server to one active evidence verification operation.

## 0.1.0a2

- Added a one-shot SDK session to capture the same staged workspace before and after an operation.
- Added a second metadata pass to detect snapshot changes during capture and a byte budget for built-in checks.
- Made CSV field parsing independent of process-wide settings and added large-cell and multiline coverage.
- Validated stored receipts against their contracts, snapshots and verdict, linked replay output to its source, and made first revocation publication durable.
- Made Docker shell cleanup run on interruption and applied the timeout to guest start and wait.
- Added six multi-artifact benchmark workflows, hashed build dependency constraints and reproducible distribution checks.

## 0.1.0a1

- Introduced the version-one contract, Python SDK and CLI with three verification outcomes.
- Added seven built-in checks, a trusted Python adapter interface, and an opt-in Docker shell checker.
- Added bounded read-only observation, content-addressed evidence, integrity validation, replay and local revocation.
- Added experimental, read-only evidence access over MCP stdio.
- Included synthetic cases, reference and smoke baselines, replay examples and pinned-source research.
