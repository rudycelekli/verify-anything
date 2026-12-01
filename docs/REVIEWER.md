# Private reviewer evaluation kit

The reviewer kit freezes labeled cases and quantitative thresholds, binds exact local inputs to the evaluation, and scores one complete set of content-addressed evidence receipts. It runs built-in data checks and can replay receipts with the original staging directories absent. The included fixtures validate the kit with synthetic data. Independent protected evaluation and release approval remain open.

## Reviewer custody

Independent reviewers can register interest through the public volunteer form. Agree on scope and a private handoff channel before sharing case details. [Volunteer sign-up](https://github.com/rudycelekli/verify-anything/issues/new?template=study_volunteer.yml)

Use a reviewer-owned working directory with mode `0700` outside Git worktrees for a `reviewer-held` suite. Keep case labels, frozen manifests, receipt indexes, reports, and the evidence store in that directory. Evidence bundles contain raw snapshots. The producer should receive only the task and inputs they are authorized to see. Keep protected labels, scoring thresholds, and oracle implementation in the reviewer's custody according to the evaluation plan.

Preregister the candidate selection and grouping rules, label adjudication, planned comparisons, acceptance thresholds, and verifier artifact fingerprint before the evaluation. Give each independent reviewer separate access to the approved inputs. Collect judgments before revealing the frozen labels or candidate outcomes. Record adjudication, ambiguous labels, exclusions, and any corrections in the private review record. Freeze again under a new suite version when the case set, labels, thresholds, engine version, or inputs change. Preserve prior manifests, evidence, and failures.

The kit checks observed inputs against public fixture IDs, exact before-and-after snapshot pairs, and public contract rule fingerprints. It indexes the generated development cases, authored workflows, evaluator intervention witnesses, JSON Pointer relations, and the synthetic cross-platform CI handoff panels. A known rule fingerprint stays the same when only a contract ID or version changes. Near-duplicates, outside corpora, reviewer independence, confidentiality, and access control require review outside the kit.

### Audit declared origins

Before executing cases, give the reviewer a private lineage ledger covering the development, regression, and protected splits. The `lineage.json` document contains `schema_version` 1, the frozen `manifest_sha256`, and a `cases` array. Each entry has `id`, `split` (`development`, `regression`, or `protected`), and reviewer-assigned `repository`, `template`, and `rule` identifiers. Use the same stable token for the same underlying origin, including renamed repositories or rules. Record the provenance behind those identifiers separately and log the ledger hash before the run.

```sh
python -m benchmarks.reviewer_lineage --root "$review_root" \
  --manifest manifest.json --manifest-sha256 "$manifest_sha" \
  --lineage lineage.json --lineage-sha256 "$lineage_sha" --out lineage-report.json
```

The audit requires the ledger's protected roster to match the frozen manifest. It reports empty splits, origins shared across splits, and shared protected origins assigned to different dependence groups. Origin tokens compare case-insensitively. The audit also flags different groups that reuse a frozen rule fingerprint or the same before-and-after snapshot pair, even when their declared origins differ. The reviewer confirms the provenance and independence of the underlying cases.

## Draft and freeze

A draft uses `schema_version: 1` and includes `suite_id`, `suite_version`, `reviewer`, `classification`, `independence`, `thresholds`, and `cases`. Select `reviewer-held` for a privately administered suite or `synthetic-validation` for a demonstration. Record the reviewer as a stable local identifier. A reviewer identifier and classification are attestations supplied by the suite author.

Set `acceptance_profile` to `mvp` or `research-v1` to apply the proposed published numerical limits. The freeze rejects any configured threshold that is looser than the selected profile. Stronger thresholds remain valid and are preserved in the study. The default `custom` profile supports exploratory scoring and historical manifests. A reviewer-held custom score may meet its own thresholds, and the packet reports it as unevaluable against the published profiles when its measured gates otherwise pass. [Acceptance targets](ACCEPTANCE.md)

For `reviewer-held` suites, add a `wheel` object with `path` and `sha256`. Put the approved `.whl` below the private review root, outside `inputs/`. Record its SHA-256 from the approved release or CI record before freezing. The kit checks the archive hash and compares its shipped files with the installed distribution at freeze, run, and score. Install the approved wheel in a fresh environment and invoke the reviewer kit with that environment's Python. A previously frozen reviewer-held manifest without a wheel pin needs to be frozen again under a new suite version. Synthetic validation can also use a pin.

Each case has a stable `id`, dependence `group`, `family`, `risk`, `expected` label, and three paths under `inputs/`. Use the same group for correlated cases such as alternate implementations of one task rule. Supported families are `software`, `data`, and `filesystem`. Risk values are `low`, `medium`, `high`, and `critical`. Mark valid, invalid, and deliberately unverifiable outcomes `ACCEPTED`, `REJECTED`, and `INCONCLUSIVE` respectively. A known-invalid label stays invalid even if the evaluator abstains. Inputs are quiescent local state snapshots. Provide separate before and after directories even when their captured contents match.

The example below defines one case within a synthetic draft.

```json
{
  "id": "archive-state-example",
  "group": "synthetic-archive-family",
  "family": "filesystem",
  "risk": "critical",
  "expected": "REJECTED",
  "contract": "inputs/archive-example/contract.json",
  "before": "inputs/archive-example/before",
  "after": "inputs/archive-example/after"
}
```

The reviewer records all thresholds in the draft, including positive minimum sample counts. The MVP profile requires at most 2% false acceptance and 10% false rejection, at least 85% conclusive coverage and valid acceptance recall, and at least 95% abstention on deliberately unverifiable cases. Research v1 additionally requires at most 1% false acceptance, an upper one-sided 95% bound of 2%, and at least 300 protected invalid and 300 protected valid cases. Reviewers set the minimum critical-invalid and unverifiable counts before evaluation. Use JSON `null` for the upper-bound threshold only when the selected profile and preregistration allow omission. Independent approval and the other acceptance gates remain part of the release decision.

```json
{
  "maximum_false_acceptance": 0.02,
  "maximum_false_rejection": 0.10,
  "minimum_conclusive_coverage": 0.85,
  "minimum_valid_acceptance_recall": 0.85,
  "minimum_unverifiable_abstention": 0.95,
  "minimum_known_invalid": 1,
  "minimum_known_valid": 1,
  "minimum_unverifiable": 1,
  "minimum_critical_invalid": 1,
  "maximum_false_acceptance_upper95": null
}
```

These minimum counts are for the three-case synthetic demonstration. Set counts and rate criteria for the real preregistered study. For an exact false-acceptance upper-bound gate, the scorer requires `independence: "independent-cases"`, distinct groups for the known-invalid rows, and no repeated rule fingerprints or snapshot pairs across those groups. Otherwise the gate is `NOT_EVALUABLE` and the observed false-acceptance rate remains in the report. Use `independence: "clustered"` whenever cases share an underlying task, rule, repository, or source.

Freeze validates the contracts using built-in types; pins the exact original contract file SHA-256 and canonical contract SHA-256; binds before and after snapshot digests; and records UTC freeze time and verifier version. The snapshot profile includes observed file contents, modes, paths, and directory entries. Record the returned manifest SHA-256 contemporaneously in a separate reviewer-controlled log. A digest binds to selected bytes. Clock accuracy and the time at which an independent reviewer adopted the manifest depend on that log.

New manifests record `reviewer_kit_sha256`, a digest of the names and exact contents of the top-level benchmark Python sources, excluding test modules. Use the reviewer's approved source checkout or source archive on every environment. The kit checks the source fingerprint when it loads the manifest, and packet replay reports the same fingerprint. Older manifests still support descriptive replay. Protected acceptance requires a source pin established at freeze. The reviewer verifies the source and wheel origins before approving them.

With the same alpha 9 candidate wheel and kit fingerprint, hosted Linux and macOS each reproduced 39 synthetic cases and replayed the corresponding packet. Both refused a run from a copy of the kit with one changed Python file before it created an evidence directory or receipt index. A separate maintainer-run replay also scored all 39 cases from the pinned source archive and wheel. [Exact artifacts and hosted control results](release-evidence/0.1.0a9-reviewer-kit-28e2f26.json)

Print the current kit fingerprint from the approved checkout with the candidate wheel installed.

```sh
python -c 'from benchmarks.reviewer_manifest import reviewer_kit_sha256; print(reviewer_kit_sha256())'
```

## Run and score

### Check the study before running it

Run a read-only preflight after freezing the manifest and preparing the six study inputs described below. Supply the hashes from the reviewer's separate log. The command checks the installed wheel, reviewer sources, frozen case inputs, lineage, panel coverage, blinded comparison plan, and accounting basis. It also reports insufficient frozen label counts and whether the specified false-acceptance bound would be unattainable even with zero false acceptances under the declared independent-case design.

```sh
python -m benchmarks.reviewer_preflight --root "$review_root" \
  --manifest manifest.json --manifest-sha256 "$manifest_sha" \
  --lineage lineage.json "$lineage_sha" \
  --mutation mutations.json "$mutation_sha" \
  --equivalence equivalents.json "$equivalence_sha" \
  --comparison comparison-plan.json "$plan_sha" \
  --repeatability panel.json "$panel_sha" \
  --cost cost-plan.json "$cost_plan_sha" --accounting-basis accounting.md
```

Exit 0 means the supplied design passed the technical checks. Exit 1 prints aggregate counts and outstanding design requirements, including missing plans. Exit 2 means the kit could not validate an input. The command creates no receipts and runs no baselines. The reviewer still establishes sampling, provenance, independence, label quality, and the authority to proceed.

When the comparison plan specifies baseline coverage floors, the private report includes the number of cases and the minimum returned verdict count for each floor. The preflight and scorer use the same rounding rule.

Hosted Linux and macOS validated all six plans for the same 39-case synthetic design with the alpha 9 candidate. Both also flagged an omitted comparison plan and an alternatives panel with one case from one family before creating evidence. [Pinned preflight reports and controls](release-evidence/0.1.0a9-reviewer-preflight-7739973.json)

### Execute the frozen study

Operate from the repository root with the approved wheel installed. The source-checkout option `PYTHONPATH=src` is available for unpinned synthetic validation. All command paths other than the private root are relative to that root. The manifest and evidence remain separate from candidate trees. Output files use exclusive creation.

```sh
python -m benchmarks.reviewer --root "$review_root" freeze \
  --draft draft.json --out manifest.json

python -m benchmarks.reviewer --root "$review_root" run \
  --manifest manifest.json --manifest-sha256 "$manifest_sha" \
  --evidence evidence --index receipts.json

python -m benchmarks.reviewer --root "$review_root" score \
  --manifest manifest.json --manifest-sha256 "$manifest_sha" \
  --evidence evidence --index receipts.json --index-sha256 "$index_sha" \
  --out report.json
```

Record `manifest_sha` from the separately logged freeze and `index_sha` from the completed run. Before writing the receipt index, `run` preflights every case, verifies the staged trees against the frozen input digests, evaluates the built-in checks, and persists a content-addressed evidence bundle for each case. Contracts cannot select a command runner or Python adapter through this route. Process isolation for a producer's work is managed separately from this data-only evaluation.

If a run stops midway, record the interruption in the private audit log and repeat the same `run` command with `--resume`. Use the same checkout, wheel, staged inputs, evidence directory, panel pins, and index path. The runner replays and reuses successfully committed receipts, evaluates cases with no committed receipt, and publishes the complete index atomically. If the index already exists and matches the recovered receipts, the runner returns its original hash. A mismatch, corrupt or revoked receipt, or an active runner stops recovery. Keep earlier evidence stores without a run marker as historical evidence.

For standalone scoring, transfer the whole evidence store, including its revocation state, and the receipt index through the private reviewer channel. The version 1 index contains `schema_version`, `manifest_sha256`, and a `cases` array of case `id` and `evidence_sha256` pairs. Original staged directories are optional during scoring. For each case the scorer replays the evidence manifest and blobs, verifies the original execution followed the freeze, and binds the canonical contract and snapshot identities back to the frozen manifest. Record the origin and custody of supplied evidence separately. Pre-freeze receipts, extra or omitted cases, duplicate identities, changed content, and revoked evidence prevent report creation.

Scoring and packet verification recheck the ledgers after the replay and report comparisons. A withdrawal recorded during a later replay or report check stops the affected score or review decision before it is written. If an operator withdraws evidence after publication, replay the affected packet again before relying on it.

The hosted alpha9 candidate checks replayed 39 synthetic receipts per host. On Linux and macOS, the installed wheel produced a score for the clean set and blocked score creation when a later replay withdrew an earlier receipt. [Candidate benchmark evidence](release-evidence/0.1.0a9-5826c7c-late-withdrawal.json).

The scorer returns 0 when the preregistered thresholds are met, 1 when any gate fails or cannot be evaluated, and 2 when intake or replay fails. A reviewer-held suite needs both the mutation and valid-alternative panels below for its thresholds to pass. A missing panel leaves its gates `NOT_EVALUABLE`. Every report leaves `release_qualified` false pending independent adjudication, representative competitor baselines, security and reproducibility checks, and release approval.

For V-06, the scorer checks the original receipts for every accepted replay. The completeness section gives the accepted denominator, complete receipts, and IDs of any incomplete cases. The audited fields include contract and snapshot digests, checker versions and outcomes, environment identity, provenance, and run timestamps. The target is 100%. A run with zero accepted receipts is unevaluable for this gate. Missing or corrupt stored evidence still blocks scoring during replay.

### Compare two execution environments

For V-16, have a second operator run the same frozen manifest and exact wheel in a separately recorded environment. Use the same preregistered inputs and panels. Keep their receipt index and evidence store separate from the primary run. Transfer both through the approved private channel and record the index hashes independently.

Before transfer or after receiving a copy, inspect one completed run with the frozen wheel installed and the separately recorded hashes available. The check loads the frozen panel plans and replays every indexed receipt without writing study files. Use the same command for the primary run with its own operator, index, and evidence store.

```sh
python -m benchmarks.reviewer_reproduction --root "$review_root" \
  --manifest manifest.json --manifest-sha256 "$manifest_sha" \
  --inspect-run second-operator second-receipts.json "$second_index_sha" second-evidence \
  --mutation mutation.json "$mutation_sha" --equivalence equivalence.json "$equivalence_sha"
```

Exit 0 means the run replayed consistently in one recorded execution environment and the required panels matched. Exit 1 reports why a readable run is unready, including replay disagreements, mixed environments, or panels that remain unverified. Exit 2 indicates invalid evidence such as a mismatched digest or a withdrawn receipt. The summary includes counts and environment hashes. The two-run comparison checks agreement and execution identity reuse across the runs.

Hosted Linux and macOS each inspected both sides of a 39-case synthetic handoff. All 156 indexed replays passed inspection across the two directions. A local control with the qualified alpha 9 wheel refused a wrong panel pin and reported an unready run when the panel references were omitted. [Preflight results and artifact hashes](release-evidence/0.1.0a9-reproduction-preflight-2190018.json)

```sh
python -m benchmarks.reviewer_reproduction --root "$review_root" \
  --manifest manifest.json --manifest-sha256 "$manifest_sha" \
  --primary first-operator receipts.json "$index_sha" evidence \
  --reproduction second-operator second-receipts.json "$second_index_sha" second-evidence \
  --out reproduction-report.json
```

Before replay, the comparison verifies that both receipt indexes record the same panel hashes. A reviewer-held run needs both the mutation and valid-alternative plans to qualify for technical comparison. The report replays every receipt, rejects reused executions, and reports agreement separately from the frozen expected labels. Technical agreement passes when all verdicts match, all receipts replay consistently, and each run records one distinct environment. Same or mixed environments leave the check unevaluable. The operator IDs are declarations. The reviewer verifies operator independence and custody separately.

The main CI workflow transfers 39 frozen synthetic cases, both preregistered panels, and the exact wheel between Linux and macOS in both directions. Each receiver evaluates the inputs afresh, replays both sets of receipts, and scores three mutants and 30 valid alternatives across software, data, and filesystem fixtures. The workflow retains `reviewer-reproduction-report.json` and `reviewer-panel-report.json` with the other handoff reports. [Hosted workflow](../.github/workflows/ci.yml)

### Score protected mutations

For V-04, have an independent adjudicator identify invalid output mutations and their corresponding valid controls. Before execution, log a private mutation plan's SHA-256. Use `schema_version` 1, the frozen `manifest_sha256`, an `adjudicator` identifier, and a `pairs` array. Each pair gives the frozen case IDs as `mutant` and `control`, and a short `operator` identifier for the change. The cases share a dependence group, contract rules, and before snapshot, with distinct after snapshots and opposite labels. Keep the adjudicator's rationale, excluded mutations, and evidence of independence in the private study record.

Add `--mutation-plan mutations.json --mutation-plan-sha256 "$mutation_sha"` to both `run` and `score`. The run validates the plan before executing cases and writes its hash to the receipt index. The score command requires the same hash for a reviewer-held run. A mutant is killed when replay rejects the mutant and accepts its control. Accepted or inconclusive mutants and failed controls stay in the denominator. The report gives per-operator counts and evidence addresses. The V-04 gate requires at least 85% killed, zero critical survivors, and successful controls. With no adjudicated critical case, the critical gate is not evaluable. These pairs measure outcome faults. The public evaluator-intervention suite separately measures whether its witnesses expose deliberate changes to the verifier.

### Score valid alternatives

For V-11, preregister valid alternatives and their reference controls before execution. The private plan contains `schema_version` 1, the frozen `manifest_sha256`, an `adjudicator` identifier, and a `pairs` array. Each pair gives `alternative`, `control`, and a `relation` identifier for the allowed variation. Both frozen cases have a valid label and share the same rule fingerprint, prior snapshot, and group. Their after snapshots must differ. Log the plan hash and keep the independent rationale for each alternative with the private study record.

Add `--equivalence-plan equivalents.json --equivalence-plan-sha256 "$equivalence_sha"` to both `run` and `score`. Keep the original panel and index hashes with the independent reviewer. Historical reviewer-held indexes without these hashes still support descriptive scoring, with the corresponding gates left unevaluable. A pair contributes a demonstration when replay accepts both outcomes. The report retains every pair, including rejection and abstention, and links both receipts. V-11 needs at least 30 demonstrated alternatives with coverage across software, data, and filesystem cases. Use the per-family counts alongside the overall valid-case metrics.

### Measure protected repeatability

For V-05, select 30 representative case IDs from the frozen suite before the first run. Record why the panel covers the approved task and risk distributions, including deliberately unverifiable cases. Save a private `panel.json` with `schema_version` set to 1, `manifest_sha256`, and a `case_ids` array. Log its SHA-256 separately before evaluating the panel.

```sh
python -m benchmarks.reviewer_repeatability --root "$review_root" \
  --manifest manifest.json --manifest-sha256 "$manifest_sha" \
  --panel panel.json --panel-sha256 "$panel_sha" \
  --evidence repeat-evidence --out repeat-report.json
```

The runner observes each case ten times and replays all 300 receipts. It records the exact wheel, environment, execution and evidence identities, durations, and verdicts. Keep the report and evidence store together for independent inspection. The report counts stable verdicts and verdicts that match the reviewer label separately. The command exits 0 when all 30 cases are stable, 1 when a completed panel misses the repeatability target, and 2 when intake or replay fails. Synthetic validation can use a smaller panel. Repeat executions measure stability on the selected panel and contribute zero additional independent cases to the accuracy analysis.

### Measure routine verification cost

For the cost portion of V-07, select the routine cases before running the evaluation and separately log the cost plan hash. The private plan contains `schema_version` 1, `manifest_sha256`, the routine `case_ids`, one three-letter `currency` code, and `accounting_basis_sha256`. The accounting document records the meter, the task and verification boundaries, and how the same unit rates apply to both. Include verification work through durable evidence, including verifier setup and external resource costs covered by the selected accounting basis. Measure verification wall time separately from cost.

The completed ledger contains `schema_version` 1, `plan_sha256`, and an `observations` array. Each row supplies `id`, `evidence_sha256` from the receipt index, `task_cost_micros`, `verification_cost_micros` in millionths of the selected currency, and total `verification_elapsed_ns`. Keep costs and latencies for failed or inconclusive verification attempts. Freeze the ledger and log its hash before scoring.

```sh
python -m benchmarks.reviewer_cost --root "$review_root" \
  --manifest manifest.json --manifest-sha256 "$manifest_sha" \
  --index receipts.json --index-sha256 "$index_sha" --evidence evidence \
  --plan cost-plan.json --plan-sha256 "$cost_plan_sha" --basis accounting.md \
  --ledger costs.json --ledger-sha256 "$cost_ledger_sha" --out cost-report.json
```

The report compares total verification cost with total task cost on the same cases. It also reports how many cases exceeded 20% individually and the p95 total verification latency. The 20% target is not evaluable if a routine case is missing or has zero measured task cost. The scorer replays the linked receipts and checks that total verifier latency covers the recorded core execution. The reviewer still verifies the meter, task costs, and accounting scope. The separate p95 core orchestration profile uses 100 local checks. [Benchmark methods](BENCHMARK.md)

## Compare independent baselines

Before comparisons run, prepare `methods.json` with exactly three keys: `task_tests`, `independent_reference`, and `model_judge`. Each value contains `implementation_sha256` and `protocol_sha256`. Pin the source, executable or model identity and the instructions that control its inputs, execution settings, and decisions. Log the plan's returned hash before giving the authorized operators their inputs.

```sh
python -m benchmarks.protected_comparison --root "$review_root" \
  --manifest manifest.json --manifest-sha256 "$manifest_sha" \
  plan --methods methods.json --out comparison-plan.json
```

To preregister baseline verdict coverage, add `--coverage coverage.json` when creating the blinded plan. This example requires the model judge to return a verdict for at least 95% of all cases and every case whose frozen label is `REJECTED`. Choose floors appropriate to the study and log the plan hash before execution.

```json
{
  "model_judge": {
    "overall": 95,
    "REJECTED": 100
  }
}
```

Each configured baseline can use integer percentages from 1 through 100 for `overall` and any frozen label represented in the suite. The operator sees the floors and opaque case IDs. The reviewer keeps the label for each case in the private manifest. `ACCEPTED`, `REJECTED`, and `INCONCLUSIVE` responses count as returned verdicts. Errors and skipped work stay in the denominator. If any configured floor misses, a reviewer-held packet marks the comparison as failed and record replay recomputes that gate from the sealed baselines.

In a synthetic three-case regression, the model baseline returned two verdicts and passed its 66% overall floor. Its missing verdict was the only `REJECTED` case, so the comparison failed its per-label floor. Packet assembly reproduced the failure and rejected a changed report claiming a pass. The regression passed in eight hosted Linux and macOS Python configurations and locally against the exact alpha 9 CI wheel. [Pinned coverage test results](release-evidence/0.1.0a9-baseline-coverage-942abc2.json)

The plan contains shuffled opaque case IDs and contract, before, and after digests. It omits per-case labels, group names, original IDs, and file paths. Stage the matching inputs locally in a new private directory. Staging preserves the contract bytes and snapshot file modes, checks them against the frozen case, and verifies the new packet before exposing it at the requested output path.

```sh
python -m benchmarks.operator_packet stage --root "$review_root" \
  --manifest manifest.json --manifest-sha256 "$manifest_sha" \
  --plan comparison-plan.json --plan-sha256 "$plan_sha" --out operator-packet
```

The reviewer retains the full manifest and reference labels. Review the staged contracts and payloads for label leakage and share the approved packet over the authorized private channel. The operator supplies the separately recorded plan hash and can verify the copied packet from a checkout with Verify Anything installed. Transfer the packet in a way that preserves file modes. The verifier checks the canonical contract and both snapshot digests.

### Audit blind reference labels

For an agreement check, give at least two independent reviewers the same verified input packet before comparison results are available. Each submits a private ledger with `schema_version: 1`, `plan_sha256`, a pseudonymous `reviewer` ID, and a `labels` array of opaque case `id` and `label` entries. Each ledger covers every case. Use `UNRESOLVED` when the reviewer lacks confidence and `INCONCLUSIVE` when the case itself is deliberately unverifiable. Log ledger hashes separately.

```sh
python -m benchmarks.reviewer_labels --root "$review_root" \
  --manifest manifest.json --manifest-sha256 "$manifest_sha" \
  --plan comparison-plan.json --plan-sha256 "$plan_sha" --out label-report.json \
  --ledger first-labels.json "$first_sha" --ledger second-labels.json "$second_sha"
```

Exit 0 means every reviewer agreed with the frozen label on every case. Exit 1 preserves the report and flags unresolved cases, disagreements, or consensus that conflicts with the frozen label. Exit 2 indicates invalid intake. The report includes critical cases needing review. Confirm reviewer independence separately. Record any adjudication and freeze a new suite version if labels change. Add the audit to a review packet with `--report labels label-report.json "$label_report_sha"`. The packet checks that the comparison uses the same blinded plan.

### Run and compare the baselines

```sh
python -m benchmarks.operator_packet verify --packet "$operator_packet" --plan-sha256 "$plan_sha"
```

Operators can verify the staged inputs and their preregistered implementation and protocol in one read-only check before starting a run or submitting observations.

```sh
python -m benchmarks.operator_packet verify-method \
  --packet "$operator_packet" --plan-sha256 "$plan_sha" \
  --work-root "$operator_work" --method task_tests \
  --implementation baseline.py --protocol protocol.json --local-python
```

Use `--local-python` for the built-in Python runner. It checks the script syntax and the timeout configuration without executing the script. For a separately executed method, use the same command without that flag and supply the pinned implementation and protocol documents.

On the three-case synthetic fixture, the preflight verified the pinned method and rejected a changed protocol before execution. Both preflight regressions passed on macOS and Ubuntu with Python 3.11–3.14. [Operator readiness evidence](release-evidence/0.1.0a9-operator-readiness-aaccbb7.json)

Each operator records a result for every case, including failed executions. An independently usable packet follows the artifact-evaluation practice of documenting how to exercise the inputs and reproduce the measurements. [ACM SIGSIM artifact evaluation](https://sigsim.acm.org/conf/pads/2025/blog/artifact-evaluation/)

Keep operator files in a separate private directory. Save `observations.json` as an array with one row per case. Each row has `id`, `verdict` (`ACCEPTED`, `REJECTED`, `INCONCLUSIVE`, or `ERROR`), and integer `elapsed_ns`. An `ERROR` row can also carry `error_kind` with a value of `timeout`, `execution-failed`, `invalid-output`, `unavailable`, or `not-run`. For an unattempted case, use `not-run` and `elapsed_ns: 0`. Errors with no specified kind are counted as `unspecified`. Seal the results with the implementation and protocol files whose hashes were preregistered. For a large model or multi-file implementation, use the frozen identity document that the reviewer pinned.

```sh
python -m benchmarks.operator_packet seal --packet "$operator_packet" --plan-sha256 "$plan_sha" \
  --work-root "$operator_work" --method task_tests --implementation implementation.json \
  --protocol protocol.md --observations observations.json --out task-tests.json
```

Sealing rechecks the packet contents and method files, rejects missing or duplicate cases, and adds the input hashes from the verified plan. The version 1 report includes the plan hash, method, implementation and protocol hashes, and the completed observations. Record the returned report hash separately before sharing the report. The reviewer still needs to observe or otherwise verify which implementation executed and which inputs it used.

For a trusted local Python baseline, use `run` to create the same sealed report directly. Preregister the exact standalone script as the implementation and a JSON protocol with `schema_version: 1` and an integer `timeout_seconds` between 1 and 300. The script receives `--case-id`, `--contract`, `--before`, and `--after`. Treat these inputs as read-only. Return one JSON object on stdout with `verdict` and optionally `error_kind`. The runner bounds stdout to 4 KiB and records subprocess wall time, including launch. It records timeouts, nonzero exits, and invalid output as separate errors and rechecks the packet before writing the report.

```sh
python -m benchmarks.operator_packet run --packet "$operator_packet" --plan-sha256 "$plan_sha" \
  --work-root "$operator_work" --method task_tests --implementation baseline.py \
  --protocol protocol.json --out task-tests.json
```

Each process gets a fresh working directory and a minimal environment. Run trusted scripts with the operator's usual filesystem and network permissions. Use `seal` for methods measured in a separately controlled environment. The sealer reads the observations first, then verifies the blinded packet, implementation, and protocol before writing the report. If the packet has changed, restore it from its approved copy and confirm the original observations came from that packet before sealing again. A three-case synthetic control changed the packet during intake. The sealer left no report. After restoration it reproduced the original sealed report hash. This passed in all eight hosted Linux and macOS Python configurations. [Pinned sealing evidence](release-evidence/0.1.0a9-baseline-sealing-0e1378e.json)

Pass `--checkpoint-dir progress` to save one attempt state per case in the private work root. To resume an incomplete run on the same host and interpreter, repeat the command with the same checkpoint directory, method, plan, and protocol. Keep the interpreter environment and its dependencies fixed throughout the run. The runner reuses completed attempts and executes cases it has yet to start. A case marked started without a completed record stays in the report as `ERROR` with `error_kind: interrupted` and no measured runtime. Keep the directory private alongside the sealed report.

```sh
python -m benchmarks.protected_comparison --root "$review_root" \
  --manifest manifest.json --manifest-sha256 "$manifest_sha" \
  compare --plan comparison-plan.json --plan-sha256 "$plan_sha" \
  --candidate report.json --candidate-sha256 "$reviewer_report_sha" \
  --baseline task-tests.json "$task_tests_sha" \
  --baseline reference.json "$reference_sha" \
  --baseline model.json "$model_sha" --out comparison-report.json
```

The resulting private report pairs each method against Verify Anything, retains errors and unattempted cases in the quality denominators, and reports agreement, disagreement, and per-metric deltas. It counts returned verdicts and error kinds, and reports error timing for attempted cases. A separate latency comparison uses only identical cases on which both methods matched the frozen label. When there are no such cases, it reports zero samples and no latency estimate. Use this comparison alongside the complete quality results and verify that both methods measured the same work. The reviewer still verifies method provenance, information parity, operator independence, and costs before making a promotion decision.

Comparison reports repeat these summaries for each represented family and risk level. Case counts and rate denominators are calculated within each slice. An empty denominator has no rate. Since schema 3, `answer_states` pairs the candidate's correct, incorrect, and missing verdicts with the baseline's corresponding states. `both_returned` reports a sensitivity analysis on the cases where both returned a verdict. Those conditional rates can reflect differences in which cases each method answered. Use the complete planned set for the primary results.

Schema 4 adds `paired_metric_contributions`. For each metric it records the eligible cases and each method's events in two groups, cases where both returned verdicts and cases where either verdict is missing. An `INCONCLUSIVE` result counts as a returned verdict. Each group's event difference uses the full metric denominator. The two contributions add to the full-cohort delta, apart from floating-point rounding. When the full denominator is empty, both contributions are null. Packet replay supports schemas 1 through 4 and reconstructs the summaries from the pinned sources.

In a three-case synthetic control with the published alpha 8 wheel, the scripted baseline left one known-invalid case unanswered. The deltas below compare Verify Anything with that baseline. [Exact wheel, report and packet hashes](release-evidence/0.1.0a9-paired-contributions-d6849ae.json)

| Metric | Eligible cases | Both returned | Missing verdict | Full-cohort delta |
| --- | ---: | ---: | ---: | ---: |
| Conclusive coverage | 2 | 0 pp | +50 pp | +50 pp |
| False rejection | 1 | −100 pp | 0 pp | −100 pp |

The paired bootstrap resamples whole reviewer-defined groups, using the same sampled groups for both methods. Each metric reports the number of groups with relevant cases, the number of draws with a defined denominator, and a descriptive 95% percentile interval when at least two groups contribute. An interval from a small or homogeneous set of groups can be unstable or degenerate. Use these intervals alongside the preregistered gates and independent review. [Field and Welsh on bootstrapping clustered data](https://doi.org/10.1111/j.1467-9868.2007.00593.x)

## Reading the report

The private report includes a three-label confusion matrix with inconclusive and error columns, aggregate and family/risk slices, and content-addressed evidence references. False acceptance includes every known-invalid case in the denominator, including abstentions. The scorer also reports false rejection, conclusive coverage, valid acceptance recall, and abstention on deliberately unverifiable outcomes. It vetoes any acceptance of a critical invalid or mandatory-evidence-unavailable outcome, regardless of the aggregate false acceptance rate.

Clopper–Pearson intervals in the report are conditional on independent sampling. Distinct group identifiers document the design assumption. The kit uses a deterministic, 1,000-draw group bootstrap as a descriptive diagnostic and retains the group count. A small number of groups or zero observed errors can produce a narrow or degenerate bootstrap interval. Independent reviewer sign-off should justify the sampling assumptions before using the intervals for promotion.

### Assemble the review packet

Use the separately logged report hashes to assemble a private index for the independent reviewer. The index links the lineage audit, blind label audit, candidate score, paired comparison, repeatability report, reproduction report, and routine cost report to the same frozen manifest and exact wheel. It checks that the comparison uses that candidate score and blinded plan, and that the cost report and reproduction report use the candidate's receipt index. Synthetic rehearsals may omit the label and reproduction reports.

```sh
python -m benchmarks.reviewer_packet --root "$review_root" \
  --manifest manifest.json --manifest-sha256 "$manifest_sha" --out review-packet.json \
  --report lineage lineage-report.json "$lineage_report_sha" \
  --lineage-ledger lineage.json "$lineage_sha" \
  --report labels label-report.json "$label_report_sha" \
  --report candidate report.json "$reviewer_report_sha" \
  --report comparison comparison-report.json "$comparison_report_sha" \
  --report repeatability repeat-report.json "$repeat_report_sha" \
  --report reproduction reproduction-report.json "$reproduction_report_sha" \
  --report cost cost-report.json "$cost_report_sha" \
  --candidate-run receipts.json "$index_sha" evidence \
  --reproduction-run second-receipts.json "$second_index_sha" second-evidence \
  --plan mutation mutations.json "$mutation_sha" \
  --plan equivalence equivalents.json "$equivalence_sha" \
  --plan labels comparison-plan.json "$plan_sha" \
  --ledger first-labels.json "$first_sha" --ledger second-labels.json "$second_sha" \
  --plan comparison comparison-plan.json "$plan_sha" \
  --baseline task-tests.json "$task_tests_sha" --baseline reference.json "$reference_sha" \
  --baseline model.json "$model_sha" \
  --plan repeatability panel.json "$panel_sha" \
  --repeatability-evidence repeat-evidence \
  --plan cost cost-plan.json "$cost_plan_sha" \
  --cost-inputs accounting.md costs.json "$cost_ledger_sha"
```

The command returns 0 when every required report is present, 1 when the packet is incomplete, and 2 when a supplied report fails intake or binding. Check `unresolved_reports` for failed or unevaluable assessments even in a complete packet. The candidate assessment checks gate coverage, the original thresholds and vetoes, and whether each reported value satisfies its gate. A missing required gate prevents a pass. Packet assembly recomputes cost totals and repeatability results from their observation rows. It also checks each routine cost row against the candidate receipt ID, verdict, and core latency. A cost or repeatability report without observation rows is unevaluable. For a reviewer-held suite, the comparison is unevaluable if any preregistered baseline returns zero verdicts. The reviewer confirms author identity, independence, accounting inputs, and execution quality separately.

Pass the original lineage ledger and its separately logged hash as `--lineage-ledger`. Assembly and decision replay recompute the separation finding from that ledger and the frozen manifest. A reviewer-held lineage assessment needs the original ledger. The reviewer confirms the provenance behind the declared origins separately.

Supply the separately logged cost-plan and repeatability-panel hashes with `--plan`. Both reports must cover exactly the cases in those plans. The cost report must also match the frozen currency and accounting-basis hash. A reviewer-held packet without a plan reference cannot pass that assessment. Reassemble earlier packets with their original plans before recording a new decision.

Pass the original accounting document, cost ledger and separately logged ledger hash as `--cost-inputs`. During assembly and decision replay, the measured costs are joined to the candidate's original receipts and the full report is recalculated. A reviewer-held cost assessment needs those sources to pass. The reviewer verifies the underlying meter and accounting assumptions separately.

Pass the original repeatability evidence directory as `--repeatability-evidence`. Packet assembly and decision replay recheck all 300 receipts, including execution IDs, verdicts, durations, and revocations. A reviewer-held repeatability assessment needs this directory to pass.

The Linux and macOS handoff jobs retain a SHA-256-pinned `reviewer-repeatability-proof.tar.gz` with the synthetic manifest, panel, score and all 300 receipts. The matching wheel is in the distribution artifact for the same CI run. [Hosted workflow](../.github/workflows/ci.yml)

For the label assessment, supply the blinded comparison plan as `--plan labels` and each original vote ledger as `--ledger`, using the separately logged hashes. Packet assembly and decision replay both recompute the audit from these sources and require it to match the full report. For reviewer-held evaluation, a label report without those sources is unevaluable. Keep the plan and vote ledgers in the private review directory.

For the comparison assessment, pass the same blinded plan as `--plan comparison` and each sealed baseline result as `--baseline`. Packet assembly and decision replay reconstruct the full comparison from the original baseline results and the pinned candidate report. A reviewer-held comparison without the original inputs is unevaluable. Reassemble earlier packets with the original inputs before recording a new decision.

Pass the candidate's original receipt index and evidence directory as `--candidate-run`, along with the pinned mutation and equivalence plans used to score it. Packet assembly and decision replay rebuild the full candidate report from those receipts, including verdicts, completeness and panel gates. Binomial bounds can differ across platforms by up to `1e-14`. Verdicts, gate decisions, and other report fields must match exactly. A candidate report alone cannot pass a reviewer-held assessment.

Pass the second run's original receipt index and evidence directory as `--reproduction-run`. Packet assembly and decision replay use both evidence stores to rebuild reproduction agreement and check for reused executions. A revoked receipt prevents review. The primary receipts, verdicts and environments must match the candidate report. A reviewer-held reproduction assessment needs both original runs.

### Replay the packet before deciding

In the receiving environment, install the exact wheel and use the same source revision as the packet assembler. Keep the original evidence and its relative paths intact. Replay with the packet hash from the separate review log.

```sh
python -m benchmarks.reviewer_packet --root "$review_root" --manifest manifest.json \
  --verify-packet review-packet.json "$packet_sha"
```

The command checks the pinned packet, rebuilds its assessments from their recorded sources, and prints a JSON status without writing to the study. Exit 0 means a complete packet with resolved assessments. Exit 1 means a replayed packet has missing or unresolved assessments. Exit 2 indicates invalid or changed evidence. The status retains the wheel hash and study classification. Reviewer identity, independence, and release authorization still need separate verification.

### Record the protected evaluation decision

After inspecting the pinned reports and original evidence, the independent reviewer writes `review.json` with `schema_version` 1, the exact `packet_sha256`, the pseudonymous `reviewer`, `producer`, and `implementation_owner` identifiers, a UTC `decided_at` timestamp, and a `decision` of `ACCEPT`, `REJECT`, or `DEFER`. The reviewer must differ from the producer and implementation owner. The `checks` object contains these booleans:

- `contract_scope_and_thresholds`
- `preregistration_and_custody`
- `label_and_oracle_independence`
- `baseline_comparability`
- `reviewer_independent`

Use a consistent pseudonym for each person across the pinned label ledgers and the decision declaration. Acceptance rejects a blind-label reviewer whose ID matches the producer or implementation owner, including differences in letter case. A conflicting packet can still record a rejection or deferral. Keep identities, reasons and the review hash in the authorized private record.

```sh
python -m benchmarks.reviewer_decision --root "$review_root" --manifest manifest.json \
  --packet review-packet.json --packet-sha256 "$packet_sha" \
  --review review.json --review-sha256 "$review_sha" --out decision-record.json
```

The command reloads the pinned reports and plans and rebuilds the packet summary. Acceptance requires a complete reviewer-held packet using `mvp` or `research-v1`, no unresolved reports, and all five checks affirmed. It checks that blind label reviewers, the reproduction operator, and panel adjudicators each use identifiers distinct from the declared producer and implementation owner. The check ignores case. A recorded acceptance returns 0, a recorded rejection or deferral returns 1, and invalid input returns 2. This record binds the declared decision to the evaluated wheel and reports. Verify the identity and independence of the people behind those identifiers and obtain release authorization separately.

All eight hosted Linux and macOS Python configurations passed the synthetic role-conflict regressions. A separate local verification ran the same regressions against the exact alpha 9 CI wheel. The reproduction control replayed the packet and refused the conflicting acceptance before writing a decision record. [Pinned test results](release-evidence/0.1.0a9-protected-roles-3e6d716.json)

## Synthetic validation

The following commands generate the same three synthetic cases used by the integration tests. They create a separate validation suite with no independent reviewer or protected cases.

```sh
export PYTHONPATH=src
review_root=$(mktemp -d)
python - "$review_root" <<'PY'
from pathlib import Path
import sys
from benchmarks.test_reviewer import stage_example

stage_example(Path(sys.argv[1]))
PY

python -m unittest benchmarks.test_reviewer -v
```

Use the freeze, run, and score commands above on the generated root. One accepted, one rejected, and one inconclusive synthetic case exercise the report. Tests also cover altered candidates and receipts, mismatched and incomplete indexes, pre-freeze evidence, public-corpus overlap, and false-acceptance vetoes.
