# Verify Anything

Verify Anything evaluates an independently owned contract against observed local state. It returns **ACCEPTED**, **REJECTED**, or **INCONCLUSIVE**, with a reason for each check and an optional evidence bundle that another operator can replay.

Verify Anything is an Apache-2.0 engineering alpha. It covers local software configuration and output, JSON and CSV transformations, and filesystem changes. It works offline with Python 3.11+ on macOS and Linux. The core CLI and SDK have no runtime dependencies. Reviewers can register trusted Python checkers, use an explicit local Docker runner, and exchange signed evidence with another operator.

**Help test the alpha.** First-time Linux and macOS users can volunteer for an observed install and replay. Sign up before running the quick start if you want your first attempt to count. Independent reviewers can help evaluate protected outcomes. [Volunteer for independent testing](https://github.com/rudycelekli/verify-anything/issues/new?template=study_volunteer.yml) · [What happens after sign-up](docs/ONBOARDING.md#enroll-volunteers)

![Benchmark snapshot showing 20 of 30 synthetic verdicts changed, two receipts unavailable, three CI gate decisions, and 16 of 16 public install configurations passing after retry](docs/images/benchmark-impact.png)

See the [batch comparison results](docs/BENCHMARK.md#batch-contract-comparison) and [public install reliability across runs](docs/BENCHMARK.md#public-download-reliability-across-runs), or use the quick start below.

## Try alpha 9

Run this in a fresh directory on Linux or macOS with Python 3.11 or newer. It installs the SHA-256-pinned alpha 9 wheel from GitHub, then saves and replays all three demo outcomes. Set `VERIFY_ANYTHING_PYTHON` to the path or command for a supported interpreter if your default `python3` is older.

```sh
verify_anything_python="${VERIFY_ANYTHING_PYTHON:-python3}"
"$verify_anything_python" -I -c 'import sys; sys.exit(0 if sys.version_info >= (3, 11) else "Set VERIFY_ANYTHING_PYTHON to an installed Python 3.11 or newer.")' &&
mkdir .verify-anything-demo &&
"$verify_anything_python" -I -m venv .verify-anything-demo &&
PIP_CONFIG_FILE=/dev/null .verify-anything-demo/bin/python -I -m pip --isolated --disable-pip-version-check --retries 0 --timeout 10 install --no-index --no-deps --no-cache-dir \
  'https://github.com/rudycelekli/verify-anything/releases/download/v0.1.0a9/verify_anything-0.1.0a9-py3-none-any.whl#sha256=dc1d0907f1d67ac78358ac676737e16568448ac7e266d14defb1b13cd397d961' &&
.verify-anything-demo/bin/python -I -m verify_anything demo --evidence-dir .verify-anything-demo/evidence --replay
```

The demo exits successfully when the `ACCEPTED`, `REJECTED`, and `INCONCLUSIVE` results all match their expected verdicts and replay from the saved evidence. If the direct download fails or you need to work offline, download the wheel and use the offline guide. [GitHub alpha 9 release](https://github.com/rudycelekli/verify-anything/releases/tag/v0.1.0a9) · [Alpha 9 offline setup](docs/ALPHA9_OFFLINE.md) · [Release status](docs/PUBLIC_RELEASE.md)

## Quick start

The following instructions use the alpha 8 wheel frozen for the existing first-use study.

Run this in a fresh working directory on Linux or macOS with Python 3.11 or newer. If `python3 --version` reports an older version, run `export VERIFY_ANYTHING_PYTHON=python3.12` or use the path to another installed Python 3.11 or newer. The install URL pins the exact `0.1.0a8` wheel's SHA-256. [GitHub alpha release](https://github.com/rudycelekli/verify-anything/releases/tag/v0.1.0a8)

For a machine without internet access, transfer the standalone demo ZIP. It includes the wheel and saves the demo results and a replay receipt in one run. [Standalone offline demo](docs/BENCHMARK.md#standalone-offline-demo)

```sh
verify_anything_python="${VERIFY_ANYTHING_PYTHON:-python3}"
verify_anything_env="${VERIFY_ANYTHING_DEMO_ENV:-.venv}"
verify_anything_url='https://github.com/rudycelekli/verify-anything/releases/download/v0.1.0a8/verify_anything-0.1.0a8-py3-none-any.whl#sha256=fe8ebb7e7611e4aea002427733b63ee236ce440bbb21922faf45187e9173ca24'
verify_anything_asset='https://api.github.com/repos/rudycelekli/verify-anything/releases/assets/815683608'
verify_anything_install() {
  PIP_CONFIG_FILE=/dev/null "$verify_anything_env/bin/python" -I -m pip \
    --isolated --disable-pip-version-check --retries 0 --timeout 10 \
    install --no-index --no-deps --no-cache-dir "$@"
}
verify_anything_recover() {
  printf '%s\n' 'The wheel install failed. Retrying once through the GitHub asset API with the same SHA-256 pin.' >&2
  verify_anything_download=$(mktemp -d "$verify_anything_env/download.XXXXXX") &&
  verify_anything_wheel="${verify_anything_download}/verify_anything-0.1.0a8-py3-none-any.whl" &&
  if curl -q --fail --silent --show-error --location --max-time 30 --max-filesize 1048576 \
    --proto '=https' --proto-redir '=https' -H 'Accept: application/octet-stream' \
    -H 'X-GitHub-Api-Version: 2022-11-28' --output "$verify_anything_wheel" "$verify_anything_asset" &&
    verify_anything_file=$("$verify_anything_env/bin/python" -I -c 'import hashlib, sys; from pathlib import Path; p = Path(sys.argv[1]).resolve(); sys.exit("Asset response did not match the wheel SHA-256.") if hashlib.file_digest(p.open("rb"), "sha256").hexdigest() != sys.argv[2] else print(p.as_uri())' "$verify_anything_wheel" "${verify_anything_url##*sha256=}") &&
    verify_anything_install --force-reinstall "$verify_anything_file#${verify_anything_url#*#}"; then
    return 0
  else
    printf '%s\n' 'The asset API route failed. Retrying the original pinned URL once.' >&2
    verify_anything_install --force-reinstall "$verify_anything_url"
  fi
}
"$verify_anything_python" -I -c 'import sys; sys.exit(0 if sys.version_info >= (3, 11) else f"Python {sys.version.split()[0]} is too old. Select Python 3.11 or newer with VERIFY_ANYTHING_PYTHON.")' &&
  mkdir -- "$verify_anything_env" &&
  "$verify_anything_python" -I -m venv "$verify_anything_env" &&
  (verify_anything_install "$verify_anything_url" || verify_anything_recover || {
    printf '%s\n' 'Could not install the pinned wheel. Use the Offline fallback below with a fresh environment name.' >&2
    exit 1
  }) &&
  "$verify_anything_env/bin/python" -I -m verify_anything demo --evidence-dir "$verify_anything_env/demo-evidence" > "$verify_anything_env/demo.json" &&
  cat "$verify_anything_env/demo.json"
```

Replay the `ACCEPTED` case. This reads its run ID from the saved demo output.

```sh
verify_anything_env="${VERIFY_ANYTHING_DEMO_ENV:-.venv}"
verify_anything_run_id=$("$verify_anything_env/bin/python" -I -c 'import json, sys; [run_id] = [case["run_id"] for case in json.load(open(sys.argv[1]))["cases"] if case["verdict"] == "ACCEPTED"]; print(run_id)' "$verify_anything_env/demo.json") &&
  "$verify_anything_env/bin/python" -I -m verify_anything replay "$verify_anything_run_id" --evidence-dir "$verify_anything_env/demo-evidence"
```

If the direct download fails, the quick start uses `curl` to fetch the same release asset through GitHub's API. It checks the response hash before handing the wheel to pip. If the API route fails or returns different bytes, the quick start tries the original URL once more. The quick start handles connection retries, and each pip call uses a 10-second socket timeout. Every install uses the original wheel hash. If `.venv` already exists or the retries fail, run `export VERIFY_ANYTHING_DEMO_ENV=.venv-retry` and rerun both blocks, or use the offline fallback below. Choose an environment name that does not already exist. Each environment holds its own demo JSON and replay evidence.

The install ignores pip configuration and installs only the pinned wheel into the fresh environment. The demo and replay commands use Python's isolated mode so they load the verifier from the fresh environment even when `PYTHONPATH` points to another checkout. Tell us what happened on your first run, including successful replays and steps where you got stuck. [First-use feedback](https://github.com/rudycelekli/verify-anything/issues/new?template=first_use.yml)

### Offline fallback

Download the alpha 8 wheel on a connected machine and copy it into your working directory. The following block checks the wheel's SHA-256 before creating the virtual environment, then installs it without a package index or dependencies. Use a new environment name if your first attempt already created `.venv`. [Release downloads](https://github.com/rudycelekli/verify-anything/releases/tag/v0.1.0a8)

```sh
verify_anything_python="${VERIFY_ANYTHING_PYTHON:-python3}"
verify_anything_env="${VERIFY_ANYTHING_DEMO_ENV:-.venv}"
verify_anything_wheel=./verify_anything-0.1.0a8-py3-none-any.whl
verify_anything_sha=fe8ebb7e7611e4aea002427733b63ee236ce440bbb21922faf45187e9173ca24
"$verify_anything_python" -I -c 'import sys; sys.exit(0 if sys.version_info >= (3, 11) else f"Python {sys.version.split()[0]} is too old. Select Python 3.11 or newer with VERIFY_ANYTHING_PYTHON.")' &&
  ([ -f "$verify_anything_wheel" ] || { printf '%s\n' "Wheel not found at $verify_anything_wheel. Copy the alpha 8 wheel into this directory." >&2; exit 1; }) &&
  "$verify_anything_python" -I -c 'import hashlib, sys; sys.exit(0 if hashlib.file_digest(open(sys.argv[1], "rb"), "sha256").hexdigest() == sys.argv[2] else "Wheel SHA-256 mismatch. Download the alpha 8 wheel again.")' "$verify_anything_wheel" "$verify_anything_sha" &&
  mkdir -- "$verify_anything_env" &&
  "$verify_anything_python" -I -m venv "$verify_anything_env" &&
  (printf '%s --hash=sha256:%s\n' "$verify_anything_wheel" "$verify_anything_sha" |
    PIP_CONFIG_FILE=/dev/null "$verify_anything_env/bin/python" -I -m pip --isolated --disable-pip-version-check install --no-index --no-deps --require-hashes -r /dev/stdin) &&
  "$verify_anything_env/bin/python" -I -m verify_anything demo --evidence-dir "$verify_anything_env/demo-evidence" > "$verify_anything_env/demo.json" &&
  cat "$verify_anything_env/demo.json"
```

Run the same replay block above to verify the saved receipt offline.

### Offline install with uv

If you already have [uv](https://docs.astral.sh/uv/) and the alpha 8 wheel, use this offline setup. It checks the same wheel hash and uses the installed Python you select. Run the same replay block afterward. The observed first-use study follows its frozen participant instructions.

```sh
verify_anything_python="${VERIFY_ANYTHING_PYTHON:-python3}"
verify_anything_env="${VERIFY_ANYTHING_DEMO_ENV:-.venv}"
verify_anything_wheel=./verify_anything-0.1.0a8-py3-none-any.whl
verify_anything_sha=fe8ebb7e7611e4aea002427733b63ee236ce440bbb21922faf45187e9173ca24
"$verify_anything_python" -I -c 'import sys; sys.exit(0 if sys.version_info >= (3, 11) else "Select Python 3.11 or newer with VERIFY_ANYTHING_PYTHON.")' &&
  verify_anything_file=$("$verify_anything_python" -I -c 'import hashlib, sys; from pathlib import Path; p = Path(sys.argv[1]).resolve(); sys.exit("Wheel SHA-256 mismatch") if hashlib.file_digest(p.open("rb"), "sha256").hexdigest() != sys.argv[2] else print(p.as_uri())' "$verify_anything_wheel" "$verify_anything_sha") &&
  mkdir -- "$verify_anything_env" &&
  uv --no-config --offline --no-cache --no-python-downloads venv --no-project --python "$verify_anything_python" "$verify_anything_env" &&
  (printf 'verify-anything @ %s --hash=sha256:%s\n' "$verify_anything_file" "$verify_anything_sha" |
    uv --no-config --offline --no-cache --no-python-downloads pip install --python "$verify_anything_env/bin/python" --no-index --no-deps --require-hashes -r /dev/stdin) &&
  "$verify_anything_env/bin/python" -I -m verify_anything demo --evidence-dir "$verify_anything_env/demo-evidence" > "$verify_anything_env/demo.json" &&
  cat "$verify_anything_env/demo.json"
```

### From a checkout

Install into a virtual environment and run the included fixtures.

```sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install .
verify-anything demo --evidence-dir demo-evidence --replay
sh examples/replay.sh
```

A development wheel with `demo --replay` saves all three demo receipts and replays them after the original demo directories are removed. Each case reports its replay verdict and whether the original run ID and mandatory checks matched. The demo uses exit code 0 when all expected outcomes and replays match.

A verified main-branch [CI run](https://github.com/rudycelekli/verify-anything/actions) also retains its exact wheel, source archive, and SHA-256 checksums. Install the downloaded wheel into a fresh virtual environment and run `verify-anything demo` to try the installed commands without a checkout.

Verify the provided CSV transformation and preserve the observations.

```sh
verify-anything verify examples/data/contract.json \
  --before examples/data/before --after examples/data/after \
  --evidence-dir .verify-anything
```

Copy the returned `run_id` into `verify-anything replay RUN_ID --evidence-dir .verify-anything`. Use `inspect` in place of `replay` to see the original manifest and `validate CONTRACT` to check a contract before collecting state.

Use `compare-contract` from a current checkout to test a proposed contract on the same saved snapshots. The comparison identifies changed checks and shows whether the verdict would change. Use `--preserve-verdicts` in CI to require every saved decision to stay the same, or `--expect-transitions` to allow a reviewed list of specific changes. [Compare a proposed contract](examples/README.md#compare-a-proposed-contract)

Run `python examples/compare_contracts.py` to see how one proposed rule changes three saved outcomes. [Batch benchmark](docs/BENCHMARK.md#batch-contract-comparison)

| Exit | Verification result | Meaning |
| --- | --- | --- |
| 0 | ACCEPTED | Every mandatory check passed and required evidence was observed. |
| 1 | REJECTED | A mandatory check demonstrated a contract violation. |
| 2 | INCONCLUSIVE | Observation, evaluation, or requested evidence persistence could not settle the outcome. |
| 3 | Invalid invocation | The command or contract failed validation. |

Optional checks are reported and have no effect on the verdict. A demonstrated mandatory failure takes precedence over unknowns. Missing evidence cannot yield acceptance. Output is JSON and exit codes are stable across CLI verification and replay.

Keep `--evidence-dir` outside the observed directories. If a file occupies that path, choose a fresh directory. If the filesystem is out of space or read-only, choose a writable volume with room for the evidence and verify again.

## Python SDK

```python
from verify_anything import Contract, EvidenceStore, Verdict, verify

contract = Contract.load("examples/data/contract.json")
result = verify(contract, before="examples/data/before", after="examples/data/after")

if result.verdict is Verdict.ACCEPTED:
    store = EvidenceStore(".verify-anything")
    run_id = store.write(result)
    assert store.replay(run_id).verdict is Verdict.ACCEPTED
```

## How verification works

1. The reviewer defines allowed path changes, required evidence, and domain invariants in a versioned contract.
2. The verifier reads reviewer-selected before and after trees into bounded, immutable snapshots.
3. Versioned checkers evaluate the bytes and metadata independently of the producer's status messages. A per-contract evaluation budget bounds repeated reads of large artifacts.
4. An optional content-addressed bundle holds the original snapshots, contract and report. Replay checks the hashes and recomputes the decision.

The reviewer controls the contract, initial state and verifier runtime. Snapshot trees must be quiescent while observed. Use the returned manifest hash as the evidence identity and exchange it through a trusted channel. Evidence stores contain raw input and output bytes. Stage only data you are authorized to retain and share.

Integrations that control the producer lifecycle can use `VerificationSession` to capture one staged directory before and after an operation. The session records both observation boundaries and detects replacement of the observed root. See [session usage](docs/CONTRACTS.md#observing-an-operation).

To try authenticated replay, install `.[signing]` and run `python examples/attested_replay.py`. To hand evidence to a reviewer as one file, use [portable signed evidence](docs/PORTABLE.md).

## Reference

- [Contract format and checker adapters](docs/CONTRACTS.md)
- [Architecture decisions](docs/ARCHITECTURE.md)
- [Threat model and operating boundaries](docs/THREAT_MODEL.md)
- [Upstream research](docs/UPSTREAM_RESEARCH.md)
- [Exact-wheel benchmark results and methods](docs/BENCHMARK.md#exact-wheel-results)
- [Docker candidate runner](docs/RUNNER.md)
- [Signed evidence](docs/ATTESTATIONS.md)
- [Private reviewer kit](docs/REVIEWER.md)
- [Clean-room onboarding checks](docs/ONBOARDING.md)
- [Public release readiness](docs/PUBLIC_RELEASE.md)
- [Acceptance criteria and release status](docs/ACCEPTANCE.md)
- [Example contracts and replay](examples/README.md)
- [Agent skill](skills/verify-anything/SKILL.md)

The optional `mcp` extra provides an experimental stdio endpoint for a single operator-selected evidence store. See [examples](examples/README.md). The CLI and SDK work with no MCP service.

The package source uses the Apache-2.0 license. See [LICENSE](LICENSE).
