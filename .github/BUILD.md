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

## Publish a GitHub alpha to PyPI

Create a public GitHub prerelease for the exact `main` commit that passed the release CI run. Attach the tested wheel, source distribution, and `SHA256SUMS` from that run. Keep the source commit, release tag, and CI run ID together in the release record.

For the first PyPI upload, a maintainer with a verified PyPI account must register a pending GitHub Trusted Publisher. Use project `verify-anything`, repository owner `rudycelekli`, repository `verify-anything`, workflow `pypi-publish.yml`, and environment `pypi`. The GitHub environment restricts deployments to `main`. [PyPI publisher settings](https://pypi.org/manage/account/publishing/) · [PyPI first upload documentation](https://docs.pypi.org/trusted-publishers/creating-a-project-through-oidc/)

```sh
gh workflow run pypi-publish.yml --repo rudycelekli/verify-anything --ref main \
  -f tag=v0.1.0a7 -f ci_run=46529647087
```

Replace the tag and CI run ID when publishing a later alpha. The workflow compares the GitHub release files byte for byte with the CI distributions before uploading. Its final job checks that PyPI lists both hashes, installs the exact wheel in a fresh environment using the public index, and checks the three demo verdicts. Starting with `0.1.0a8`, it saves evidence and replays each verdict, checking the original run ID, mandatory checks, and exit status. If PyPI rejects the publisher identity, check the pending publisher settings before retrying. If the upload succeeds and only the final verification job fails, rerun failed jobs to repeat verification without uploading the version again. [Publishing workflow](workflows/pypi-publish.yml)
