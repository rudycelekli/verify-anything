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

Pass `--replay-demo` when the wheel supports `demo --evidence-dir`. This also saves the three bundled demo cases and replays each after the demo process exits. Each replay must preserve the verdict and mandatory checks and identify the original evidence run. The `demo_to_first_replay` metric covers saving the evidence and replaying the accepted case. It is measured after installation and the ordinary CLI checks.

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
