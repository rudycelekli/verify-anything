# Clean room onboarding qualification

The onboarding benchmark measures a first successful CLI outcome after installing one exact release wheel. It starts each attempt with a fresh virtual environment and local home directory outside the checkout. It uses synthetic data, the installed wheel's normal CLI, and a disposable signing key if portable replay is selected.

## Reproduce the core qualification

From a source checkout with CPython 3.11 or newer, supply the exact release wheel and its independently recorded SHA-256. The benchmark runner uses the Python standard library. The fresh environment needs the base Python's bundled `venv` and `ensurepip` support.

```sh
mkdir -p .verify-anything/onboarding
python -m unittest benchmarks.test_onboarding -v
python -m benchmarks.onboarding \
  --wheel dist/verify_anything-0.1.0a5-py3-none-any.whl \
  --wheel-sha256 "$wheel_sha" \
  --version 0.1.0a5 --runs 5 \
  --out .verify-anything/onboarding/alpha5-local.json
```

The report path must be new. Pass `--python` to select the base interpreter. Preflight checks the supplied wheel bytes, and each attempt verifies the digest again from its staged copy. The child environment excludes inherited Python paths, proxy variables, and package-index configuration. Pip installs the exact staged path with `--no-index --no-deps --no-cache-dir`. The installed-package probe checks both distribution and imported module versions and confirms import resolution from the fresh virtual environment. A network-disabled container provides an additional independent control on network availability during an install.

The first CLI command is the wheel's packaged `verify-anything demo`. The benchmark validates all three expected verdicts against its own assertions. It then creates a separate JSON contract and exercises ordinary CLI commands.

| Synthetic outcome | Verify exit | Replay exit | Trigger |
| --- | ---: | ---: | --- |
| Accepted | 0 | 0 | Expected JSON output and mandatory evidence |
| Rejected | 1 | 1 | Incorrect JSON output with evidence present |
| Inconclusive | 2 | 2 | Correct JSON output with mandatory evidence missing |

Each invocation captures raw synthetic stdout, stderr, exit codes, and elapsed time. The benchmark copies the three content-addressed evidence bundles into a receiver store and moves the original observation paths before replay. It checks contract identity, replay provenance, and verdict consistency on every receipt.

Pass `--replay-demo` when the wheel supports `demo --evidence-dir`. This also saves the three bundled demo cases and replays each after the demo process exits. Each replay must preserve the verdict and mandatory checks and identify the original evidence run. The `demo_to_first_replay` metric covers saving the evidence and replaying the accepted case. The offline route measures it after installation and the ordinary CLI checks.

For wheels with `demo --replay`, add `--demo-with-replay` to time and verify the single-command workflow independently of the separate-process replay checks. The result appears under `by_step.verify_demo_with_replay`.

To exercise the README's public installation route, replace `--wheel PATH` with `--github-release rudycelekli/verify-anything` and specify the target alpha version and SHA-256. Pip fetches the wheel directly from GitHub with that hash in the URL. The benchmark keeps pip's report and checks the recorded URL, digest, package and version. With `--replay-demo`, its first CLI invocation saves the demo evidence and immediately replays it before running the ordinary checks. The `first_demo_replay` metric includes fresh environment setup, the public download and installation, the demo, and the accepted replay. Report this timing separately from staged offline installs and observed human attempts. [Hosted public install matrix](../.github/workflows/release-consumer.yml)

## Optional signed portable handoff

Add one `--signing-wheel SHA256 PATH` for each already-staged dependency wheel. Select compatible wheel files from the locked signing dependencies. Keep wheel acquisition and validation outside the timed qualification. The installer still uses exact staged paths and has no package index or dependency resolution.

The benchmark generates an ephemeral Ed25519 signer, attests the accepted evidence identity, and exports the authenticated portable bundle. A second fresh environment and separate home receive the archive and public key. Portable replay with `--offline` must report the Ed25519 algorithm, expected signing-key fingerprint, run identity, and explicit `unchecked` revocation status. A second replay with a different public key must return an inconclusive error. The report records the portable bundle digest and size, and the synthetic keys remain in disposable working storage.

## Reading measurements

The time to first CLI outcome begins before artifact staging and ends when the packaged demo receipt has passed validation. It includes wheel staging, virtual environment creation, offline pip installation, and the CLI call. The first manual accepted result includes the subsequent installed-package probe and fixture preparation. Install, demo, evidence transfer, ordinary replay, and optional handoff also have separate timing rows. The full attempt includes temporary environment cleanup.

The report records its host and interpreter versions, exact wheel digest and filename, raw step outcomes, and sample counts. Per-step latency summaries use successful observations, and failed attempts and their diagnostic outputs remain in the underlying rows. P50 is the median and p95 is the nearest rank. A five-run p95 is the largest time observed in those five runs.

These measurements characterize repeatable automation and first-use package behavior. They use generated fixtures and one operator. Human setup effort, independent adoption, real data integrations, production deployment, and representative user timing remain unmeasured. The onboarding results do not qualify the adoption milestone.

## Reliability targets

Require five successful automated clean-room attempts on each hosted operating system for a main-branch benchmark pass. Each attempt must install the exact approved wheel, exercise all three verdicts, and replay all three receipts in a separate store. Track latency and keep failed runs available for diagnosis. [Exact-wheel results](BENCHMARK.md#exact-wheel-results)

For the independent onboarding study, target at least 95% unassisted first success within five minutes on each supported operating system. Start the clock when a participant opens the quick start. Success means installing the documented package, producing the packaged demo's accepted result with `demo --evidence-dir`, and replaying its receipt. Record prerequisites, interpreter and OS, failures, interventions, and elapsed time for every attempt. Aim for at least 30 first-time participants per operating system and report per-platform uncertainty with the observed success rate. The study requires independent participants and has yet to run.

### Interpret the sample size

Even 30 on-time unassisted successes out of 30 would give a one-sided 95% exact lower bound of **90.50%** under independent sampling. The two-sided 95% interval would be **88.43% to 100%**. The existing acceptance rule compares the observed rate with 95%. A separate study designed to support a 95% population lower bound would need at least 59 attempts per OS with no unsuccessful attempts, 93 with one, or 124 with two. Those are minimum qualifying counts for the stated outcomes. Choose a fixed sample size before collecting observations, and account for expected failures and dependence when designing a new study. [Planning scenarios](release-evidence/onboarding-design-95.json) · [Exact binomial limits from NIST](https://itl.nist.gov/div898/software/dataplot/refman2/auxillar/exacbino.htm)

```sh
python -m benchmarks.onboarding_design --attempts 30 --unsuccessful 0
```

### Enroll volunteers

First-time Linux and macOS users can volunteer before opening the quick start. The public sign-up collects the volunteer role and platform. An observer confirms eligibility and consent before adding a pseudonymous participant to the private roster. Keep pip reports, receipts, and the roster in the private study directory. If someone has already tried the demo, their feedback can help identify setup problems, but their prior attempt stays outside the observed cohort. [Volunteer sign-up](https://github.com/rudycelekli/verify-anything/issues/new?template=study_volunteer.yml) · [First-use feedback](https://github.com/rudycelekli/verify-anything/issues/new?template=first_use.yml)

1. Choose how you can help and which platforms you have available in the public form. Use a short title without contact details.
2. For a first-use session, wait for the observer before running the demo. The observer confirms eligibility, explains what will be collected, and asks for consent before enrollment. The timed task is to install the alpha and replay an accepted demo result within five minutes. Arranging the session and handing off evidence happen outside that window.
3. For protected review, choose the reviewer role and agree on your responsibilities and a private channel with the study owner before receiving any evaluation material. [Protected reviewer procedure](REVIEWER.md)

Use the `onboarding-volunteer` queue for public sign-ups and `first-use-feedback` for reports from people who have already tried the demo. Confirm whether a volunteer needs a supplied wheel through the agreed private channel before starting a session. [Volunteer queue](https://github.com/rudycelekli/verify-anything/issues?q=is%3Aissue%20is%3Aopen%20label%3Aonboarding-volunteer) · [First-use feedback queue](https://github.com/rudycelekli/verify-anything/issues?q=is%3Aissue%20is%3Aopen%20label%3Afirst-use-feedback)

### Score a preregistered cohort

Create a directory outside Git worktrees owned by the observer and accessible only to that account, for example with `mkdir -m 700 "$study_root"`. Verify that each participant is a first-time user. Write the exact wheel hash and a pseudonymous roster in `draft.json`. Use a separate plan for each delivery route so success installing a supplied wheel does not get pooled with success downloading the public package.

```json
{
  "schema_version": 4,
  "study_id": "first-use-01",
  "classification": "observer-recorded",
  "delivery_route": "public-download",
  "wheel": {
    "path": "candidate.whl",
    "sha256": "WHEEL_SHA256",
    "public_source": {"url": "https://github.com/OWNER/REPO/releases/download/TAG/WHEEL_FILE.whl", "is_direct": true}
  },
  "roster": [{"participant": "p001", "platform": "Linux", "architecture": "x86_64"}]
}
```

For the public GitHub route, use the exact release URL from the quick start without its SHA-256 fragment. The pip command still includes the fragment. The current public-download protocol retries once on the same pinned URL within the timed attempt. It keeps the study bound to one install source. An index route uses the approved file URL reported by pip with `is_direct` set to `false`. Use a separate frozen plan for each public source. For `supplied-wheel`, omit `public_source`. Pip must report a direct install from a local wheel file. [pip installation report format](https://pip.pypa.io/en/stable/reference/installation-report/)

Record the architecture of the Python interpreter the participant will use. Before the timed attempt, the observer can run `python -c "import platform; print(platform.machine())"` with that interpreter. Use `x86_64` for Intel and AMD 64-bit Python and `arm64` for 64-bit ARM Python, including interpreters that report `aarch64`. On an Apple silicon Mac, an Intel Python running under Rosetta belongs in the `x86_64` group.

With the pinned wheel installed, save the exact instructions to be shown to participants and the observer procedure in `protocol.md`. For alpha 8, copy the protocol matching the delivery route. Supply the local wheel before timing a `supplied-wheel` session. For another release pin, adapt the instructions before freezing. Freeze before any attempt and log the returned plan hash in the observer's study record. The freeze command validates the wheel and roster, pins the protocol bytes, and records the UTC freeze time in a new plan. [Public-download protocol](FIRST_USE_PROTOCOL.md) · [Supplied-wheel protocol](OFFLINE_FIRST_USE_PROTOCOL.md)

If the participant commands change after freezing, preserve the original plan and protocol. Freeze the updated commands under a separate study ID and log which plan will be used for new enrollment. Keep observations tied to the plan participants actually followed.

```sh
plan_sha=$(python -m benchmarks.onboarding_study --root "$study_root" \
  --freeze-draft draft.json --protocol protocol.md --out plan.json)
```

Keep a private `observer-log.json` array. For every observed attempt, record `participant`, `status` (`completed`, `failed`, or `abandoned`), `elapsed_seconds`, and `assisted`. For failed or abandoned attempts, include a short `failure_stage` such as `install` or `replay`.

For each completed attempt, also record UTC `started_at` when the participant opens the quick start and UTC `finished_at` after the observer sees the accepted replay. Save timestamps in ISO 8601 format with a UTC offset, such as `2026-12-01T15:00:00.000000Z`. Check that the observer and participant clocks agree before the session. The scorer compares the observer's window with the frozen plan and the timestamps in the demo receipt and replay. It applies the five-minute limit to the longer of the recorded elapsed time and the observed UTC window. An absent or inconsistent window remains in the denominator as `timing_unverified`.

Use a fresh virtual environment with pip 23 or newer for each trial. Add `--report install.json` to the frozen protocol's install command and have the observer confirm the install ran to completion. For a supplied wheel the command is `python -m pip install --report install.json ./WHEEL_FILE.whl`. Keep reports private because pip can record local file paths. Copy each observer's original report into `install-reports/<participant>.json`. [pip installation report format](https://pip.pypa.io/en/stable/reference/installation-report/)

Include replay capture in the frozen protocol. Have the participant redirect replay output to a fresh file, then display it. Record completion after observing exit code 0 and the accepted result.

```sh
verify-anything replay RUN_ID --evidence-dir demo-evidence > replay.json
cat replay.json
```

For a completed session, place the privately received `install.json`, `replay.json`, and `demo-evidence/` together in a local handoff directory. Import the handoff using the participant's registered ID and the latest logged plan.

```sh
python -m benchmarks.onboarding_intake --root "$study_root" \
  --plan plan.json --plan-sha "$plan_sha" --participant p001 --source "$handoff_dir"
```

If your private channel accepts attachments, package the same three items after timing has ended. Use a new ZIP filename in the participant's working directory and record its SHA-256 with the private handoff.

```sh
(umask 077 && .venv/bin/python -I -m zipfile -c handoff.zip install.json replay.json demo-evidence) &&
  .venv/bin/python -I -c 'import hashlib; from pathlib import Path; print(hashlib.sha256(Path("handoff.zip").read_bytes()).hexdigest())'
```

The observer can import the ZIP directly. Use the digest recorded at transfer.

```sh
python -m benchmarks.onboarding_intake --root "$study_root" \
  --plan plan.json --plan-sha "$plan_sha" --participant p001 \
  --archive "$handoff_zip" --archive-sha256 "$handoff_sha"
```

The ZIP importer verifies the digest and checks member names and sizes before staging files privately. It accepts at most 64 entries and 1 MiB of ZIP bytes or unpacked data. It runs the same evidence checks as directory intake and returns the archive SHA-256 alongside the verified report hashes and receipt ID.

Hosted Linux and macOS imported ZIPs for both delivery routes using the exact published alpha 8 wheel. All four synthetic scores reproduced offline from the retained proofs. In the separate direct-download matrix, 15 of 16 configurations passed initially. One macOS download received repeated HTTP 500 responses and passed on retry with the original wheel pin. [Handoff ZIP and score evidence](release-evidence/0.1.0a8-handoff-zip-09a1b19.json)

The importer checks the pinned wheel, installation route, participant's interpreter and platform, and accepted demo replay. The demo must start at or after the roster freeze, or at or after the participant's own enrollment for a rolling roster. It saves both reports and only the evidence bundle referenced by the accepted replay. A repeated import of the same handoff returns the same hashes. An invalid handoff leaves the study's evidence unchanged. The importer rechecks the source revocation ledger just before publishing the copy. If a participant withdraws a receipt after import, record the request privately, revoke the corresponding receipt in the study's local evidence store, and rescore before relying on an earlier report. Keep the observer log, timing, consent, and intervention notes in the private study record.

If an import is interrupted after saving the handoff, use the same command with `--recover` in place of the source or archive arguments. It revalidates the stored reports and receipt against the plan and returns their hashes. If the handoff was never saved, import from the original transfer.

The hosted alpha 8 workflow recovered identical hashes for both install routes on Linux and macOS. These four recoveries used synthetic sessions. The separate public-download smoke matrix passed 15 of 16 configurations on the first run and all 16 after retrying one wheel hash mismatch with the original pin. [Pinned recovery evidence](release-evidence/0.1.0a8.json) · [Hosted run](https://github.com/rudycelekli/verify-anything/actions/runs/46678637945)

The published-alpha workflow rehearses this import on Linux and macOS using the literal participant commands and the published wheel. It forces one failed download and verifies that the second install keeps the original source and hash. The resulting synthetic completion still imports on both hosts. The workflow also verifies an identical intake retry and rejection of a pip report naming a different wheel. The `participant-protocol.json` artifact records the intake and scoring hashes. Each platform also retains `participant-handoff-proof/` with the pinned wheel, plan, reports and accepted demo evidence. A separate job uses the downloaded files to reproduce both synthetic scores byte for byte. [Published-alpha workflow](../.github/workflows/release-consumer.yml) · [Pinned retry evidence](release-evidence/0.1.0a8-observed-retry-b6dc1bc.json)

The same workflow rehearses the supplied-wheel protocol separately. It retains `supplied-wheel-protocol.json` and `supplied-wheel-handoff-proof/` and checks that intake rejects a report with the correct wheel hash and a public download URL. The resulting synthetic score can be replayed with the same command below.

Both hosted protocols also rejected a receipt withdrawn while the handoff copy was being staged. The observer's store retained only the clean handoff, and scoring that copy still reproduced on both hosts. [Pinned withdrawal controls](release-evidence/0.1.0a8-handoff-withdrawal-4de8886.json)

The published alpha 8 rehearsal also checked both routes with a shadow verifier module on `PYTHONPATH`. The isolated demo and replay succeeded on Linux and macOS, and the workflow reproduced all four synthetic scores from their retained receipts. [Pinned protocol and report hashes](release-evidence/0.1.0a8.json) · [Hosted run](https://github.com/rudycelekli/verify-anything/actions/runs/46677552642)

From a checkout of the workflow revision with the exact wheel installed, set the downloaded proof directory to mode `0700` and replay its score. Use the score hash recorded in `participant-protocol.json`.

```sh
python -m benchmarks.onboarding_handoff_check --root "$proof_dir" --report-sha256 "$score_sha"
```

The repository retains all four alpha 8 synthetic handoffs from Linux and macOS, covering public downloads and supplied wheels. The archive includes the original reports, frozen plans, protocols, accepted receipts, and pinned wheel. It keeps the scores replayable after Actions artifacts expire. [Handoff archive](release-evidence/archives/0.1.0a8-participant-handoffs-46734916006.tar.gz) · [Original artifact and score hashes](release-evidence/0.1.0a8-participant-handoff-archive.json)

From the repository checkout, replay the four scores offline with Python 3.11 or newer. Use a fresh `alpha8-handoff-replay` directory. The loop checks each proof against its original score hash.

```sh
(
  set -e
  archive=docs/release-evidence/archives/0.1.0a8-participant-handoffs-46734916006.tar.gz
  root="$PWD/alpha8-handoff-replay"
  printf '%s  %s\n' 4d24eb006b9c0ca9a812bf3f514deea614a79a91aa69afe4ef72231036bd1a78 "$archive" |
    shasum -a 256 -c
  mkdir -m 700 "$root"
  mkdir -m 700 "$root/proofs" "$root/source"
  tar -xzf "$archive" -C "$root/proofs"
  git archive 20f587ca51a758fb45654bb7359c02fd1df438c1 benchmarks | tar -xf - -C "$root/source"
  python3 -m venv "$root/venv"
  wheel="$root/proofs/ubuntu-24.04/public-download/verify_anything-0.1.0a8-py3-none-any.whl"
  printf '%s  %s\n' fe8ebb7e7611e4aea002427733b63ee236ce440bbb21922faf45187e9173ca24 "$wheel" |
    shasum -a 256 -c
  PIP_CONFIG_FILE=/dev/null "$root/venv/bin/python" -I -m pip --isolated --disable-pip-version-check \
    install --no-index --no-deps "$wheel"
  cd "$root/source"
  while read -r expected relative; do
    "$root/venv/bin/python" -m benchmarks.onboarding_handoff_check \
      --root "$root/proofs/$relative" --report-sha256 "$expected"
  done < "$root/proofs/scores.txt"
)
```

For manual filing, copy the replay output bytes to `replay-outputs/<participant>.json` and the demo evidence store to `evidence/<participant>/`. Use one filing method per participant. The observer still records failed or abandoned attempts when a completed handoff is unavailable.

Use the capture command to derive the Python version, wheel hash, replay run ID, and file hashes from the original pip and replay files. It writes a new `observations.json` and prints its hash. Completed attempts with missing or unreadable evidence stay in the file with a capture issue. The scorer validates the captured artifacts before crediting an attempt.

```sh
observations_sha=$(python -m benchmarks.onboarding_study --root "$study_root" \
  --plan plan.json --plan-sha "$plan_sha" --capture-observations observer-log.json --out observations.json)
```

With the pinned wheel installed, score from a checkout using the recorded plan hash and the frozen observations hash.

```sh
python -m benchmarks.onboarding_study --root "$study_root" \
  --plan plan.json --plan-sha "$plan_sha" \
  --observations observations.json --observations-sha "$observations_sha" \
  --out results.json
```

The report keeps every rostered attempt in the platform denominator, including missing observations, unverified installations, and demo receipts dated before the freeze. It checks the protocol, install source, and wheel digest against the frozen plan. For an observed frozen study, the participant's captured replay must follow the original demo and agree with the scorer's replay on its source run ID, verdict, checks, and snapshots.

Each verified trial must have its own demo execution. If multiple qualifying receipts carry the same execution ID, each attempt stays in the denominator as `evidence_reused`, even when the bundle hashes differ.

Schema version 4 checks the planned architecture against the original pip report, demo receipt, and replay output. Per-architecture counts, rates, and conditional exact 95% intervals appear under each platform's `by_architecture` field. A group with zero enrolled participants has no rate or interval. Use these counts to see which interpreter architectures contributed to the per-OS targets.

Timed plans also report `verified_timing_by_outcome` by OS and, for version 4 plans, by interpreter architecture. Successful, late, and assisted completions have separate sample counts, medians, and nearest-rank p95 values in seconds. The phases run from opening the quick start to the start of the accepted demo case, through its verification, the gap before replay, replay, and the observer's stop. The first phase includes setup and installation. These timings use the verified UTC window. The success deadline still uses the longer of that window and the observer's recorded elapsed time. Failed, abandoned, and unverified attempts remain in the outcome counts without phase timings.

The report separates the per-OS numbers from study eligibility. `numeric_targets_met` checks the sample counts, coverage of the roster, and success rates. `targets_met` also requires a frozen, timed observer-recorded plan. A synthetic rehearsal can satisfy the numerical rules while remaining ineligible. The command exits 0 if an eligible study meets both OS targets, 1 if targets are unmet or the study is ineligible, and 2 if the study files cannot be processed. Use version 4 for a roster frozen all at once or version 5 for rolling enrollment. Already frozen version 3 plans retain their OS-level scoring. Versions 1 and 2 can still be scored descriptively. The study owner confirms independence, timing, and observed assistance and logs the plan hash separately before the first attempt.

### Enroll participants as they volunteer

For rolling enrollment, start from the draft above with `schema_version` set to 5 and add `"enrollment_targets": {"Linux": 30, "macOS": 30}`. Choose the exact sample size per OS before any attempts. Each target must be at least 30. Set `roster` to an empty array if no one has consented. Freeze the instructions, wheel and delivery route with the same freeze command.

As participants consent, save their roster entries in a new JSON array such as `additions.json`. Use stable pseudonyms across the study. Extend the latest logged plan before any of the new participants open the quick start.

```sh
next_plan_sha=$(python -m benchmarks.onboarding_study --root "$study_root" \
  --plan plan.json --plan-sha "$plan_sha" --enroll additions.json --out plan-2.json)
```

Log the new hash separately before the sessions begin. Preserve every prior plan and use the new file and hash for the next enrollment or score. The scorer checks the entire chain, including every prior roster and the original policy. It checks each successful attempt against that participant's enrollment time. Earlier participants stay in the denominator even if their attempt is missing or ends early. Interim scores remain ineligible until both fixed enrollment targets are filled. Before deciding, the independent reviewer checks the logged plan sequence and confirms that the final packet includes every authorized enrollment.

The enrollment command publishes the current plan path and hash in `.enrollment-<initial-plan-sha256>/head.json`. For a study created before this record existed, start the first update from the latest separately logged plan. If another observer updates first, reuse your additions with the new path and hash. After an interruption, rerun with the same parent, additions file and output path to recover a complete plan the prior command wrote. Use a new output path if the old file differs or is incomplete. The command preserves the original plan files.

Before a session, verify the plan from the separate observer log and check remaining slots. This read-only command verifies the installed wheel, frozen protocol, and any rolling enrollment history. It emits platform and architecture counts without participant IDs. Exit 1 means the inspected plan differs from the locally published head. Confirm the reported head against the separate observer log before using it. Exit 2 indicates invalid evidence. An empty roster or a new plan without a published head can still pass inspection.

When a local head exists, new sessions, handoff intake, observation capture, scoring, and acceptance decisions require its exact plan path and hash. Session exports, new handoffs, observation files, and scores share a short publication lock with enrollment updates. If another observer advances the plan during preparation, confirm the new hash against the separate log and repeat the command with the current plan. Keep existing reports for reproduction and for recording a deferral or rejection.

The regression test advanced enrollment after a handoff, observation file, and score had each been prepared. All three stale publications were rejected, and each retry succeeded with the current plan. The test passed in eight hosted Linux and macOS Python configurations and locally with the pinned alpha 8 wheel. The same published wheel passed four hosted rehearsals across both delivery routes. [Pinned concurrency and release evidence](release-evidence/0.1.0a8-onboarding-publication-347ae8a.json)

```sh
python -m benchmarks.onboarding_study --root "$study_root" \
  --inspect-plan --plan plan.json --plan-sha "$plan_sha"
```

After consent and enrollment, export the exact frozen instructions for that participant. Use a new output filename inside the private study directory. The command checks the current plan, verifies the protocol and installed wheel, and refuses a participant with an existing observer record or handoff. It reads `observer-log.json` if present. Pass `--observer-log` if you store the current log under another name.

```sh
python -m benchmarks.onboarding_study --root "$study_root" \
  --plan plan.json --plan-sha "$plan_sha" \
  --prepare-session p001 --out session-p001.md
```

The command prints the participant's enrolled platform and architecture, delivery route, and protocol hash. Keep this summary private. Show the exported instructions to the participant when timing begins. Exporting leaves the roster and observation log untouched and does not start the clock. For a supplied-wheel session, give the participant the pinned wheel before timing.

Hosted Linux and macOS exported the frozen instructions for both delivery routes and then replayed the accepted demo in all four synthetic sessions. The retained reports bind each export to the published alpha 8 wheel and the corresponding protocol hash. [Pinned session preparation results](release-evidence/0.1.0a8-session-prep-284c419.json)

When resuming a study after a handoff or interruption, preview the current roster against the private draft observer log.

```sh
python -m benchmarks.onboarding_study --root "$study_root" \
  --inspect-progress --plan plan.json --plan-sha "$plan_sha" --observer-log observer-log.json
```

Omit `--observer-log` before recording any attempts. The command reports aggregate counts by OS and rejects a stale rolling plan. `awaiting_session` means the plan includes the participant and the study has neither an observation nor a handoff. `handoff_without_observation` means a handoff file or evidence directory is present and the observer still needs to reconcile it with the original session record. Recorded attempts use the scorer's evidence and timing checks in preview mode. The preview, score, and review replay recheck ledgers after processing the cohort. A withdrawal detected on this final check stops the operation. Run it again against the updated evidence. The affected attempt stays in the denominator. The command returns the log hash when supplied, writes no study files, and leaves acceptance to the formal score and independent review.

Hosted rehearsals on Linux and macOS found an imported handoff awaiting an observer record, then matched its synthetic replay after reading the log. The public-download and supplied-wheel routes produced the same preview counts. The separate public install matrix passed all 16 configurations on the first attempt with the same alpha 8 wheel. [Exact wheel and report hashes](release-evidence/0.1.0a8-onboarding-progress-deac203.json)

The alpha 9 candidate checks withdrew the first of two receipts during the second replay. The scorer stopped before writing a report. A fresh score kept both attempts and credited one success. All eight hosted Linux and macOS Python configurations passed this check and the historical deferral check. [Pinned scoring evidence](release-evidence/0.1.0a9-onboarding-cohort-942fa38.json)

### Record the review decision

Have a reviewer inspect the private enrollment and consent records, the frozen plan, observer log, and original evidence. The reviewer writes a private `review.json` with `schema_version: 1`, the exact `report_sha256`, distinct pseudonymous `reviewer` and `observer` identifiers, a UTC `decided_at` timestamp, and a `decision` of `ACCEPT`, `REJECT`, or `DEFER`. The `checks` object records four explicit booleans named `first_use_and_consent`, `preregistration_and_custody`, `timing_and_assistance`, and `reviewer_independent`. Keep the reasoning and identities in the authorized private study record. Log the review hash separately.

```sh
python -m benchmarks.onboarding_review --root "$study_root" \
  --plan plan.json --observations observations.json \
  --report results.json --report-sha256 "$results_sha" \
  --review review.json --review-sha256 "$review_sha" --out review-record.json
```

Use the same scorer revision that generated the results. The command recomputes the report from the original evidence and records the declared decision only if the report matches. Acceptance requires an eligible cohort that meets both OS targets and all four declared checks. A recorded rejection or deferral returns 1. An invalid declaration or mismatched evidence returns 2. The record binds the bytes and declared checks. The study owner still verifies reviewer identity and independence through the approved channel.
