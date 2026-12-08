# Distribution validation

Use Python 3.11 or newer and uv 0.11.7. Build from a clean checkout to test the exact source revision. The CI workflow builds and tests wheels on Linux and macOS, exercises the optional MCP and Docker shell interfaces on one Linux job, and independently compares two clean builds on Linux. [CI workflow](workflows/ci.yml)

```sh
uv lock --check
SOURCE_DATE_EPOCH=$(git show -s --format=%ct HEAD)
export SOURCE_DATE_EPOCH
uv build --no-sources --require-hashes --build-constraints .github/build-constraints.txt
python -m pip install --no-index --no-deps dist/*.whl
python -m unittest discover -s tests -v
python -m unittest discover -s benchmarks -p 'test_*.py' -v
sh examples/replay.sh
python .github/scripts/check_docs.py
```

The distribution job prints SHA-256 digests after comparing the two builds. It verifies wheel RECORD entries, checks packaged Python and schema files against the source distribution, and checks for private or generated files. The job uses the same source timestamp and tool versions for both builds. Its equality check covers that build environment and revision.

When changing the project build requirements, regenerate the locked backend graph from `pyproject.toml` and review the version and hash diff. The output records hashes for both wheels and source distributions. [Build constraints](build-constraints.txt)

```sh
python - <<'PY' | uv pip compile - --python-version 3.11 --universal --generate-hashes --no-annotate --no-header -o .github/build-constraints.txt >/dev/null
import tomllib

with open("pyproject.toml", "rb") as project:
    print(*tomllib.load(project)["build-system"]["requires"], sep="\n")
PY
```

## Qualify an exact candidate wheel

Record the green push run for the chosen source commit and the wheel hash in its verified distribution artifact. Run the candidate install matrix before publication.

```sh
gh workflow run candidate-consumer.yml --ref main \
  -f ci_run="$ci_run" -f commit="$commit" -f version="$version" -f wheel_sha="$wheel_sha"
```

The workflow checks the selected CI run, source commit, and wheel digest. It installs those same wheel bytes in fresh environments on Linux and macOS, on ARM and Intel, with Python 3.11 through 3.14. Each job checks the standard replay commands and the single-command demo replay introduced in `0.1.0a9`. The retained receipts record the candidate and harness commits. After publication, use the separate public-release workflow to test delivery from the public download route. [Candidate workflow](workflows/candidate-consumer.yml) · [Public download workflow](workflows/release-consumer.yml)

Download the `candidate-compatibility-summary` artifact for the audit of all 16 configurations. It records the artifact hashes, validates the candidate and runtime identity in each receipt, and reports core replay and optional interface coverage separately. Before crediting a pass, it checks the saved demo and separate replay outputs for all three verdicts, then checks the automatic demo replay output and its exit code. An unavailable Intel dependency stays visible in `extras_unavailable` and keeps `all_extras_passed` false.

Add `-f source_sha="$source_sha"` to audit the signing and MCP interfaces across the matrix. This installs the exact wheel in a second clean environment and uses the verified source archive's lockfile and interface tests. The job records the interpreter, architecture, dependency versions, and test counts. All selected tests must run without skips. The candidate's signing and MCP extras both depend on cryptography. On Intel macOS, an archived lock without an Intel or universal macOS wheel produces an `extras_scope: no-pinned-wheel` receipt with zero tests and `passed: false` for the extras. The separate core qualification still runs. The binary-install matrix leaves cryptography source builds outside its evidence. [Upstream architecture change](https://cryptography.io/en/50.0.2/changelog/#v49-0-0)

For the experimental Intel macOS source path, add `-f intel_source_probe=true` along with the source digest. The Intel jobs build from the candidate lock's verified cryptography source archive for Python 3.11 through 3.14. They use the archived Cargo lock and install the resulting local wheels for the same interface tests. Each artifact retains the source and local wheel digests, build time, toolchain versions, runtime OpenSSL version, and build log. This probe qualifies builds on the hosted runner's toolchain. [Cryptography build prerequisites](https://cryptography.io/en/50.0.2/installation/#building-cryptography-on-macos)

## Audit the dependency versions in a candidate

Use the CI artifact named `verify-anything-audit-inputs-<commit>` or generate the same inputs from the approved distributions.

```sh
python .github/scripts/audit_inputs.py --wheel "$wheel" --wheel-sha256 "$wheel_sha" \
  --source "$source" --source-sha256 "$source_sha" --out audit-inputs
```

The inventory compares wheel dependency metadata with the project declarations in the source archive and binds the lockfile and build-constraint hashes to the two distributions. The lockfile input lists the optional runtime dependencies across its platform markers. The separate build input comes from the hash-pinned build constraints.

```sh
uvx --from pip-audit==2.10.1 pip-audit --strict --no-deps --disable-pip \
  --vulnerability-service pypi --format json -r audit-inputs/runtime.txt -o runtime-advisories.json
uvx --from pip-audit==2.10.1 pip-audit --strict --no-deps --disable-pip \
  --vulnerability-service pypi --format json -r audit-inputs/build.txt -o build-advisories.json
```

Keep the inventory, scan time, advisory reports, and tool version together. Confirm each expected package and version appears without a skip reason. Use `--format cyclonedx-json` to emit a component inventory for each scope. The advisory check is point-in-time and covers the pinned third-party Python packages. It leaves first-party code, bundled system libraries, and runtime exploitability to their respective reviews. [pip-audit documentation](https://github.com/pypa/pip-audit)

## Publish a GitHub alpha to PyPI

Prepare a draft GitHub prerelease targeting the exact `main` commit that passed the release CI run. Attach the tested wheel, source distribution, and `SHA256SUMS` from that run. Keep the source commit, release tag, and CI run ID together in the release record. [GitHub CLI draft release options](https://cli.github.com/manual/gh_release_create)

Before publishing, use an authenticated checkout with push access to read the draft. The auditor checks the draft's target commit, each required asset's uploaded status, size and digest, and byte equality with the CI artifacts. Run the packaged demo against the downloaded wheel in a clean environment. Once publication is approved, verify the public tag resolves to that commit and exercise the public download workflow. [GitHub draft access](https://docs.github.com/en/rest/releases/releases#list-releases) · [Release approval and verification](../docs/PUBLIC_RELEASE.md#open-release-gates)

```sh
gh run download "$ci_run" --name "verify-anything-distributions-$commit" --dir ci-artifacts &&
gh release view "$tag" --json tagName,isDraft,isPrerelease,targetCommitish,assets > github-release.json &&
gh release download "$tag" --pattern 'verify_anything-*' --pattern SHA256SUMS --dir release-assets &&
python -m benchmarks.release_assets --metadata github-release.json --approved ci-artifacts \
  --download release-assets --tag "$tag" --commit "$commit" --draft --out release-asset-audit.json
```

If a tag already exists for the draft, resolve it to a commit and pass it as `--tag-commit`. The hosted published-release preflight uses the same auditor with a resolved tag commit and keeps its output with the release-check evidence. [Public download workflow](workflows/release-consumer.yml)

The hosted check matched all three required public alpha 8 assets. A local check matched the alpha 9 draft and refused copies of its metadata with an incorrect wheel digest, missing wheel, or different target commit. [Release asset evidence](../docs/release-evidence/release-asset-audit-644ce5e.json)

When install instructions improve after publication, link the release notes to the README revision exercised against the published wheel. Verify the rendered links on the public release page and check the original tag and asset digests. [Alpha 8 release](https://github.com/rudycelekli/verify-anything/releases/tag/v0.1.0a8) · [Installation evidence](../docs/release-evidence/0.1.0a8-offline-after-exhaustion-d3b8f63.json)

Use `mode=verify-candidate` to check the CI distributions before creating the GitHub release, or `mode=verify-release` to also verify the published GitHub assets. Both modes retain their evidence and skip the PyPI upload. Supply a `qualification_run` to bind a successful compatibility audit to the exact CI run, source revision, wheel, and audited source archive. The audit must contain all 16 clean install and replay results. Its optional-interface results remain visible, including unavailable configurations.

```sh
gh workflow run pypi-publish.yml --repo rudycelekli/verify-anything --ref main \
  -f tag=v0.1.0a9 -f ci_run=46745155347 -f qualification_run=46745673019 -f mode=verify-release
```

The alpha 9 preflight matched the published GitHub assets, CI distribution hashes, and full compatibility audit for build `6af980d`. Its PyPI upload and public-install jobs were skipped. [Approved build evidence](../docs/release-evidence/0.1.0a9-6af980d-candidate-qualification.json) · [Published release preflight](https://github.com/rudycelekli/verify-anything/actions/runs/46751480861)

Earlier hosted checks accepted the matching alpha 9 audit, rejected it against a different successful build, and matched the published alpha 8 GitHub files to their verified build. All three checks skipped the PyPI jobs. [Preflight runs and artifact hashes](../docs/release-evidence/pypi-preflight-9873f7c.json)

For the first PyPI upload, a maintainer with a verified PyPI account must register a pending GitHub Trusted Publisher. Use project `verify-anything`, repository owner `rudycelekli`, repository `verify-anything`, workflow `pypi-publish.yml`, and environment `pypi`. The GitHub environment restricts deployments to `main`. [PyPI publisher settings](https://pypi.org/manage/account/publishing/) · [PyPI first upload documentation](https://docs.pypi.org/trusted-publishers/creating-a-project-through-oidc/)

```sh
gh workflow run pypi-publish.yml --repo rudycelekli/verify-anything --ref main \
  -f tag=v0.1.0a9 -f ci_run=46745155347 -f qualification_run=46745673019 -f mode=publish
```

Replace the tag and CI run ID when publishing a later alpha. The workflow compares the GitHub release files byte for byte with the CI distributions before uploading. Its final job checks that PyPI lists both hashes, installs the exact wheel in a fresh environment using the public index, and checks the three demo verdicts. Starting with `0.1.0a8`, it saves evidence and replays each verdict, checking the original run ID, mandatory checks, and exit status. If PyPI rejects the publisher identity, check the pending publisher settings before retrying. If the upload succeeds and only the final verification job fails, rerun failed jobs to repeat verification without uploading the version again. [Publishing workflow](workflows/pypi-publish.yml)

After a successful public check, download the `pypi-public-install` run artifact. It records the distribution hashes, Python version, demo verdicts, run IDs, and whether replay was verified. The receipt is retained for 30 days.

The first alpha 9 upload attempt passed artifact verification and stopped at PyPI's `invalid-publisher` response. Once the publisher is registered, retry only the failed jobs while the verified distribution artifact is retained. New publish runs retain the verified distributions and their check evidence for 30 days. For an existing run, check the `expired` and `expires_at` fields before retrying. If the artifact is expired or absent and the version is still absent from PyPI, dispatch the full publish command above with the retained CI and qualification inputs. This applies to the first alpha 9 attempt as of December 8, 2026. [Alpha 9 attempt evidence](../docs/release-evidence/0.1.0a9-pypi-attempt-1.json)

```sh
gh api repos/rudycelekli/verify-anything/actions/runs/47271250067/artifacts \
  --jq '.artifacts[] | select(.name == "verified-pypi-distributions") | {expired, expires_at}'
```
