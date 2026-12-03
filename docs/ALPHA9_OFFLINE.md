# Run the alpha 9 demo offline

On a connected machine, download `verify_anything-0.1.0a9-py3-none-any.whl`. Copy it to a fresh directory on Linux or macOS. Set `VERIFY_ANYTHING_PYTHON` to an installed Python 3.11 or newer if your default `python3` is older. [Download the alpha 9 wheel](https://github.com/rudycelekli/verify-anything/releases/tag/v0.1.0a9)

Both setups verify the wheel's SHA-256 before creating `.venv` and use the staged file without an index. They save evidence in `.venv/demo-evidence` and replay the `ACCEPTED`, `REJECTED`, and `INCONCLUSIVE` demo results.

### Offline fallback

Use Python's venv and pip.

```sh
verify_anything_python="${VERIFY_ANYTHING_PYTHON:-python3}"
verify_anything_sha=dc1d0907f1d67ac78358ac676737e16568448ac7e266d14defb1b13cd397d961
verify_anything_wheel=./verify_anything-0.1.0a9-py3-none-any.whl
"$verify_anything_python" -I -c 'import sys; sys.exit(0 if sys.version_info >= (3, 11) else "Select Python 3.11 or newer with VERIFY_ANYTHING_PYTHON.")' &&
  verify_anything_file=$("$verify_anything_python" -I -c 'import hashlib, sys; from pathlib import Path; p = Path(sys.argv[1]).resolve(); sys.exit("Wheel SHA-256 mismatch") if hashlib.file_digest(p.open("rb"), "sha256").hexdigest() != sys.argv[2] else print(p.as_uri())' "$verify_anything_wheel" "$verify_anything_sha") &&
  mkdir .venv &&
  "$verify_anything_python" -I -m venv .venv &&
  (printf 'verify-anything @ %s --hash=sha256:%s\n' "$verify_anything_file" "$verify_anything_sha" |
    PIP_CONFIG_FILE=/dev/null .venv/bin/python -I -m pip --isolated --disable-pip-version-check install --no-index --no-deps --require-hashes -r /dev/stdin) &&
  .venv/bin/python -I -m verify_anything demo --evidence-dir .venv/demo-evidence --replay
```

### Offline install with uv

Use this path if uv is already installed.

```sh
verify_anything_python="${VERIFY_ANYTHING_PYTHON:-python3}"
verify_anything_sha=dc1d0907f1d67ac78358ac676737e16568448ac7e266d14defb1b13cd397d961
verify_anything_wheel=./verify_anything-0.1.0a9-py3-none-any.whl
command -v uv >/dev/null &&
  "$verify_anything_python" -I -c 'import sys; sys.exit(0 if sys.version_info >= (3, 11) else "Select Python 3.11 or newer with VERIFY_ANYTHING_PYTHON.")' &&
  verify_anything_file=$("$verify_anything_python" -I -c 'import hashlib, sys; from pathlib import Path; p = Path(sys.argv[1]).resolve(); sys.exit("Wheel SHA-256 mismatch") if hashlib.file_digest(p.open("rb"), "sha256").hexdigest() != sys.argv[2] else print(p.as_uri())' "$verify_anything_wheel" "$verify_anything_sha") &&
  mkdir .venv &&
  uv --no-config --offline --no-cache --no-python-downloads venv --no-project --python "$verify_anything_python" .venv &&
  (printf 'verify-anything @ %s --hash=sha256:%s\n' "$verify_anything_file" "$verify_anything_sha" |
    uv --no-config --offline --no-cache --no-python-downloads pip install --python .venv/bin/python --no-index --no-deps --require-hashes -r /dev/stdin) &&
  .venv/bin/python -I -m verify_anything demo --evidence-dir .venv/demo-evidence --replay
```

Use a new working directory for another run. The observed first-use study has its own frozen instructions. [Independent onboarding study](ONBOARDING.md#enroll-volunteers)
