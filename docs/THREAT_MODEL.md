# Threat model

## Trust and authority

The contract author owns intent. The verifier operator owns the contract, candidate intake, initial observation, checker registry, execution environment and evidence store. An independent reviewer owns protected cases and release promotion. Producer messages and reports are untrusted inputs.

The core reads candidate snapshots as data. It does not import candidate Python, source candidate scripts, read candidate-supplied environment variables or call services. A trusted Python checker runs with verifier privileges. Its author and dependencies are part of the verifier's trusted code. A reviewer-registered shell checker runs inside an explicitly configured local Docker runtime with a fixed script and exact image ID. The contract cannot select an image, runtime socket, script, arguments, environment or mounts.

## Observation boundaries

Supply quiescent, staged before and after trees under operator-selected paths. Descriptor-relative reads, no-follow opens, bounded files and consistency checks guard the observed tree. The verifier catches extra persistent changes within those trees and does not infer activity outside them or reconstruct transient writes. Upstream staging and candidate identity belong to the enclosing orchestration process. A producer with write access to the verifier, its contracts, a trusted root's ancestors or the evidence store can invalidate that trust boundary.

The Python observer does not claim to produce a global atomic snapshot of a live, concurrently modified tree. Use an independent snapshot mechanism for live writers. Concurrent verify calls use independent observations and execution IDs. A failed or incomplete observation permits only an inconclusive result unless independent trusted evidence already proves a mandatory violation.

## Evidence

Every requested bundle uses an address derived from the full canonical manifest, with SHA-256 checks for every referenced blob. Readers validate the address and raw content before returning the manifest. Replay recomputes outcomes, compares the previous contract identity, check versions, decision and policy outcomes, and refuses revoked runs. Retain the trusted run ID outside the store to pin the expected bundle. A hash has no signer identity and anyone can construct a different bundle at a different address.

The store is operator-owned local storage. A new store is created with owner-only permissions. Existing directories remain subject to operator access control. Raw bytes and paths are stored as observed, without automatic redaction. Prepare a sanitized staging set before verification when required. A manifest may expose contract values and relative names. Keep MCP scoped to a dedicated store and give its process a read-only OS view where possible.

Successful atomic writes publish a complete directory; the SDK refuses to publish an accepted CLI receipt if requested persistence fails. A well-formed manifest can be retained for incomplete observations. The store has append-once per-run revocation and supports re-verification with a corrected contract into a new bundle. Revocation is local to the operator's store and does not propagate to copied bundles. No signatures, centralized transparency or multi-tenant ACLs are provided in this alpha.

## Isolation qualification

The shell adapter uses a non-root UID, read-only staged mounts and root filesystem, no network, dropped capabilities, no privilege escalation, bounded CPU and memory, process limits, disabled Docker logs and explicit cleanup. The Docker API is privileged and must remain under verifier operator control. Candidate execution, tenant segmentation, protected corpora, hostile-runtime qualification and distributed release attestations require separate qualification before a release gate can pass.

## Change control

Version the contract whenever semantics change and the checker whenever its implementation changes. Preserve previous run IDs. After an oracle defect, revoke dependent decisions in the operator store and rerun with the corrected checker and contract. Keep the original records and document the incident in the release decision packet.
