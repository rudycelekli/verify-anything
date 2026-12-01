# Local examples

Run all three contracts from an installed checkout with `sh examples/replay.sh`. The script uses the CLI to validate each contract, independently observe the supplied before and after directories, persist evidence in a temporary store, and replay each verdict.

| Domain | Contract | Observable behavior |
| --- | --- | --- |
| Software | [Release settings](software/contract.json) | The settings file changed and the resulting feature and protocol settings satisfy the policy. |
| Data | [CSV export](data/contract.json) | The export contains exactly two unique records. Row and column ordering can change. |
| Filesystem | [Archive move](filesystem/contract.json) | The archived bytes match the original, the incoming copy is gone, and only authorized paths changed. |

To keep a single run and perform a separate replay, use a store outside the observed directories.

```sh
verify-anything verify examples/data/contract.json \
    --before examples/data/before --after examples/data/after --evidence-dir ./evidence
verify-anything inspect RUN_ID --evidence-dir ./evidence
verify-anything replay RUN_ID --evidence-dir ./evidence
```

Replace `RUN_ID` with the first command's `run_id`. It identifies the stored manifest by content. The result's `execution_id` identifies the individual verifier invocation. When `--evidence-dir` is supplied and writing fails, the CLI returns exit 2 with a structured error.

If replay cannot find the run, check the path passed to `--evidence-dir` and the exact `run_id`. If a manifest or snapshot file is missing, restore the complete evidence store from a trusted copy, including any revocations, before replaying.

An evidence operator can append a revocation with `verify-anything revoke RUN_ID --evidence-dir ./evidence --reason "Oracle revision required"`. Inspect returns the original manifest and the separate revocation event. A revoked run returns exit 2 on replay. Run the corrected contract as a new verification and keep both run IDs for the decision record.

### Compare a proposed contract

Run `python examples/compare_contracts.py` from an installed checkout to see three synthetic CSV outcomes evaluated under a proposed rule. The example removes the original input directories before comparing the saved receipts.

From a current checkout, copy the CSV contract to `proposal.json`, change one expected amount, and give the proposed contract a new version. Use the run ID from the saved CSV verification above.

```sh
verify-anything compare-contract RUN_ID --contract proposal.json --evidence-dir ./evidence
```

The comparison shows the original and proposed verdicts, both contract hashes, the shared snapshot hashes, and changed check definitions and outcomes. It first verifies the original receipt and requires both snapshots and the same observation limits. The original evidence remains available for replay. A revoked run cannot be used. The command returns the proposed verdict's exit code and writes its comparison to stdout. The SDK exposes the same operation as `EvidenceStore.compare_contract(run_id, proposed_contract)`.

Pass multiple distinct run IDs to preview the same proposal across saved outcomes.

```sh
verify-anything compare-contract RUN_ID_1 RUN_ID_2 --contract proposal.json --evidence-dir ./evidence
```

The batch lists all requested runs in input order and counts each original-to-proposed verdict transition. A missing, incomplete, or revoked receipt appears as unavailable and stays in the requested count. Exit 0 means every run was compared and accepted under the proposal. Any proposed rejection returns 1. Unavailable or inconclusive results return 2 if there was no rejection. Use `EvidenceStore.compare_contracts(run_ids, proposed_contract)` for the same report in Python.

To require existing decisions to stay the same before merging a contract change, run the comparison in CI with `--preserve-verdicts`.

```sh
verify-anything compare-contract RUN_ID_1 RUN_ID_2 --contract proposal.json --evidence-dir ./evidence --preserve-verdicts
```

This mode always emits a batch report, even for one run. The `gate` field gives the CI decision and the number of changed verdicts.

| Exit | Gate | Meaning |
| --- | --- | --- |
| 0 | `PASS` | Every requested receipt was compared and every verdict stayed the same, including any original rejections or inconclusive decisions. |
| 1 | `FAIL` | At least one verdict changed. Check `transitions` and `comparisons` to see what moved in each direction. |
| 2 | `INCONCLUSIVE` | No change was confirmed and at least one receipt was unavailable, or the evidence store could not be read. |

In Python, call `EvidenceStore.compare_contracts(run_ids, proposed_contract, preserve_verdicts=True)` and read `gate.status`. Use the default mode when your CI rule requires every run to be accepted under the proposal.

### Gate intentional verdict changes

Use `--expect-transitions policy.json` when a proposed contract is supposed to change some decisions. Pin the entire receipt set and the proposed contract's canonical SHA-256, available as `proposed_contract_sha256` in the preview report. Replace the placeholders below with your actual digest and run IDs. Each run omitted from `transitions` must preserve its original verdict.

```json
{
  "schema_version": 1,
  "proposed_contract_sha256": "PROPOSAL_SHA256",
  "run_ids": ["RUN_ID_1", "RUN_ID_2"],
  "transitions": {
    "RUN_ID_1": {"original": "REJECTED", "proposed": "ACCEPTED"}
  }
}
```

```sh
verify-anything compare-contract --contract proposal.json --evidence-dir ./evidence --expect-transitions policy.json
```

The command reads the complete receipt set from the policy in the declared order. If you also pass run IDs on the command line, they must select the same set.

Exit 0 means every expected change occurred and every other verdict was preserved. Exit 1 means a change was unexpected, an expected change did not occur, or an original verdict differed from its declaration. Exit 2 means evidence was unavailable and there was no confirmed mismatch. Exit 3 means the policy is invalid or its contract or receipt set differs from the command. The report includes the canonical policy digest and the expected and actual verdicts for each mismatch. In Python, pass the same document as `expected_transitions=policy` to `EvidenceStore.compare_contracts`.

Run `python examples/external_checker.py` to register a third-party checker through the SDK. The adapter checks a UTF-8 notice heading through the read-only snapshot interface. It emits a reason code and leaves input bytes in the snapshot. Use trusted application code to register adapters.

## Experimental MCP

Install from the checkout with `python -m pip install '.[mcp]'`, then configure the local MCP client to run `verify-anything mcp --evidence-dir /absolute/path/to/evidence` over stdio. The operator selects the store at launch and should scope it to evidence the client can read.

The `get_evidence_manifest` tool takes one content-addressed `run_id` and reads its manifest and current revocation state. The `verify_evidence_replay` tool takes the same ID and recomputes the local verdict from stored evidence with built-in checkers. Both tools are read-only. Start the CLI or SDK separately to observe a new candidate.
