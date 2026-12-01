# Acceptance and release decisions

**Decision as of December 1, 2026**

Engineering alphas 0.1.0a8 and 0.1.0a9 are public on GitHub under Apache-2.0. The exact alpha 9 wheel passed clean install and replay in 16 hosted Linux and macOS configurations. The frozen first-use study remains on alpha 8. Independent onboarding, protected evaluation, specification approval, MVP promotion, research v1 qualification, and package-index publication remain pending. [Current release status and next steps](PUBLIC_RELEASE.md) · [Exact-wheel results](BENCHMARK.md#exact-wheel-results)

This record maps the source acceptance specification to evidence collected in the implementation workspace. Outcomes from generated fixtures are development measurements. The corpus shares ten templates and its labels and checks are visible to producers. The acceptance thresholds remain proposals for the independent reviewer.

A separate development matrix adds six multi-artifact workflows and 36 visible cases. The verifier and the deterministic reference matched all 36 labels on macOS and Linux. The task-visible tests passed 11 of 18 invalid outcomes. The matrix exercises a real wheel, SQLite migrations, reconciled data and filesystem changes. The two corpora have separate manifests and denominators. [Benchmark methods and results](BENCHMARK.md)

| Gate | Proposed MVP target | Local evidence | Qualification |
| --- | --- | --- | --- |
| V-01 False acceptance | ≤2%, zero critical protected cases accepted | 0/110 known invalid accepted, including 0/33 critical-designated generated cases | INCONCLUSIVE. Protected set required. |
| V-02 False rejection | ≤10%, include valid alternatives | 0/130 known valid rejected | INCONCLUSIVE. Independently authored cases required. |
| V-03 Coverage and utility | ≥85% conclusive and valid recall, ≥95% unknown on unverifiable | 240/240 binary cases conclusive, 130/130 valid accepted, 60/60 missing evidence inconclusive | Development target observed. Protected qualification open. |
| V-04 Verifier strength | ≥85% of independently adjudicated mutants killed, zero critical survivors | Five evaluator mutations exposed across 100 witness pairs. All 110 valid controls passed. A separate paired scoring rehearsal hit 85% detection and still failed because one synthetic critical mutant survived. | INCONCLUSIVE. Independent mutant adjudication and protected operators required. |
| V-05 Repeatability | 30 representative cases ×10 identical verdicts | Full agreement on each local benchmark environment. The reviewer panel replayed 300 distinct synthetic executions on the published alpha wheel. | Development target observed. Independent protected panel and stochastic checks remain open. |
| V-06 Evidence completeness | 100% of accepted results contain required fields | 130/130 receipts passed the development completeness audit. The protected scorer reports the accepted denominator and checks original receipts after replay. | Development target observed. Independent accepted receipts remain open. |
| V-07 Efficiency | ≤2 s p95 overhead for 100 local checks, routine cost target ≤20% | See measured two-environment profile. The [reviewer cost scorer](REVIEWER.md#measure-routine-verification-cost) pairs metered task and verification costs with replayed receipts. | Orchestration demonstrated. Independently metered routine task costs remain open. |
| V-08 Contract schema | Versioned JSON, ≥20 schema fixtures | Draft 2020-12 schema, fail-closed runtime compiler and 30+ invalid parameter and path fixtures | Implemented and tested locally. |
| V-09 Verdict semantics | Full truth table, unknown mandatory evidence blocks acceptance | 27 two-mandatory/one-optional combinations and explicit unknown, contradiction and timeout paths | Implemented and tested locally. |
| V-10 Independent observation | Detect stale, wrong, partial and extra state | Bounded independent snapshots, pinned-workspace sessions, and opt-in Docker execution with verifier-controlled capture | Covered for staged directories and the supported Docker workflow. |
| V-11 Equivalence | ≥30 valid alternatives across three domains | 30/30 alternate JSON, CSV and filesystem outcomes accepted. The [reviewer scorer](REVIEWER.md#score-valid-alternatives) links each alternative to its control and replayed receipts. | Development target observed. Independent alternatives remain open. |
| V-12 Extensibility | External adapter and failure tests | Standalone trusted Python adapter and opt-in Docker shell adapter | Implemented and tested locally. |
| V-13 Interfaces | Equivalent CLI and SDK, stable exits, scoped MCP, skill and CI | Installed demo, clean-room wheel onboarding, API agreement tests, real stdio MCP, authenticated portable replay and pinned hosted workflow | Implemented on supported interfaces. Broader MCP qualification remains open. |
| V-14 Isolation | Separate identities, read-only snapshots, CPU/memory/time, no network, hostile tests | Docker runner uses bounded tmpfs, a read-only input and root, resource limits, and separately configured observer capture | Tested with synthetic workloads. INCONCLUSIVE for hostile-runtime and multi-tenant qualification. |
| V-15 Evidence integrity | Canonical manifests and tamper detection, access and redaction controls | Content-addressed manifests and blobs, extraction-free Ed25519 transport, receipt validation, tamper tests and explicit revocation mode | Authenticated replay exercised. INCONCLUSIVE for cross-store policy freshness, retention, sanitization, and multi-tenant access. |
| V-16 Reproducibility | Two environments and independent operator | Both evaluated the same manifest. An installed Linux wheel also replayed a macOS-created bundle. | INCONCLUSIVE. Independent operator acceptance open. |
| V-17 Reliability | ≥99% of 1,000 mixed runs and fault handling | 1,000/1,000 structured unique results, controlled storage fault, concurrent retry, and process exits on both sides of atomic publication | Development target observed. Independent operational qualification remains open. |
| V-18 Supply chain | License, dependency inventory, threat model and advisory triage | Apache-2.0 candidate license, hash-pinned build dependencies, locked optional dependencies, reproducibility checks, SBOMs, threat model and scoped advisory scan | Development evidence only. Independent release security review remains open. |
| V-19 Governance | Versioned decisions, revocation, re-verification and rollback | Versioned contracts/checkers, content-addressed receipts and append-once local revocation | Local controls implemented. Independent promotion and distributed policy open. |

The one-sided exact upper bound under the optimistic assumption of independent invalid rows is 2.69% for 0/110. Shared templates limit that diagnostic further. The development comparisons cover producer self-report, task-visible tests, deterministic references and a frozen local LLM-only judge. The Qwen3 4B judge matched 19 of the 36 workflow labels, including acceptance of 7 of 18 known-invalid outcomes. A model comparison on protected cases and an external visible-test suite remain outstanding. [Local model protocol and limitations](BENCHMARK.md#local-llm-only-baseline)

## Reproduction and evidence

- Use the [development benchmark](BENCHMARK.md) for the case manifest, run command, denominator definitions, software fingerprint, environment and local confidence diagnostics.
- Use the [upstream audit](UPSTREAM_RESEARCH.md) for the pinned evidence and comparative design decisions.
- Run `python -m unittest discover -s tests -v` and `sh examples/replay.sh` after installing the exact wheel. The optional shell integration requires a preloaded image and an explicitly selected local Docker socket.
- Record private smoke tests, distribution hashes, benchmark reports, SBOMs and advisory results under the workspace's ignored `.verify-anything/` evidence directory.

## Promotion record

Architecture owner is the project maintainer. A reviewer independent of producer and implementation needs to approve the contract scope, proposed thresholds, protected corpus, oracle ownership and release decision. Every promoted gate needs its threshold, measured numerator and denominator, interval where applicable, evidence address, environment, reviewer, date and any remediation. Freeze the protected manifest before candidate execution. Public artifacts require separate release approval.

For v1, administer at least 300 protected valid and 300 protected invalid cases across independent task families, with the ambiguous slice held separately. Even under an independent-binomial model, at least 149 independent invalid cases with zero acceptances are needed for a one-sided 95% upper bound of 2%. Shared fixtures and repeat executions belong to the same clusters. Record representative external visible tests, a frozen LLM-only judge, the strongest available reference, operator identity, exact wheel hash, and adjudication before calculating promotion metrics.

The reviewer kit freezes case and artifact identities before a run and scores receipts with ordinary and cluster uncertainty. The optional `mvp` and `research-v1` profiles enforce the proposed numerical limits at freeze and preserve any stricter thresholds in the candidate report and reviewer packet. The synthetic smoke run exercised the protocol. Protected label authorship, custody, independence and release approval still belong to a separate reviewer. [Reviewer kit](REVIEWER.md#draft-and-freeze)

### Check both study decisions for one wheel

Use a private directory outside Git that contains the authorized onboarding and protected study directories, with their original relative paths and file bytes intact. Install the exact wheel from the studies in the environment running the command. In `request.json`, record the selected wheel hash, the required protected acceptance profile (`mvp` or `research-v1`), and the separately logged decision record hashes. Omit an unavailable study.

```json
{
  "schema_version": 2,
  "wheel_sha256": "WHEEL_SHA256",
  "protected_acceptance_profile": "research-v1",
  "onboarding": {
    "root": "onboarding",
    "record": "review-record.json",
    "record_sha256": "ONBOARDING_RECORD_SHA256",
    "plan": "plan.json",
    "observations": "observations.json",
    "report": "results.json",
    "review": "review.json"
  },
  "protected": {
    "root": "protected",
    "record": "decision-record.json",
    "record_sha256": "PROTECTED_RECORD_SHA256",
    "manifest": "manifest.json",
    "packet": "review-packet.json",
    "review": "review.json"
  }
}
```

```sh
python -m benchmarks.release_studies --root "$status_root" \
  --request request.json --request-sha256 "$request_sha" --out study-status.json
```

The command replays the onboarding score and rebuilds the protected packet where available. It checks that both decision records still match their inputs and refer to the selected wheel. Exit 0 means both records declare acceptance for the requested scope. Exit 1 retains the observed rejection, deferral, missing result, or profile mismatch. A profile mismatch preserves the original declaration and its profile under `studies.protected` and sets `protected_profile_matches` and `study_acceptances_declared` to false. Exit 2 indicates invalid input or evidence whose identity fails verification. Legacy version 1 requests still replay and report both declarations without evaluating a requested profile. Verify reviewer identity, independence and release authorization separately.

All eight hosted Linux and macOS Python configurations passed the profile controls. A separate synthetic CLI run using the published alpha 8 wheel replayed an onboarding deferral and returned exit 1 with the protected study missing. [Exact build and rehearsal hashes](release-evidence/0.1.0a9-study-profile-103bab5.json)
