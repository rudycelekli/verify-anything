# Threat model

## Trust and authority

The contract author owns intent. The verifier operator owns the contract, candidate intake, initial observation, checker registry, execution environment and evidence store. An independent reviewer owns protected cases and release promotion. Producer messages and reports are untrusted inputs.

The core reads candidate snapshots as data. A trusted Python checker runs with verifier privileges. Its author and dependencies are part of the verifier's trusted code. The optional Docker candidate runner and reviewer-registered shell adapter run only with explicit operator configuration. The contract cannot select an image, runtime socket, script, arguments, environment or mounts.

## Observation boundaries

Supply quiescent, staged before and after trees under operator-selected paths. Descriptor-relative reads, no-follow opens, bounded files and a second metadata pass guard the observed tree. The verifier rejects traversal onto a different filesystem. It catches extra persistent changes within the selected trees. Upstream staging, candidate identity and any effects outside the selected observations belong to the enclosing orchestration process. A producer with write access to the verifier, its contracts, a trusted root's ancestors or the evidence store can invalidate that trust boundary.

The Python observer does not claim to produce a global atomic snapshot of a live, concurrently modified tree. Use an independent snapshot mechanism for live writers. Concurrent verify calls use independent observations and execution IDs. A failed or incomplete observation permits only an inconclusive result unless independent trusted evidence already proves a mandatory violation.

## Evidence

Every requested bundle uses an address derived from the full canonical manifest, with SHA-256 checks for every referenced blob. Readers also verify the receipt's internal consistency, including declared checks, snapshot policy and verdict. Replay recomputes outcomes, compares the previous contract identity, check versions, decision and policy outcomes, and refuses revoked runs. The replay receipt points to the source run. New independently observed outcomes can be stored as new bundles. Retain the trusted run ID outside the store to pin the expected bundle. A hash has no signer identity and anyone can construct a different bundle at a different address.

The store is operator-owned local storage. A new store is created with owner-only permissions. Existing directories remain subject to operator access control. Raw bytes and paths are stored as observed, without automatic redaction. Prepare a sanitized staging set before verification when required. A manifest may expose contract values and relative names. Keep MCP scoped to a dedicated store and give its process a read-only OS view where possible.

Successful atomic writes publish a complete directory. The CLI reports inconclusive if requested persistence fails. A well-formed manifest can be retained for incomplete observations. The store has append-once per-run revocation and supports re-verification with a corrected contract into a new bundle. Revocation is local to the operator's store and does not propagate to copied bundles. A detached signature authenticates a run under an explicitly trusted public key. Centralized transparency, policy freshness, and multi-tenant access remain release qualification work. [Signed evidence](ATTESTATIONS.md)

A process exit before atomic publication can leave a private staging directory. Its contents cannot be opened by run ID. Store operators should account for orphaned staging space when planning retention. A process exit following successful rename can leave a complete bundle that is readable even though the caller received no completion response. Process-exit tests exercise these cases separately from host power-loss behavior.

## Isolation qualification

The shell adapter uses a non-root UID, read-only staged mounts and root filesystem, no network, dropped capabilities, no privilege escalation, bounded CPU and memory, process limits, disabled Docker logs and explicit cleanup. The candidate runner adds bounded writable scratch space and observes the final state through a separately pinned observer. The Docker API is privileged and must remain under verifier operator control. Tenant segmentation, hostile-runtime qualification, protected corpora and independently governed release attestations require additional evidence before promotion. [Candidate runner](RUNNER.md)

## Change control

Version the contract whenever semantics change and the checker whenever its implementation changes. Preserve previous run IDs. After an oracle defect, revoke dependent decisions in the operator store and rerun with the corrected checker and contract. Keep the original records and document the incident in the release decision packet.
