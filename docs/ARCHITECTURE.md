# Architecture decisions

## Specification

The installed unit is a Python SDK and CLI for evaluating independently declared local outcomes. A verification run binds one contract, a before tree, an after tree, a checker registry and an observed environment. A demonstrated mandatory violation rejects the outcome. An unknown mandatory outcome prevents acceptance. A stored receipt captures observations and an independently checkable address.

Acceptance scenarios include a semantically equivalent transformation, a stale outcome with a success log, a correct artifact alongside an unauthorized persistent write, a missing reference, and an evidence write failure. The generated development benchmark and regression tests exercise these scenarios separately from release qualification.

## Evaluation algorithm

```text
validate and compile the contract before observation
capture both selected roots within the declared budgets
derive the observed delta and required-evidence availability
execute each versioned check against immutable captured state
combine mandatory statuses with the two mandatory policy checks
return the result and its provenance
when requested, safely persist snapshots and the canonical manifest
on replay, validate the manifest address and blobs, then compare decisions
```

Capture is linear in observed entries and bytes. Sorting paths adds O(n log n) comparison work. Memory is bounded by the combined input trees and manifest. The operator chooses directory and budget scope before the producer runs. A valid result can be replayed without the original directories.

## ADR 001 Python package and explicit execution

Status: implemented for the alpha.

The source specification calls for a Python SDK and Python or shell checkers. A Python standard-library core meets that interface directly and keeps the base installation offline after packaging. JSON and CSV predicates, descriptor-relative observation and SHA-256 are available without a service. A Rust runtime would add a second language boundary without an observed performance requirement. Revisit native acceleration after workloads exceed the documented resource and latency targets.

Reviewer-owned Python adapters register explicitly and run in process. The optional shell adapter accepts an operator-configured local Docker runtime and a fixed script. The candidate runner separately stages read-only inputs, executes an explicitly configured candidate in bounded scratch space, and collects final bytes through a pinned observer image. MCP defaults to local stdio evidence access. [Contract reference](CONTRACTS.md) [Candidate runner](RUNNER.md) [Threat model](THREAT_MODEL.md)

## ADR 002 Portable evidence and independent trust

Status: implemented for the alpha.

The evidence address pins the full canonical manifest that links contract, result and content digests. The bundle stores original observations apart from derived judgments. The verifier's timestamp, execution ID and environment digest identify the run. Replay gives the new decision a separate execution ID and checks agreement with recorded outcomes.

The evidence store relies on an operator-owned local filesystem and an independently retained expected address. An optional detached Ed25519 signature binds that address to a reviewer-pinned key. Store-local revocation and signature authentication remain separate decisions. Cross-tenant access controls, key distribution, and current policy distribution belong to the deployment. [Signed evidence](ATTESTATIONS.md) [Upstream analysis](UPSTREAM_RESEARCH.md) [Threat model](THREAT_MODEL.md)

Portable replay uses the same manifest decoder and re-evaluation paths as the ordinary store. A bounded ZIP transports the authenticated data without extraction, and replay requires a deliberate revocation mode. [Portable signed evidence](PORTABLE.md)

## Verification and promotion

Development evidence includes installed package smoke tests, SDK and CLI outcome agreement, artifact tamper and storage-failure tests, Docker isolation checks, the 300-case synthetic benchmark, and repeatability on two environments. The reviewer kit freezes privately held cases, input digests, and thresholds before evaluating or scoring evidence independently of the original input paths. Gate A needs an independent reviewer and agreed task scope, Gate B requires all applicable MVP thresholds, and Gate C requires protected evidence and paired comparisons. [Reviewer kit](REVIEWER.md) [Release decision record](ACCEPTANCE.md)
