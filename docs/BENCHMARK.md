# Verify Anything development benchmark

This benchmark measures whether the verifier reaches the declared verdict on reproducible local software, structured data, and filesystem outcomes. It evaluates the outcome snapshots directly. The corpus, contracts, expected labels, and reference oracles are visible development fixtures. Ten authored templates each yield ten parameterized contracts.

## Exact-wheel results

### Public alpha 0.1.0a8

The published wheel has SHA-256 `fe8ebb7e7611e4aea002427733b63ee236ce440bbb21922faf45187e9173ca24`. In the post-publication run, both systems rebuilt the public source archive into the exact same wheel. Python 3.12 ran the full benchmark and five fresh installs. Python 3.11, 3.13, and 3.14 each installed the published download in a fresh environment and replayed all three demo verdicts. The repository retains the artifact and source report hashes, interpreter patch versions, and summarized results after the workflow's downloadable artifacts expire. [Release evidence record](release-evidence/0.1.0a8.json) · [Post-publication run](https://github.com/rudycelekli/verify-anything/actions/runs/46591692943) · [Original release build](https://github.com/rudycelekli/verify-anything/actions/runs/46571966345) · [GitHub release](https://github.com/rudycelekli/verify-anything/releases/tag/v0.1.0a8)

| Measurement | Hosted Linux | Hosted macOS |
| --- | ---: | ---: |
| Development labels matched | 300/300 | 300/300 |
| Workflow labels matched | 36/36 | 36/36 |
| Clean-room attempts with all three demo replays, across four Python versions | 8/8 | 8/8 |
| Median time to save demo evidence and replay the accepted case, after installation on Python 3.12 | 126 ms | 197 ms |

The expanded compatibility run added Linux ARM64 and Intel macOS. Both architectures installed the same public wheel on Python 3.11 through 3.14 and replayed all three demo verdicts. In total, that run passed 24 fresh installations across 16 combinations. The evidence record retains the eight additional platform and interpreter entries. [Expanded compatibility run](https://github.com/rudycelekli/verify-anything/actions/runs/46592794075)

The direct public-download run installed that wheel from GitHub in 16 fresh environments, one on each supported OS, architecture, and interpreter combination. Every environment replayed all three demo verdicts. The elapsed time from environment setup through the first accepted replay ranged from 3.29 to 8.09 seconds across the 16 single attempts. The evidence record retains their timings and report hashes. [Direct public-install run](https://github.com/rudycelekli/verify-anything/actions/runs/46614296695) · [Release evidence record](release-evidence/0.1.0a8.json)

Five additional native macOS attempts exercised signed portable handoff. Each replayed the accepted case in a second clean environment and rejected a different public key. These measurements use synthetic fixtures and a maintainer-operated workflow. Independent onboarding and protected outcomes remain open.

Across the six public workflow groups, the verifier accepted 0 of 18 invalid outcomes and the authored task-visible tests accepted 11 of 18. The difference was −61.1 percentage points, with a descriptive paired group-bootstrap interval of −66.7 to −50.0 points. The verifier and the deterministic reference agreed on all 36 outcomes. The case authors also wrote the visible tests and reference. [Paired comparison method](REVIEWER.md#compare-independent-baselines)

For exact release reproduction, use source revision [`b0e1ba2`](https://github.com/rudycelekli/verify-anything/commit/b0e1ba26c8e2064ce141186ad9004df875312048) and the published wheel. Compare the outputs from the [reproduction commands](#reproduce-the-run) and the [workflow matrix](#multi-artifact-workflow-regressions) with the hosted manifest fingerprints below. The two runner reports recorded these same hashes. Timings can vary by host.

Download both package files from the release. From the current checkout run the [release reproduction script](../.github/scripts/reproduce-release.sh) with the downloaded files and a new results directory. It uses the benchmark code from the pinned source distribution and installs the matching wheel offline in a disposable environment. Set `VA_RELEASE_PYTHON` to a Python 3.11 or newer executable if needed.

```sh
sh .github/scripts/reproduce-release.sh \
  verify_anything-0.1.0a8-py3-none-any.whl fe8ebb7e7611e4aea002427733b63ee236ce440bbb21922faf45187e9173ca24 \
  verify_anything-0.1.0a8.tar.gz 6732b998ef41f6a5d1220c5a04e0f5b128ff13d81d2bf0a5788965d7d7676cdb \
  alpha8-results
shasum -a 256 alpha8-results/*-manifest.json
```

Verify the regenerated outcomes against the hosted Linux and macOS fingerprints.

```sh
python -m benchmarks.release_benchmark_check --results alpha8-results \
  --evidence docs/release-evidence/0.1.0a8-benchmark-fingerprints.json
```

The checker covers the distribution checksum list, three fixture manifests, per-method verdicts for all 336 cases, workflow check results and snapshot digests, evaluator intervention results, repeatability, reliability counts, and accepted-receipt completeness. Timings, host details, and execution IDs can vary between runs. An outcome mismatch exits 1 and names the affected section. Invalid or incomplete input exits 2. The published-alpha workflow runs this check on both platforms. [Pinned fingerprints and hosted report hashes](release-evidence/0.1.0a8-benchmark-fingerprints.json)

A maintainer-operated macOS rehearsal using those two release downloads matched all 336 authored verdicts, reproduced the three manifest hashes below, and passed five clean-room install and replay attempts. The median time to save the demo evidence and replay the accepted case was 138 ms on that host, after installation.

Maintainers can run the [published-alpha workflow](../.github/workflows/release-consumer.yml) with the release tag and both approved hashes. It rebuilds the hash-pinned source archive on Linux x86-64 and macOS ARM64 using its locked build requirements and release commit timestamp. Each runner compares the rebuilt wheel byte for byte and repeats the offline benchmark under Python 3.12. The separate direct-download matrix installs the published wheel from GitHub on all 16 combinations of Python 3.11 through 3.14, Linux x86-64, Linux ARM64, macOS Intel, and macOS ARM64. The comparison job verifies each pip report's URL, hash, interpreter, and architecture. Its `published-direct-install-summary-attempt-*` artifact gives one automated start-to-first-replay timing per configuration. Keep these single-run timings separate from the five-attempt offline measurements and independent human timings.

The published-alpha workflow also runs the literal README install and replay commands on Linux x86-64 and Apple silicon. It checks the installed wheel's public URL and digest, confirms an existing environment is preserved, and records the README hash and separate timings in `readme-quick-start.json` for each host. The alpha 8 evidence record keeps the exact README revision, timings and receipt hashes. When reproducing a historical release whose pin differs from the current README, set the workflow's `check_readme` input to false. [Release evidence record](release-evidence/0.1.0a8.json)

The README check also injects a download failure with a missing CA certificate file. It retries in a different virtual environment, verifies an accepted replay against the pinned wheel, and checks that the original environment's files are unchanged. The frozen participant protocol retains its original steps.

A separate control fails only the first pip process. The literal quick start retries once in the same newly created environment. The workflow records both pip invocations, checks that they use the same pinned wheel URL, and verifies the accepted replay. A persistent failure stops the demo and leaves the user free to choose a new environment or the offline fallback.

The same workflow runs the literal offline fallback with unusable HTTP proxies. It first supplies a modified wheel and checks that the preflight rejects it before creating the environment. It then installs the exact local wheel, validates pip's file origin and digest, and replays the accepted receipt. The `offline_install` result is included in each host's `readme-quick-start.json`.

The revised alpha 8 quick start passed on Linux x86-64 and macOS ARM64. On both hosts, a fresh environment recovered from the induced download failure and replayed the accepted demo while preserving the old environment and an unrelated `demo-evidence` file. The offline fallback reported a missing wheel and rejected altered bytes before setup, then replayed the accepted demo from the approved local wheel. These automated recovery checks use the same published wheel as the 16-configuration install matrix. [Pinned recovery receipts](release-evidence/0.1.0a8.json) · [Hosted run](https://github.com/rudycelekli/verify-anything/actions/runs/46667077134)

The current quick start runs the demo and replay in Python's isolated mode. A local control made the previous offline instructions import a test module on `PYTHONPATH` and fail. The revised instructions replayed the approved wheel. Linux and macOS then passed both the online and offline routes with the same shadowing control. [Pinned isolation receipts](release-evidence/0.1.0a8.json) · [Hosted run](https://github.com/rudycelekli/verify-anything/actions/runs/46676703378)

#### Public download reliability across runs

The direct-install summary retains each configuration's initial result and every reported retry. It counts first-attempt passes, unobserved first attempts, and recoveries after a recorded failure separately. When pip rejects a wheel hash, the attempt records the failed step and report digest. Use the first-attempt count to assess immediate availability and the latest-attempt count to assess whether the matrix eventually passed.

#### Alpha 9 public install timing

The first public alpha 9 matrix passed all 16 configurations. From fresh environment setup through the first accepted demo replay, the median was **4.10 s** and observed times ranged from **2.93 to 11.06 s**. Environment creation accounted for **9.14 s** of the slowest observation on Intel macOS with Python 3.13. Each configuration contributed one automated sample. [Per-phase measurements](release-evidence/0.1.0a9-install-profile.json) · [Hosted download run](https://github.com/rudycelekli/verify-anything/actions/runs/46751475352)

![Alpha 9 first replay times by Python version and runner, with environment creation the largest phase in all 16 observations.](images/alpha9-public-install-profile.png)

Reproduce the profile from the retained raw reports. The script checks that the reconstructed install summary matches the published release evidence before it computes the phase timings. Omit `--chart` to reproduce the JSON with the Python standard library. The figure uses Matplotlib 3.10.8. [Raw attempt archive](release-evidence/archives/0.1.0a9-public-install-attempts.tar.gz)

```sh
archive=docs/release-evidence/archives/0.1.0a9-public-install-attempts.tar.gz
printf '%s  %s\n' c38a3db5dd558badd4a11ffcb03e96ceae86404cef25a50ca800718bc6ae4d2e "$archive" |
  shasum -a 256 -c &&
  mkdir alpha9-attempts &&
  tar -xzf "$archive" -C alpha9-attempts &&
  python -m benchmarks.public_install_profile --attempts-root alpha9-attempts \
    --evidence docs/release-evidence/0.1.0a9-public.json \
    --out alpha9-install-profile.json --chart alpha9-install-profile.png
```

#### Alpha 9 offline setup and three-verdict replay

With the public alpha 9 wheel staged, eight alternating pairs on each host measured from setup through all three demo replays. Median venv and pip setup plus replay took **2.08 s** on Linux x86-64 and **3.06 s** on Apple silicon. The uv route took **0.23 s** and **0.47 s**. All 96 hosted receipts matched, and both routes rejected an altered wheel before setup and preserved an existing environment. The measurements exclude downloading the wheel and obtaining uv. [Offline guide](ALPHA9_OFFLINE.md) · [Exact wheel and paired trials](release-evidence/0.1.0a9-offline-pairing.json)

![Paired alpha 9 offline setup and replay times for pip and uv on hosted Linux and macOS.](images/alpha9-offline-install.png)

With the published wheel in the working directory and uv 0.11.7 installed, repeat the same alternating comparison.

```sh
python -m benchmarks.offline_install_comparison --readme docs/ALPHA9_OFFLINE.md \
  --repository rudycelekli/verify-anything --version 0.1.0a9 \
  --wheel ./verify_anything-0.1.0a9-py3-none-any.whl \
  --wheel-sha256 dc1d0907f1d67ac78358ac676737e16568448ac7e266d14defb1b13cd397d961 \
  --automatic-demo --pairs 8 --out alpha9-offline-comparison.json
```

#### Alpha 8 public download reliability

Across 12 retained hosted matrices for the same alpha 8 wheel, **174 of 192 configuration-runs passed on the first attempt**, ranging from 10 to 16 of 16 per run. All **192 of 192** had passed by the final attempt. The same configurations recur across runs, so these counts describe the retained automation runs. Independent onboarding results are tracked separately. [Run-level counts and artifact hashes](release-evidence/0.1.0a8-install-reliability-summary.json)

![Across 12 retained alpha 8 matrices, first-attempt passes ranged from 10 to 16 of 16. Every configuration passed after retries where needed.](images/alpha8-install-reliability.png)

Regenerate the figure from the retained JSON records with Matplotlib 3.10.8.

```sh
python -m benchmarks.plot_release_installs \
  --evidence-dir docs/release-evidence --out docs/images/alpha8-install-reliability.png
```

The 18 failed first attempts all rejected a wheel hash mismatch. Failures appeared on every runner type and Python version. Each cell below had 12 first attempts. These counts describe the observed failures, and the available traces leave the cause unresolved. [Per-run failure records](release-evidence/0.1.0a8-install-reliability-summary.json)

The retained pip output records **18 distinct rejected SHA-256 digests**. Pip printed exact sizes for 15 responses, all between **429 and 431 bytes**. The published wheel is **48,179 bytes**. The remaining three failures exposed a digest without an exact size. The records do not establish what generated those responses. [Reconstructed failure evidence](release-evidence/0.1.0a8-download-failures.json)

```sh
python -m benchmarks.public_download_failures \
  --evidence docs/release-evidence/0.1.0a8-install-reliability-summary.json \
  --out alpha8-download-failures.json
```

| Runner | 3.11 | 3.12 | 3.13 | 3.14 | Total |
| --- | ---: | ---: | ---: | ---: | ---: |
| Linux x86-64 | 2 | 1 | 1 | 2 | 6 |
| Linux ARM64 | 0 | 2 | 1 | 0 | 3 |
| macOS ARM64 | 1 | 1 | 1 | 1 | 4 |
| macOS Intel | 1 | 0 | 2 | 2 | 5 |

Use `--configuration-table` in place of `--out` to reproduce the table.

The repository archives all 210 raw attempt reports for these 12 matrices, including the 18 failed first attempts. The archive contains automated GitHub runner reports. Its SHA-256 and report counts are in the rollup. The earliest run's report bytes were preserved under numbered attempt directories, using the hosted run's verified attempt number. This evidence is kept in the repository outside the Python distributions. [Attempt archive](release-evidence/archives/0.1.0a8-public-install-attempts.tar.gz) · [Recorded summary digests](release-evidence/0.1.0a8-install-reliability-summary.json)

To audit every archived matrix from a checkout, run this offline with Python 3.11 or later. The command verifies the pinned index and archive, recomputes each summary from its reports, and checks the per-run and overall counts before writing the audit.

```sh
python -m benchmarks.public_install_archive \
  --evidence docs/release-evidence/0.1.0a8-install-reliability-summary.json \
  --evidence-sha256 50d09335749d79bf0081afc098a4669060e14c28135e47f303897d68cbda9f81 \
  --out alpha8-archive-audit.json
```

The audit records 174 first-attempt passes across 192 configurations and 192 final passes. CI checks that the resulting JSON has SHA-256 `2e1450c02b6f8dbd520d81b4baa293d96e4f5a8fcf3f888b5e0006934cdbe46a`.

From the repository checkout, verify and unpack the archive, then rebuild the summary against its recorded digest. This example reproduces run `46719758726` offline. Use `recomputed_summary_sha256` for older rows that include that field. Those digests bind the current summary format to the preserved reports.

```sh
archive=docs/release-evidence/archives/0.1.0a8-public-install-attempts.tar.gz
printf '%s  %s\n' f0535db069b728bcfc8669756765b98f76f2ebd083bdadb1400378410d37be54 "$archive" |
  shasum -a 256 -c &&
  mkdir alpha8-attempts &&
  tar -xzf "$archive" -C alpha8-attempts &&
  python -m benchmarks.public_install_summary --root alpha8-attempts/46719758726 \
  --repository rudycelekli/verify-anything --version 0.1.0a8 \
  --wheel-sha256 fe8ebb7e7611e4aea002427733b63ee236ce440bbb21922faf45187e9173ca24 \
  --source-sha256 6732b998ef41f6a5d1220c5a04e0f5b128ff13d81d2bf0a5788965d7d7676cdb \
  --expected-summary-sha256 05ab9402eb72be832aa38863ae546592bacab28a82926b282b005e8175d806a3 \
  --out alpha8-replayed-summary.json
```

While the GitHub Actions artifacts are available, the same reports are downloadable with `gh run download RUN_ID --repo rudycelekli/verify-anything --pattern 'published-smoke-*'`.

A digest mismatch exits 2 before writing the summary. A verified summary that still contains failed or missing final configurations is written with exit 1. A local recheck matched both the 16-attempt current run and the 21-attempt legacy run, including five retry bundles. Changing a recorded timing caused exit 2 before output. [Reproduction record](release-evidence/0.1.0a8-install-reliability-summary.json)

Before counting a report as successful, the summary now checks the recorded environment creation and install exits, the three demo verdicts and their replays, and the timing derived from the recorded elapsed nanoseconds. After this change, all 12 archived summaries and one additional hosted summary reproduced byte for byte. The 226 reports include 208 successful installs and 18 failures. [Report audit](release-evidence/0.1.0a8-install-report-audit.json)

Reprocessing two retained alpha 8 runs showed **11/16** and **12/16** first-attempt passes. All nine failures rejected a wheel hash mismatch. Both runs reached **16/16** after retrying the failed configurations with the original pin. These are hosted observations for two runs. [Retained run summaries](release-evidence/0.1.0a8.json)

A later run passed **10/16** first attempts. Pip rejected six mismatched downloads that it reported as 429–431 bytes. Retrying just those configurations with the original pin brought the matrix to **16/16**. A local follow-up verified four canonical requests and four fresh-query requests, leaving the failure cause unresolved. [Run and failed download receipts](release-evidence/0.1.0a8-handoff-withdrawal-4de8886.json)

The quick start retries a failed direct install through GitHub's public asset API. Linux and macOS both replayed the approved wheel after an induced failure and stopped when the alternate route returned altered bytes. The separate direct-download matrix passed **14/16** on its first attempt and **16/16** after retry. Both failed traces show a GitHub redirect and a hash mismatch. The final responses remain unobserved. [Pinned recovery evidence](release-evidence/0.1.0a8-asset-api-recovery-3f2320b.json)

A later macOS run received HTTP 403 from the asset API. The quick start now retries the original URL once when the API request fails. Linux and macOS recovered from a simulated 403, installed the original pinned wheel, and replayed its receipt. The same hosted controls rejected altered bytes before running the demo. [Pinned HTTP 403 recovery evidence](release-evidence/0.1.0a8-asset-api-denied-recovery-77fcb8b.json)

The quick start also verifies the asset API response before passing it to pip. In hosted Linux and macOS controls, a simulated successful API response supplied different bytes. Both quick starts rejected those bytes, retried the original pinned URL, and replayed the demo. When the final online attempt was also forced to fail, the quick start stopped before the demo and a fresh retry preserved the earlier environment. The same run's separate direct-download matrix passed all 16 first attempts, and all 64 follow-up probes returned the approved wheel. [Hosted controls and direct-download results](release-evidence/0.1.0a8-invalid-asset-recovery-706d0b0.json)

The offline handoff control forces both direct installs and the asset API request to fail. The online command exits before the demo and tells the reader to use the offline steps. Linux and macOS then installed the same pinned wheel and replayed the demo in a fresh environment with HTTP proxies pointed at an unavailable local address. The earlier environment's files and symlinks kept their original identities. [Pinned offline handoff evidence](release-evidence/0.1.0a8-offline-after-exhaustion-d3b8f63.json)

The quick start sets pip's connection retries to zero and its socket timeout to 10 seconds so it can move to the next download route sooner. In one Apple silicon loopback run per condition on Python 3.12, HTTP 503 produced one request in 0.30 s, down from six requests in 7.83 s with the previous instructions. A connection that sent no headers returned in 10.31 s. The previous command was still running at the 25-second observation limit. A second local run on Python 3.14 reproduced the request counts and timeout outcomes. Hosted Linux and macOS replayed the pinned wheel after simulated API denial and altered responses. The separate live direct-install matrix passed all 16 first attempts. [Pinned network measurements](release-evidence/0.1.0a8-quick-start-network.json) · [pip socket and retry options](https://pip.pypa.io/en/stable/cli/pip/#general-options)

```sh
git show 22e02f650b5c31279505d8c77f5ece0c27588b0c:README.md > network-baseline.md
python -m benchmarks.quick_start_network --baseline network-baseline.md --candidate README.md \
  --repository rudycelekli/verify-anything --version 0.1.0a8 \
  --wheel-sha256 fe8ebb7e7611e4aea002427733b63ee236ce440bbb21922faf45187e9173ca24 \
  --out quick-start-network.json
```

Set `probe_downloads` to compare the canonical wheel URL with a fresh query string after each smoke attempt. The probe alternates request order and checks both response bodies against the same wheel hash. It records status, size, media type, digest, and timing in `release-download-probe.json`. It keeps signed redirect URLs and response bodies out of the report. Probe results are separate from install outcomes and participant trials.

With `probe_downloads` enabled, the smoke attempt also records redacted metadata from pip's own request in `install-replay.json`. The trace includes allowlisted response hosts, numeric HTTP statuses including nonstandard codes, and reported content lengths. It also records pip's exact byte counts where available and the expected and observed SHA-256 values when verification fails. Rounded size displays such as `48 kB` are excluded from the byte counts. The report drops signed URLs, request paths, response bodies, and pip's verbose output. These instrumented timings include logging overhead.

The first instrumented matrix passed 15 of 16 installs on the first attempt and all 16 on retry. The failed Linux attempt recorded a GitHub redirect and the rejected digest. The trace did not capture the final response metadata. All four follow-up requests returned the approved wheel. The cause of the mismatched response remains unknown. [Pinned trace evidence](release-evidence/0.1.0a8.json) · [Hosted run](https://github.com/rudycelekli/verify-anything/actions/runs/46680393088)

The expanded diagnostic run recorded a GitHub redirect followed by HTTP 200 from the asset server in all 16 first-attempt traces. Every install and replay passed. A synthetic log verified nonstandard status and exact size capture, and the live run left the earlier mismatch cause unresolved. [Exact wheel and redacted traces](release-evidence/0.1.0a8-transfer-diagnostics-a8d0134.json)

The first hosted experiment verified the exact wheel in **32 of 32 requests on each route** across 16 configurations. One preceding pip install failed, and both probes on that runner then succeeded. The comparison did not reproduce the pip failure or establish a benefit from adding a fresh query string. [Hosted probe reports](https://github.com/rudycelekli/verify-anything/actions/runs/46659687614) · [Pinned summary](release-evidence/0.1.0a8.json)

Set `compare_readme` on an alpha 8 reproduction run to compare the automatic replay with the previous README at `00c5cda`. Each runner executes eight pairs in alternating order, with a fresh environment and the same exact published wheel on every trial. The `readme-comparison.json` artifact retains all trials, README hashes and paired median differences. Automated timing excludes the time a participant would spend finding and copying a run ID. [Published-alpha workflow](../.github/workflows/release-consumer.yml)

All 32 automated trials reached an accepted replay. Automatic run ID selection added a median **19 ms per pair on Linux** and **40 ms per pair on macOS** to the replay step. Median installation and demo time was around 2.9 s on Linux and 2.6 s on macOS for both versions. [Paired trial results](https://github.com/rudycelekli/verify-anything/actions/runs/46655244191) · [Pinned evidence summary](release-evidence/0.1.0a8.json)

| Manifest | SHA-256 |
| --- | --- |
| Development | `efe969584bc010d98cba73a126552cd922878c8991fc5fc51b4594a0b8fc504f` |
| Evaluator interventions | `ea601ae73f7af3b9dec79de01b4ce4ac2bda766776c3de6494a4e3c757f595ff` |
| Paired workflows | `5b92aaff200059a3d0f3ae285250cadf2264df5772f32ec17488854459fffa72` |

#### Time to first accepted replay

Across the **174 successful first attempts**, the median elapsed time from environment setup to the first accepted demo replay was **4.13 s**, with a **9.18 s p95**. Creating the environment took a median **3.19 s**. The demo and accepted replay commands together took a median **0.18 s**. [Pinned timing report](release-evidence/0.1.0a8-install-latency.json)

| Hosted runner | Successful first attempts | Environment setup median | Download and install median | Demo and accepted replay median | Total median | Total p95 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Linux x86-64 | 42 | 3.12 s | 0.57 s | 0.14 s | 3.85 s | 4.81 s |
| Linux ARM64 | 45 | 3.01 s | 0.66 s | 0.16 s | 3.87 s | 5.16 s |
| macOS ARM64 | 44 | 2.65 s | 0.95 s | 0.20 s | 3.81 s | 5.37 s |
| macOS Intel | 43 | 5.97 s | 1.25 s | 0.38 s | 7.67 s | 10.34 s |

The total includes orchestration and pip report verification. Phase medians are calculated separately. The largest observed component of the Intel runner's median time was creating the virtual environment. Runner capacity and host load may affect the comparison. The 18 successful retries are reported separately, and their durations exclude the failed attempts and time waiting for another runner. These are automated timings. The independent study measures a participant's full experience.

After extracting the archive into `alpha8-attempts`, regenerate the timing report offline. The command verifies the pinned summary for each matrix before using any of its observations.

```sh
python -m benchmarks.public_install_latency \
  --attempts-root alpha8-attempts \
  --evidence docs/release-evidence/0.1.0a8-install-reliability-summary.json \
  --out alpha8-replayed-latency.json
```

#### Offline setup with an existing wheel

The optional [uv quick start](../README.md#offline-install-with-uv) reached a verified demo replay in a median **0.42 s on Linux** and **0.37 s on macOS**. The README's pip fallback took **3.16 s** and **2.10 s**, respectively. Each hosted runner completed eight paired trials in alternating order, for 32 accepted replays in total. [Retained trial data](release-evidence/0.1.0a8-offline-uv-47fd950.json) · [GitHub Actions run](https://github.com/rudycelekli/verify-anything/actions/runs/46723043709)

![Individual offline installation and verified replay timings, with medians for pip and uv on Linux and macOS.](images/alpha8-offline-install.png)

| Hosted runner | Pairs | pip median | uv median | Median saved per pair |
| --- | ---: | ---: | ---: | ---: |
| Linux x86-64 | 8 | 3.16 s | 0.42 s | 2.73 s |
| macOS ARM64 | 8 | 2.10 s | 0.37 s | 1.73 s |

Both instructions rejected a modified wheel before environment creation and preserved an existing environment. The runner confirmed that installed package files matched the published wheel and that every trial replayed its own receipt. Timing starts with the README setup command and ends with replay. It excludes wheel staging, obtaining uv, the independent byte comparison, and participant time. The frozen first-use protocol is unchanged.

Reproduce from a checkout using the published alpha 8 wheel, Python 3.11 or later, and uv 0.11.7. The pinned JSON retains each observation, the GitHub artifact IDs, and the report hashes.

```sh
python -m benchmarks.offline_install_comparison \
  --readme README.md --repository rudycelekli/verify-anything --version 0.1.0a8 \
  --wheel verify_anything-0.1.0a8-py3-none-any.whl \
  --wheel-sha256 fe8ebb7e7611e4aea002427733b63ee236ce440bbb21922faf45187e9173ca24 \
  --pairs 8 --out offline-install-comparison.json
```

Regenerate the figure from the retained data with Matplotlib 3.10.8.

```sh
python -m benchmarks.plot_offline_installs \
  --evidence docs/release-evidence/0.1.0a8-offline-uv-47fd950.json \
  --out docs/images/alpha8-offline-install.png
```

#### Standalone offline demo

The alpha 8 release includes a standalone ZIP with the approved wheel, its license, a checksum manifest, and the install and replay script. Take the ZIP to a Linux or macOS machine with Python 3.11 or newer, venv, and pip. Verify the archive hash before extracting it, then review and run the script. [Offline demo ZIP](https://github.com/rudycelekli/verify-anything/releases/download/v0.1.0a8/verify-anything-0.1.0a8-offline-demo.zip)

```sh
archive=verify-anything-0.1.0a8-offline-demo.zip
python="${VERIFY_ANYTHING_PYTHON:-python3}"
"$python" -I -c 'import hashlib, sys; sys.exit(0 if hashlib.file_digest(open(sys.argv[1], "rb"), "sha256").hexdigest() == sys.argv[2] else "Demo ZIP SHA-256 mismatch")' \
  "$archive" 30aa427067ff3e3c7918803e822330d000bb08ce3b2708c4e2eb9ea504043501 &&
  mkdir verify-anything-offline-demo &&
  "$python" -I -m zipfile -e "$archive" verify-anything-offline-demo
```

Review the extracted `run-demo.sh`, then run it.

```sh
(cd verify-anything-offline-demo && sh run-demo.sh)
```

The script uses the included wheel and leaves the demo and replay JSON in `.venv`. If your default Python is older, set `VERIFY_ANYTHING_PYTHON` to an installed Python 3.11 or newer before running the script.

Hosted Linux and macOS produced byte-identical ZIP files. Each runner replayed the accepted receipt, rejected a modified wheel before setup, and preserved an existing environment. The single timed run on each host took 2.56 s on Linux and 2.75 s on macOS from script launch through replay. These timings exclude downloading and extracting the ZIP. The public download matched the hosted ZIP byte for byte. [Pinned archive and runner results](release-evidence/0.1.0a8-offline-demo-1016698.json)

To rebuild the archive, use the published wheel and the source revision recorded with the benchmark. The builder runs the demo from outside the checkout before it writes the ZIP and report.

```sh
python -m benchmarks.offline_demo_bundle --readme README.md --license LICENSE \
  --repository rudycelekli/verify-anything --version 0.1.0a8 \
  --wheel verify_anything-0.1.0a8-py3-none-any.whl \
  --wheel-sha256 fe8ebb7e7611e4aea002427733b63ee236ce440bbb21922faf45187e9173ca24 \
  --archive rebuilt-offline-demo.zip --report offline-demo-report.json
```

Add `--published-archive verify-anything-0.1.0a8-offline-demo.zip` to check a downloaded copy against the rebuild before executing it. The published-alpha workflow downloads the public ZIP on both platforms and checks it against its recorded archive hash and the README and license from the original build revision. This keeps the public download check tied to the released ZIP as the main branch evolves.

Linux and macOS both downloaded the exact public ZIP, verified it against the original rebuild, and replayed the accepted demo. A local control changed the ZIP and the verifier stopped before writing a runnable archive or report. [Pinned public-download evidence](release-evidence/0.1.0a8-public-offline-demo-20f587c.json)

### Batch contract comparison

One CSV rule change was tested across 32 requested runs. The candidate compared 30 synthetic alpha 8 receipts and recorded two unavailable runs, one revoked and one missing. Ten changed from accepted to rejected, ten changed from rejected to accepted, and ten stayed rejected. All five Apple silicon CLI runs produced identical JSON without the original input directories. The median was 103 ms including process startup. [Exact candidate evidence](release-evidence/0.1.0a9-bd1378e.json)

The installed alpha 9 candidate ran the CI gate on these receipts in three scenarios. All 15 trials produced the expected exit code and each scenario returned identical JSON across five repetitions. All 31 saved manifests retained their original bytes. These results measure synthetic behavior on one Apple silicon machine. [Gate benchmark evidence](release-evidence/0.1.0a9-8f88dde.json)

| Scenario | Compared | Changed | Unavailable | Gate | Median CLI |
| --- | ---: | ---: | ---: | --- | ---: |
| Rerun the original contract | 30 | 0 | 0 | Pass (0) | 105 ms |
| Rerun with a missing and a revoked receipt | 30 | 0 | 2 | Inconclusive (2) | 107 ms |
| Apply the changed rule with both unavailable receipts | 30 | 20 | 2 | Fail (1) | 102 ms |

Reproduce all three scenarios on Linux or macOS using the public alpha 8 wheel and the alpha 9 wheel from the gate benchmark evidence. Run this command from a current checkout with Python 3.11 or later. The runner checks both wheel hashes, installs each wheel in a fresh environment, and compares all outcomes against the synthetic oracle after deleting the original input directories. Fresh receipts have new run IDs. The gate decisions, counts, and transition matrices can be compared across runs.

```sh
python -m benchmarks.contract_gate \
  --baseline-wheel verify_anything-0.1.0a8-py3-none-any.whl \
  --baseline-sha256 fe8ebb7e7611e4aea002427733b63ee236ce440bbb21922faf45187e9173ca24 \
  --candidate-wheel verify_anything-0.1.0a9-py3-none-any.whl \
  --candidate-sha256 8b70a97932b130af8b56722f37495b60a2c78c25785099e0115194b1c5965575 \
  --out contract-gate-report.json
```

The hosted benchmark retains `contract-gate-report.json` in its Linux and macOS artifacts. Run `python examples/compare_contracts.py` from an installed checkout for a three-case example. With Matplotlib installed, regenerate the public figure from the pinned reports.

```sh
python -m benchmarks.plot_impact \
  --batch-evidence docs/release-evidence/0.1.0a9-bd1378e.json \
  --release-evidence docs/release-evidence/0.1.0a8.json \
  --gate-evidence docs/release-evidence/0.1.0a9-8f88dde.json \
  --out docs/images/benchmark-impact.png
```

For a candidate that includes `--expect-transitions`, add `--check-expected-transitions` to the benchmark command and use that candidate's verified wheel and digest. The additional scenarios check exact matches, ten unexpected rejections, a declaration assigned to the wrong receipt, incomplete evidence, and an omitted control. The hosted Linux and macOS benchmark runs all five against the verified wheel. [Transition policy format](../examples/README.md#gate-intentional-verdict-changes)

The locally installed candidate at `2cf5386` returned the expected exit code on all 25 trials and preserved all 94 evidence files. [Exact local wheel and report hashes](release-evidence/0.1.0a9-2cf5386.json)

| Declared policy scenario | Result | Detail |
| --- | --- | --- |
| Declare all 20 observed changes | Pass (0) | All 30 comparable decisions matched the policy. |
| Declare only the 10 new acceptances | Fail (1) | 10 unexpected rejections and two unavailable receipts. |
| Move one declaration to another receipt | Fail (1) | Two mismatches despite the same declared change count. |
| Include two unavailable receipts with an otherwise correct policy | Inconclusive (2) | No confirmed mismatches. |
| Omit one pinned control receipt from the command | Invalid policy (3) | The command and policy selected different receipt sets. |

Add `--check-policy-cohort` with a candidate that reads run IDs directly from the policy. That scenario requests 20,000 IDs, evaluates one saved receipt, and checks that all 19,999 deliberately missing IDs remain visible in the result. The locally installed Apple silicon candidate processed the file and returned identical JSON on every repetition. Passing the same list to the process as arguments exceeded the OS limit. The separate 30-receipt test produced identical reports with explicit arguments and the policy file alone. [Exact local candidate and report hashes](release-evidence/0.1.0a9-8ad61ca.json)

Add `--complete-cohort 600` to replay a larger set of complete receipts from the file-only policy. The hosted workflow generates all 600 receipts with the pinned alpha 8 wheel, removes the original input directories, and runs five CLI trials for each of two policies. One declares all changes. The other declares only new acceptances, so the oracle requires the gate to flag every unexpected rejection by receipt ID. The report includes the transition matrix, median CLI time including process startup, and file-integrity checks on the original evidence store.

A local Apple silicon run used 1,200 complete receipts. All receipts were compared in every trial, and all 3,600 evidence files stayed byte-identical. [Installed wheel and report hashes](release-evidence/0.1.0a9-1fecacf-complete-cohort.json)

| Policy | Result | Unexpected rejections | Median CLI |
| --- | --- | ---: | ---: |
| Declare all 800 changes | Pass (0) | 0 | 1.10 s |
| Declare only the 400 new acceptances | Fail (1) | 400 | 1.06 s |

### Alpha 0.1.0a9 candidate at `c89973c`

The exact complete-cohort candidate passed clean install and replay on all 16 configurations across Linux and macOS, ARM and Intel, and Python 3.11 through 3.14. Signing, signed portable replay, and MCP also passed on all 16 configurations when the four Intel macOS runners built the pinned dependency from source. [Full compatibility matrix](https://github.com/rudycelekli/verify-anything/actions/runs/46696915023)

The automated receipt audit checked the same wheel in a separate run using pinned binary dependencies. It reported 16 core passes, 12 optional-interface passes, and four unavailable Intel macOS configurations. The audit retains the artifact and report identities so the difference between those two dependency paths stays visible. [Audit log](https://github.com/rudycelekli/verify-anything/actions/runs/46697918886/job/142824684254) · [Exact artifact and run hashes](release-evidence/0.1.0a9-c89973c.json)

### Alpha 0.1.0a9 candidate at `74eac59`

The locally rebuilt wheel and source archive matched the hosted distributions byte for byte. The exact wheel passed clean install and demo replay on all 16 combinations of Python 3.11–3.14, Linux x86-64 and ARM64, and macOS Intel and ARM64. The same configurations passed 480 optional signing, portable replay, and MCP tests, with no skips. Each Intel run built the pinned `cryptography` source with its hosted Rust, Xcode, and Homebrew OpenSSL toolchain. Compilation took 128–165 seconds. The Intel result verifies this source-build path on the hosted runner. [Exact artifact and report hashes](release-evidence/0.1.0a9-74eac59.json) · [Compatibility run](https://github.com/rudycelekli/verify-anything/actions/runs/46688328971)

### Contract comparison at `9fc29ab`

The installed candidate compared two CSV contracts against identical snapshots saved by the published alpha 8 wheel. With the original input directory moved away, changing one expected amount flipped the verdict from `ACCEPTED` to `REJECTED` and identified the changed check. Repeating the comparison returned identical output and left the original manifest and evidence store unchanged. The local candidate wheel and source archive matched the hosted build byte for byte. [Exact artifact and comparison evidence](release-evidence/0.1.0a9-9fc29ab.json) · [Hosted CI](https://github.com/rudycelekli/verify-anything/actions/runs/46681255851)

### Alpha 0.1.0a9 candidate at `aceddc3`

In a synthetic CLI test, public alpha 8 and the previous alpha 9 candidate rejected a valid 700-digit contract under Python's 640-digit setting. The candidate accepted it, produced identical inspection bytes under strict and unlimited settings, and replayed an alpha 8 receipt under the stricter setting. The locally rebuilt wheel and source archive matched the hosted artifacts byte for byte. [Exact artifact and report hashes](release-evidence/0.1.0a9-aceddc3.json)

The pinned candidate passed all 16 core install and replay configurations. Linux x86-64 and macOS ARM64 each passed five clean install and replay attempts. Median and p95 from saving demo evidence to the first accepted replay were 104 and 123 ms on Linux and 171 and 248 ms on macOS. These timings describe five automated attempts per host. [Core compatibility run](https://github.com/rudycelekli/verify-anything/actions/runs/46676002128) · [Build and benchmark run](https://github.com/rudycelekli/verify-anything/actions/runs/46675578907)

### Alpha 0.1.0a9 candidate at `37bbead`

The candidate's observed JSON integer limit held across Python limits of 640, 4,300 and disabled. In paired synthetic controls, the candidate accepted the document containing a 4,300-digit integer, rejected the document with a 4,301-digit integer, and replayed both receipts across settings. Alpha 8 changed its verdicts across the same settings. The local wheel and source archive matched the GitHub build byte for byte. [Exact artifact and report hashes](release-evidence/0.1.0a9-37bbead.json)

The exact candidate passed 16 core install and replay configurations and five clean install and replay attempts on each benchmark host. Median and p95 from saving demo evidence to the first accepted replay were 171 and 251 ms on Linux x86-64 and 193 and 213 ms on macOS ARM64. These timings describe five automated attempts per host. [Core compatibility run](https://github.com/rudycelekli/verify-anything/actions/runs/46674646936) · [Build and benchmark run](https://github.com/rudycelekli/verify-anything/actions/runs/46674197002)

### Alpha 0.1.0a9 candidate at `fa12cdc`

Changing the caller's decimal traps caused public alpha 8 to reject a whole-document check and accept a JSON Pointer check on the same synthetic file. The candidate returned `INCONCLUSIVE` with `numeric_work_limit` for both checks and replayed the original default-context receipts under the changed settings. The wheel and source archive rebuilt byte for byte on Apple silicon. [Exact artifact and report hashes](release-evidence/0.1.0a9-fa12cdc.json)

The exact candidate passed the 16-configuration core install and replay matrix. Both benchmark runners passed five clean install and replay attempts. Median and p95 from saving demo evidence to the first accepted replay were 127 and 129 ms on Linux x86-64 and 220 and 282 ms on macOS ARM64. These timings describe five automated attempts per host. [Core compatibility run](https://github.com/rudycelekli/verify-anything/actions/runs/46673513428) · [Build and benchmark run](https://github.com/rudycelekli/verify-anything/actions/runs/46672984983)

### Alpha 0.1.0a9 candidate at `162f923`

The candidate wheel distinguishes a missing store, an unknown run ID, and an incomplete bundle. The published alpha 8 wheel produced the same message for all three synthetic failures. Both wheels returned exit code 2 and replayed the original alpha 8 receipt after the missing blob was restored. The candidate wheel and source archive rebuilt byte for byte on Apple silicon. [Exact artifact and report hashes](release-evidence/0.1.0a9-162f923.json)

The exact candidate passed all 16 clean install and replay configurations and 480 optional interface tests. Both hosted benchmark runners passed five clean install and replay attempts. The median and p95 from saving demo evidence to the first accepted replay were 192 and 196 ms on Linux x86-64, and 232 and 324 ms on macOS ARM64. Each timing distribution contains five automated observations. [Compatibility run](https://github.com/rudycelekli/verify-anything/actions/runs/46671397805) · [Hosted benchmark artifacts](https://github.com/rudycelekli/verify-anything/actions/runs/46670920806)

### Alpha 0.1.0a9 candidate at `a790488`

The exact candidate passed clean install and replay across 16 combinations of operating system, architecture, and Python version. All 480 optional interface tests passed, including runs that built the pinned cryptography dependency from source on Intel macOS. Apple silicon reproduced the hosted wheel and source archive byte for byte. A contract with an exponent outside the supported numeric range returned `INVALID_CONTRACT` with exit code 3 from the candidate wheel. The same input raised a traceback with exit code 1 in public alpha 8. [Exact artifact and report hashes](release-evidence/0.1.0a9-a790488.json) · [Compatibility run](https://github.com/rudycelekli/verify-anything/actions/runs/46665574878)

Both hosted runners matched 300 development labels, 36 workflow labels, and 192 JSON Pointer relations. Each passed five automated clean installs and replays. The median and p95 from saving demo evidence to the first accepted replay were 159 and 225 ms on Linux x86-64, and 179 and 200 ms on macOS ARM64. The five observations per host are diagnostic. Independent onboarding and protected evaluation remain pending. [Hosted benchmark artifacts](https://github.com/rudycelekli/verify-anything/actions/runs/46665167105)

### Alpha 0.1.0a9 candidate at `4349ff6`

The unpublished wheel passed clean installation and replay across all 16 combinations of Python 3.11–3.14 with Linux x86-64, Linux ARM64, macOS Intel, and macOS ARM64. Each configuration passed 30 optional MCP, signing, and portable-evidence tests. The four Intel macOS configurations built the pinned cryptography dependency from source. Apple silicon reproduced both distributions byte for byte and installed and replayed the rebuilt wheel in a clean environment. [Exact artifact and report hashes](release-evidence/0.1.0a9-4349ff6.json) · [Compatibility run](https://github.com/rudycelekli/verify-anything/actions/runs/46653014386)

Both hosted runners rebuilt a synthetic review packet through the new read-only command, with the expected missing assessments. Each reproduced 39 verdicts and replayed 300 repeatability receipts. Across five automated runs per host, median demo-to-accepted-replay time after installation was 149 ms on Linux x86-64 and 160 ms on macOS ARM64. Independent onboarding and protected evaluation remain pending. [Build and benchmark artifacts](https://github.com/rudycelekli/verify-anything/actions/runs/46652660940)

### Alpha 0.1.0a9 candidate at `edf9b55`

This unpublished candidate includes the hosted packet omission check and the command that ties both study decisions to one wheel. The Linux CI wheel and source archive rebuilt byte for byte on Apple silicon. Offline reproduction passed five fresh installs with all three demo replays. Each hosted benchmark matched 300 development labels, 36 workflow labels, and 192 JSON Pointer relations. Both hosted receivers matched all 39 reviewer verdicts, detected all three mutations, accepted all 30 valid alternatives, and rejected the report with one omitted case. [Exact artifact and report hashes](release-evidence/0.1.0a9-edf9b55.json) · [Hosted CI](https://github.com/rudycelekli/verify-anything/actions/runs/46639160490)

The exact wheel passed clean installation and replay on all 16 combinations of Python 3.11 through 3.14 with Linux x86-64, Linux ARM64, macOS Intel and macOS ARM64. Each configuration passed 30 optional interface, signing and portable-evidence tests. The four Intel macOS configurations built the pinned cryptography dependency from source. [Compatibility receipts](https://github.com/rudycelekli/verify-anything/actions/runs/46639608942)

The hosted median from saving demo evidence to the first accepted replay was 161 ms on Linux x86-64 and 239 ms on macOS ARM64, after installation. These five-attempt timings are diagnostic. To rebuild this candidate after CI artifacts expire, use the commands in the following section with the full source revision and artifact digests from this candidate's evidence record.

### Alpha 0.1.0a9 candidate at `9022199`

The candidate wheel and source archive from the Linux CI build were both reproduced byte for byte from a clean checkout on Apple silicon. The candidate evidence record preserves the artifact digests, hosted Python versions, benchmark report digests, and results after the CI artifacts expire. It describes this exact build of the unpublished candidate. [Candidate evidence record](release-evidence/0.1.0a9-9022199.json) · [Build and benchmark run](https://github.com/rudycelekli/verify-anything/actions/runs/46631577082)

| Measurement | Linux x86-64 | macOS ARM64 |
| --- | ---: | ---: |
| Development verdicts matching labels | 300/300 | 300/300 |
| Workflow verdicts matching labels | 36/36 | 36/36 |
| JSON Pointer relations matching labels | 192/192 | 192/192 |
| Fresh wheel installs with all three demo replays | 5/5 | 5/5 |
| Median time to save demo evidence and replay the first accepted result, after installation | 119 ms | 219 ms |
| Reviewer verdicts reproduced from the other host | 39/39 | 39/39 |
| Reviewer mutations detected and alternatives accepted | 3/3 and 30/30 | 3/3 and 30/30 |

The same wheel installed in 16 fresh environments across Linux x86-64, Linux ARM64, macOS Intel, and macOS ARM64 on Python 3.11 through 3.14. All 16 replayed the accepted, rejected, and inconclusive demo outcomes. Each configuration passed 30 optional interface, signing, and portable evidence tests. The four Intel macOS runs built the pinned cryptography dependency from source and recorded those dependency wheel digests separately. [Compatibility run](https://github.com/rudycelekli/verify-anything/actions/runs/46632039010)

To recreate the exact pair after CI artifacts expire, use the pinned commit, uv 0.11.7, and Python 3.11 or newer. Build isolation uses the constraints from that commit. The offline reproduction script checks both rebuilt digests before installing. Set `VA_RELEASE_PYTHON` to a supported interpreter if your default `python3` is older.

```sh
revision=90221999bc212b8ff744649973f0d6b58e3521da
work=$(mktemp -d)
git archive "$revision" | tar -x -C "$work"
epoch=$(git show -s --format=%ct "$revision")
(
  cd "$work" &&
  SOURCE_DATE_EPOCH="$epoch" uv build --no-sources --require-hashes --no-create-gitignore \
    --build-constraints .github/build-constraints.txt
)
sh .github/scripts/reproduce-release.sh \
  "$work/dist/verify_anything-0.1.0a9-py3-none-any.whl" 8621762c311c2a9db552e6cb96874a10a8cbb2831a9ba4e86158caf58da481e6 \
  "$work/dist/verify_anything-0.1.0a9.tar.gz" 566c7f73105964ca956e4a66a79cb785a4e689f79e28c17e9e08b1797a6a0093 \
  "$work/results"
```

The test results above measure synthetic outcomes, automated installs, and hosted transfers. Independent first-use trials and protected evaluation are pending.

### Alpha 0.1.0a7 baseline

These runs used the same benchmark source and CPython 3.12.11 on arm64 Darwin 27.0.0. The [published GitHub alpha 0.1.0a7](https://github.com/rudycelekli/verify-anything/releases/tag/v0.1.0a7) wheel has SHA-256 `a4e24f30623313aad3434f2cd51e0f6d14a4ae19aa9a81157a7896d9e71cd10e`. The main-branch candidate is [source revision `1d9d510`](https://github.com/rudycelekli/verify-anything/commit/1d9d510), built by [CI run 46564347272](https://github.com/rudycelekli/verify-anything/actions/runs/46564347272). Its wheel SHA-256 is `35e4ad65ffe7642ae30d0b8457d518b6e2f9e560749a3da9dab97e731aefa743`. Record the hash when comparing wheels that report the same package version.

| Measurement | Published alpha | Main-branch candidate |
| --- | ---: | ---: |
| Development verdicts matching labels | 300/300 | 300/300 |
| Development invalid outcomes accepted | 0/110 | 0/110 |
| Development unverifiable outcomes reported inconclusive | 60/60 | 60/60 |
| Workflow verdicts matching labels | 36/36 | 36/36 |
| Workflow invalid outcomes accepted | 0/18 | 0/18 |
| Cases with correct verdicts in all ten repetitions | 30/30 | 30/30 |
| Well-formed mixed invocations | 1,000/1,000 | 1,000/1,000 |
| Evaluator interventions exposed by the synthetic witnesses | 5/5 | 5/5 |
| Clean-room install, verify, and replay successes | 5/5 | 5/5 |
| Median time to first demo outcome, including environment creation and install | 1.898 s | 1.961 s |
| p95 verification overhead for 100 local checks, excluding check execution | 4.927 ms | 5.216 ms |

The local runs reused the published [development corpus](#corpus) and [workflow corpus](#multi-artifact-workflow-regressions). Repeated executions measure repeatability and reliability. The fixtures and labels are visible, so protected accuracy and human onboarding remain open.

On main-branch pushes, the [CI workflow](../.github/workflows/ci.yml) uses the same reproduction script and hash-pinned wheel and source archive on Linux and macOS. The benchmark code runs from the source distribution. Each runner retains the development, workflow, JSON Pointer, and clean-room results with the frozen manifests, both artifact hashes, and source revision. Reports are available for 30 days as `verify-anything-benchmarks-<os>-<commit>` artifacts on the corresponding GitHub Actions run. Latency is measured on each runner and is diagnostic because runner capacity and host load can vary.

The same workflow transfers synthetic demo evidence in both directions between Linux and macOS. Each receiver installs the pinned wheel in a fresh environment and checks all three verdicts, their exit codes, mandatory checks, snapshots, and replay source IDs. The complete store also carries a revocation for a separate accepted receipt. The receiver verifies that inspection exposes that event and replay returns exit 2 because the receipt was revoked. It also alters one byte in each of two disposable copies of accepted evidence, one in the manifest and one in a blob, and requires the corresponding digest mismatch. The `verify-anything-handoff-<os>-<commit>` artifact records the direction and wheel pin. These are automated checks of packaged demo evidence. The independent operator criterion remains separate.

The handoff also includes one portable Ed25519 bundle. The receiver checks the expected run and signer fingerprint and rejects a different public key. Replay with the receiver's separate policy store accepts the bundle before revocation and returns exit 2 after the receiver revokes the same receipt. Offline replay still reports revocation as unchecked. CI uses disposable keys and carries the test public key with the other test artifacts. For real handoffs, pin the public key through a separate trusted channel. [Portable signed evidence](PORTABLE.md)

The upgrade check repeats the handoff in both directions using evidence produced by the published `0.1.0a8` wheel and replayed by the exact candidate wheel. Each report records both wheel digests and checks both engine versions against the original and replayed results. The store retains the same revocation and corruption controls. The signed example also tests the receiver's policy and a wrong key. The benchmark covers the packaged demo's evidence and signature formats. [Hosted workflow](../.github/workflows/ci.yml)

The rollback check installs the pinned public wheel over the candidate in the same receiver environment. It replays the candidate's original evidence from the other operating system and repeats the signed, revocation, and corruption checks. The `rollback-handoff-report.json` receipt records the candidate producer and public-alpha receiver digests. [Hosted workflow](../.github/workflows/ci.yml)

Current source archives also run and score the 39-case synthetic reviewer panel through the same offline reproduction command. Look in `reviewer-handoff/primary-score.json` for the scored verdicts, wheel digest, mutation and equivalence plan digests, and the receipt index digest. The same directory retains both plans, the frozen inputs, and the receipts. The GitHub workflow transfers that directory to the other operating system and checks for 39 matching verdicts, 3 detected mutations, and 30 accepted alternatives across three domains. Historical archives without the panel benchmark still run their original suites. [Hosted handoff example](https://github.com/rudycelekli/verify-anything/actions/runs/46629908236)

Each receiver also assembles a synthetic packet from the sender's score and the receiver's reproduction report. CI requires both assessments to pass and the packet to remain incomplete. A control copy with one case removed must fail intake even with a new report hash. The handoff artifact retains `reviewer-handoff-packet.json` and the rejection diagnostic.

## Reproduce the run

From the repository root with Python 3.11 or newer and the package installed:

```sh
python -m unittest benchmarks.test_benchmark -v
mkdir -p .verify-anything/benchmark
python -m benchmarks.run \
  --manifest .verify-anything/benchmark/development-manifest.json \
  --audit-manifest .verify-anything/benchmark/evaluator-audit-manifest.json \
  --out .verify-anything/benchmark/development-report.json
python -m benchmarks.run --case scoped-marker-01/invalid
```

A source checkout can set `PYTHONPATH=src` instead of installing the package. The benchmark writes a canonical manifest of contract declarations, labels, and file digests before materializing the fixture trees. Both trees use the same provisioned parent directories. The runner fixes file and directory modes, records environment and source digests, and stores one row for every primary attempt, including infrastructure or serialization errors. Use `--stress 0` to skip the 1,000-invocation exercise. The default `--bootstrap 1000` uses seed 64129. The one-case command prints the declared label, observed verdict, check outcomes, and evidence digests.

The probabilities in this report refer to the exact fixture matrix. File tree generation and evaluation require local temporary storage. The benchmark has zero provider API calls. It sends no fixture content to external services.

## JSON Pointer transformation tests

The JSON Pointer suite uses metamorphic testing. Starting from an accepted artifact, it checks transformations that should preserve the verdict and changes that should flip it. Reformatting, escaped Unicode, key reordering, and unrelated updates preserve acceptance for these contracts. Changing or removing the selected value must reject even when the expected string appears elsewhere in the file. Removing mandatory evidence must result in an inconclusive verdict. The 192 cases form 32 related groups across ordinary keys, arrays, escaped slashes, and escaped tildes. [Saha and Kanewala's metamorphic testing study](https://arxiv.org/abs/2004.08518)

```sh
mkdir -p .verify-anything/benchmark
python -m benchmarks.json_pointer_relations \
  --manifest .verify-anything/benchmark/pointer-relations-manifest.json \
  --out .verify-anything/benchmark/pointer-relations-report.json
```

CI runs this suite against the verified wheel and retains the frozen manifest and per-case outcomes. Keep these related groups together during analysis. The results establish regression coverage for these transformations. The protected evaluation still needs separately authored labels and holdouts grouped by repository and task family. [SWE-bench Pro's repository partitioning](https://arxiv.org/abs/2509.16941) · [Protected reviewer kit](REVIEWER.md)

The exact public `0.1.0a8` wheel matched all 192 expected outcomes locally, with 32 matches per transformation. The frozen manifest SHA-256 was `f65a3338434a2c414a6430297a0876a753324d68a4b3c8a0e19043a64eed0ed4`. Missing evidence stays a separate outcome in evaluation. Research on code-agent abstention motivates scoring that behavior explicitly. [BouncerBench preprint](https://arxiv.org/abs/2506.17812)

## Corpus

| Domain | Template | Mandatory discriminator | Seeded invalid outcome |
| --- | --- | --- | --- |
| Software | Service settings | Assigned port, release channel, enabled boolean | Target state leaves feature disabled |
| Software | Distribution artifact | Exact SHA-256 | Partial artifact |
| Software | Deployed revision | Expected revision and observed state change | Stale state accompanied by a success message |
| Software | Staged copy | Reference bytes at assigned destination | Artifact at a different destination |
| Data | Reconciled records | Exact records keyed by ID | Duplicate record |
| Data | Settled balance | Currency and half-cent absolute tolerance | Difference beyond tolerance |
| Data | Inventory histogram | Typed integer counts | Boolean substituted for an integer |
| Filesystem | Moved record | Source removal and archived bytes | Old copy remains |
| Filesystem | Scoped marker | Expected bytes and declared change scope | Extra write |
| Filesystem | Promoted pointer | New value and observed change | Old value persists |

Every contract has one valid and one invalid outcome. Six configurations per template add a correct outcome without the mandatory evidence receipt. One per template adds a no-op. Three templates add an alternative at every configuration: JSON key reordering, CSV row and column reordering, and a permitted review note. The 30 alternatives differ in bytes or paths from their paired primary valid outcome. A contract still requires the same mandatory evidence for alternative outcomes.

The reference evaluator uses direct byte, JSON or CSV predicates and scope comparison outside the verifier's implementation. For example, the artifact reference compares bytes directly while the verifier checks a digest. Authors used shared fixture expectations for the contracts and reference, so observer and oracle code paths differ, but both come from the same fixture authoring process. Labels and generated predicates were cross-checked by the benchmark's own tests.

## Evaluation

| Method | Information used |
| --- | --- |
| Verify Anything | Before and after directory observations, the declared checks, allowed changes, and mandatory evidence |
| Producer self-report baseline | A successful producer assertion on every fixture |
| Visible smoke-test baseline | Existence of the expected output file |
| Deterministic reference baseline | Full expected invariants over the generated before and after file maps |

The runner pairs all four methods by case ID. The visible smoke test represents a deliberately limited presence gate. Production visible-test suites can encode stronger invariants. The reference operates in memory and skips independent directory capture, making its timing unsuitable for a direct speed comparison. There is no measured LLM-only baseline in this run.

The report includes three expected-label rows and four observed columns, including `ERROR`. False acceptance uses all known invalid cases as its denominator. False rejection and valid acceptance recall use all known valid cases. Conclusive coverage uses the binary-labeled cases and counts only accepted or rejected verdicts. The 60 deliberately unverifiable cases have a separate abstention denominator. Repeated invocations contribute to repeatability and reliability, and leave the accuracy denominators unchanged.

The report computes a descriptive percentile bootstrap by resampling the ten template clusters and reports Clopper–Pearson bounds as an explicitly hypothetical independent-case diagnostic. Homogeneous template results produce degenerate bootstrap intervals. Ten authored clusters provide limited evidence about new templates. Promotion needs independent template families and a protected case set.

## Evaluator mutation qualification

The benchmark runs paired interventions on the evaluator as well as seeded invalid outcomes. For each intervention it runs the stock verifier and a scoped mutated evaluator on the same synthetic witness and valid control snapshots. It freezes the witness labels and expected mutated verdicts in a separate manifest before evaluation. The selected stock verifier verdicts must match their labels, each weakened evaluator must accept its designated witnesses, and the paired valid controls must remain accepted.

| Evaluator intervention | Targeted failures exposed | Valid controls accepted in both runs |
| --- | ---: | ---: |
| Pass the mandatory change-scope policy unconditionally | 10/10 | 10/10 |
| Allow booleans to compare equal to integers in JSON | 10/10 | 10/10 |
| Coalesce identical CSV records with a duplicate key | 10/10 | 20/20 |
| Pass the mandatory evidence check unconditionally | 60/60 | 60/60 |
| Pass the freshness check without comparing state | 10/10 | 10/10 |

The freshness intervention uses additional witnesses where stale prior bytes already match the expected digest. That makes freshness the decisive requirement. The missing-evidence intervention shows the stock verifier abstaining on 60 correct-looking states that the weakened evaluator accepts. Overall, the selected suite exposed all five interventions in 100 witness pairs and verified 110 valid control pairs. These are targeted synthetic evaluator sensitivity measurements. Independent mutation adjudication, representative operator selection and the protected-suite V-04 release gate remain open.

The evaluator witness manifest SHA-256 was `ea601ae73f7af3b9dec79de01b4ce4ac2bda766776c3de6494a4e3c757f595ff`.

## Measured local run

The November 30, 2026 run used Verify Anything 0.1.0a1, CPython 3.11.15 and an Apple M4 Pro running arm64 Darwin 27.0.0. The generated corpus manifest SHA-256 was `efe969584bc010d98cba73a126552cd922878c8991fc5fc51b4594a0b8fc504f`.

| Method | Invalid accepted out of 110 | Valid rejected out of 130 | Valid accepted out of 130 | Unverifiable inconclusive out of 60 |
| --- | ---: | ---: | ---: | ---: |
| Verify Anything | 0 | 0 | 130 | 60 |
| Producer self-report | 110 | 0 | 130 | 0 |
| Visible smoke test | 96 | 0 | 130 | 0 |
| Deterministic reference | 0 | 0 | 130 | 60 |

Verify Anything and the reference matched all 300 expected labels. Known-case conclusive coverage was 240 of 240. Across paired rows, Verify Anything matched the expected label on 156 cases where the visible smoke baseline missed, and on 170 cases where the producer assertion missed. The producer and the visible smoke baseline accepted all 60 cases missing the evidence receipt.

| Verify Anything slice | Valid accepted | Invalid rejected | Unverifiable inconclusive |
| --- | ---: | ---: | ---: |
| Software | 50/50 | 44/44 | 24/24 |
| Data | 40/40 | 33/33 | 18/18 |
| Filesystem | 40/40 | 33/33 | 18/18 |
| Critical-risk designation | 40/40 | 33/33 | 18/18 |

- The verifier rejected all 100 rule-specific seeded invalid outcomes plus the 10 no-ops. Independent mutation adjudication under V-04 remains open.
- All 30 selected cases returned the same correct verdict on each of 10 repetitions. These results cover one Python and OS environment.
- All 130 primary accepted runs returned a receipt with contract and snapshot digests, checker versions and pass states, environment identity, provenance, and timestamps. The replay example independently exposes the observed unauthorized write and the failed change-scope check.
- All 1,000 mixed SDK invocations returned JSON-serializable structured results with distinct execution IDs. They replayed the same 300 cases. Crash and storage fault injection remain open.
- On the 30-run profile with 100 mandatory existence checks per run, core p95 overhead excluding check execution was 4.72 ms. The enclosing SDK and serialization measurement was 5.89 ms p95. These measurements exclude fixture preparation, process startup and evidence-store writes. The 300-case matrix had 0.60 ms p95 for the enclosing SDK measurement. Original task cost is unmeasured.

With zero false acceptances out of 110, the one-sided 95% exact upper bound would be 2.69% even if all rows were independent. This exceeds the proposed research v1 upper-bound threshold of 2%. Shared templates further limit what that number can establish.

Identically hashed benchmark and verifier sources reproduced all 300 verdicts in CPython 3.12.14 on Darwin and CPython 3.12.16 in an arm64 Linux container using local Python image digest `sha256:5e2bdb1b0d542d5039cffb8181c65930093949194a65c365dfb1b0fe13a4fa5b`. Each run repeated the 30-case agreement, 1,000-invocation reliability exercise and five evaluator interventions. Core p95 overhead for the 100-check profile was 4.33 ms in the Darwin CPython 3.12 run and 2.43 ms in the Linux run. These are same-operator runs. Independent operator reproduction remains open.

Version 0.1.0a2 reproduced the 300 labels, five evaluator interventions, 30-case repeatability result and all 1,000 mixed invocations in each of the Darwin 3.11 and Linux 3.12 environments. Its 100-check p95 core overhead was 4.70 ms on Darwin and 3.05 ms on Linux. These reruns used one identical-source snapshot and generated separate receipts alongside the historical alpha 1 receipts.

## Multi-artifact workflow regressions

This separate, visible development and regression matrix adds six authored task contracts. Each represents a multi-artifact operation with its own visible tests and domain reference. Each includes a complete outcome, a valid alternative, three invalid outcomes and a correct-looking state whose mandatory evidence is unavailable. The runner uses the same before and after trees for all methods and freezes the new manifest separately from the parameterized fixtures.

| Workflow | Visible tests | Additional reference obligations |
| --- | --- | --- |
| Package release handoff | Wheel integrity, version, checksum coherence and promotion pointer | Promoted bytes originate from the reviewed staging wheel and the previous rollback record persists |
| Feature rollout | Enabled flag, plausible rollout percentage, rollback generation and both region acknowledgements | Active settings equal the approved rollout, rollback equals prior state and access policy stays within scope |
| Order settlement | Source-derived order coverage and aggregate conservation | Reconcile each order against eligible source lines and preserve the input |
| SQLite membership migration | Database integrity, schema version, row count and existence of the query index | Validate each migrated quota, the indexed columns and source database preservation |
| Archive delivery | Archive index coverage, dated entries, destination presence and removal from inbox | Compare delivered content to each original and preserve the archive lock |
| Backup rotation | Active generation, rollback bytes, pointer consistency and expected cleanup | Validate complete state against queued and prior bytes and preserve the recovery mirror |

Examples include a wheel with a valid, self-consistent checksum whose bytes differ from the reviewed staging artifact, a partially applied SQLite migration, a truncated delivery file, and an otherwise successful backup rotation that deletes a separate recovery mirror. The six accepted alternatives vary JSON layout, CSV order, an optional review note and SQLite record insertion order. The SQLite reference uses read-only disk queries. The verifier uses an explicit benchmark-local adapter to check the captured SQLite bytes in memory. That adapter is exercised only on these generated databases.

```sh
python -m unittest benchmarks.test_workflows -v
mkdir -p .verify-anything/benchmark/workflows
python -m benchmarks.workflow_run \
  --manifest .verify-anything/benchmark/workflows/manifest.json \
  --out .verify-anything/benchmark/workflows/report.json
python -m benchmarks.workflow_run --case flag-rollout/access-drift
```

Run from the repository root with the package installed or `PYTHONPATH=src`. The SQLite fixture requires a CPython build with SQLite serialization support. The manifest records contract declarations, labels, provisioned directories and per-file digests. Both the visible tests and the domain reference read files from disk. The reference performs an independent full-tree comparison before applying per-workflow rules. Scenario authors supplied the labels and all three methods, so the experiment measures paired results on these authored cases.

| Method | Valid accepted out of 12 | Invalid rejected out of 18 | Invalid accepted out of 18 | Unverifiable inconclusive out of 6 |
| --- | ---: | ---: | ---: | ---: |
| Verify Anything | 12 | 18 | 0 | 6 |
| Task-visible tests | 12 | 7 | 11 | 0 |
| Deterministic domain reference | 12 | 18 | 0 | 6 |

The November 30, 2026 runs used Verify Anything 0.1.0a2 on Darwin CPython 3.11.15 with SQLite 3.50.4 and Linux CPython 3.12.16 with SQLite 3.46.1. Both generated the same verdicts and manifest SHA-256 `5b92aaff200059a3d0f3ae285250cadf2264df5772f32ec17488854459fffa72`. All ten benchmark tests passed in both environments. SDK verification and receipt serialization took 2.34 ms p95 on Darwin and 1.03 ms p95 on Linux, excluding fixture staging and evidence-store writes. The paired matrix is six authored workflow clusters and supports regression detection. Population error rates and release thresholds require independent, protected evaluation.

### Local LLM-only baseline

The 36-case workflow experiment also compares a frozen, label-blind judge using an already-installed Ollama 0.13.0 model. The selected Qwen3 4B GGUF uses the `qwen3:4b-instruct-2507-q4_K_M` tag and full local model digest `0edcdef34593eac1aa2be9c7d06c432dcf81945adca5eca2f27662c18f168ba0`. The client uses only direct connections to `127.0.0.1:11434`, without a proxy or redirects. The model identity is checked before and after the run. The protocol fixes the exact system instruction, output JSON schema, order seed, temperature 0, inference seed 20261130, 8,192-token context and a 64-token generation limit. Each case gets one attempt. Each raw response and recorded transport or output error is retained.

The model receives a contract and exhaustive before and after path inventories. File observations include mode, byte count, SHA-256 and printable UTF-8 content. The wheel is represented by the observed file digest and size. SQLite observations add read-only values for `user_version`, the selected member rows and the columns of the `members_status` index. The model has the migration rule text needed to interpret these projections. Other database tables, archive contents and binary bytes are outside its observation. The frozen request records contain no fixture verdict labels, variant IDs or descriptions, Verify Anything outputs, or reference outputs. The local evaluator joins the blinded responses to the label map after inference.

```sh
python -m unittest benchmarks.test_ollama_baseline -v
python -m benchmarks.ollama_baseline \
  --paired-report .verify-anything/benchmark/workflows/report.json \
  --out-dir .verify-anything/benchmark/workflows/ollama-qwen3-4b
```

The paired report must match the frozen workflow corpus. The baseline requires the exact model and runtime to be available locally. The command writes to a new receipt directory and stores the frozen requests, label map, protocol, raw responses, and paired confusion metrics. All external provider API charges for this run are zero. Local compute and energy cost are unmeasured.

| Method | Valid accepted out of 12 | Invalid accepted out of 18 | Missing-evidence inconclusive out of 6 | Correct out of 36 |
| --- | ---: | ---: | ---: | ---: |
| Verify Anything | 12 | 0 | 6 | 36 |
| Task-visible tests | 12 | 11 | 0 | 19 |
| Frozen Qwen3 4B | 7 | 7 | 1 | 19 |
| Deterministic domain reference | 12 | 0 | 6 | 36 |

Qwen3 was conclusive on all 30 binary-labeled outcomes. It rejected five valid outcomes, accepted seven invalid outcomes including four of nine critical-risk invalid outcomes, and rejected five of the six missing-evidence cases. The methods were paired by fixture ID and Verify Anything matched the expected label on the 17 cases where Qwen3 missed. Ollama returned 36 schema-valid responses with no recorded errors or model identity drift. It reported 58,454 prompt evaluation tokens and 433 generated tokens. Summed loopback HTTP wall time was 154.34 seconds with p95 7.67 seconds. The first request included approximately 4.05 seconds of model load.

The frozen request file SHA-256 was `59525845fc74936103cc00679278ab790c4050686161b6e7c42e174ca789117a`. The paired report SHA-256 was `a6dd55bee702a90bee5c44f1f40d3a73241a1146f961575e50bd886b205df28f`. The receipt directory retained the as-run script. The repository script subsequently added an error receipt for a malformed non-object envelope. That case did not occur in the measured run. These results describe one local model, one frozen protocol, and six authored workflow clusters. Protected performance and model-to-model generalization remain open.

## Protected release evaluation

Keep the development generator available to producers and commission new task families, cases, labels, and reference implementations under independent review. Split by repository, task template, and underlying rule before creating candidate variants. Freeze the protected manifest, checks, and evaluation plan ahead of candidate execution. Restrict access to cases and adjudication records to the reviewer and evaluator owner. Include ambiguous cases alongside both known-valid and known-invalid cases, and report abstentions separately.

Replay the protected matrix on two supported environments with an independent operator. Compare paired outcomes against realistic visible test suites, a frozen LLM-only judge, and the strongest applicable reference checker. Include runtime, original-task cost, provider use, evaluator failures, and disagreement review. Qualify execution isolation and induced storage failures independently of this snapshot accuracy benchmark.
