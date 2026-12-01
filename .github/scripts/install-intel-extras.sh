#!/bin/bash
# Install one SHA-256-pinned Verify Anything release and its optional extras on Intel macOS.
set -euo pipefail

if [[ "$#" -ne 5 || "$(uname -s)" != Darwin || "$(uname -m)" != x86_64 ]]; then
  printf 'Usage on Intel macOS: %s WHEEL WHEEL_SHA256 SDIST SDIST_SHA256 NEW_OUTPUT_DIR\n' "$0" >&2
  exit 2
fi

wheel="$(cd "$(dirname "$1")" && pwd -P)/$(basename "$1")"
source="$(cd "$(dirname "$3")" && pwd -P)/$(basename "$3")"
wheel_sha=$2
source_sha=$4
project_name=$(basename "$source" .tar.gz)
[[ "$project_name" =~ ^verify_anything-[0-9]+\.[0-9]+\.[0-9]+a[0-9]+$ ]]
[[ "$(basename "$wheel")" = "$project_name-py3-none-any.whl" ]]
[[ "$wheel_sha" =~ ^[0-9a-f]{64}$ && "$source_sha" =~ ^[0-9a-f]{64}$ ]]
if [[ "$(shasum -a 256 < "$wheel" | cut -d ' ' -f 1)" != "$wheel_sha" ]]; then
  printf 'Verify Anything wheel SHA-256 differs from its pin.\n' >&2
  exit 1
fi
if [[ "$(shasum -a 256 < "$source" | cut -d ' ' -f 1)" != "$source_sha" ]]; then
  printf 'Verify Anything source archive SHA-256 differs from its pin.\n' >&2
  exit 1
fi
if ! base_python=$(command -v "${VA_EXTRAS_PYTHON:-python3}") ||
   ! "$base_python" -I -c 'import platform, sys; sys.exit(platform.machine() != "x86_64" or sys.version_info < (3, 11))'; then
  printf 'Select an Intel Python 3.11 or newer with VA_EXTRAS_PYTHON before building the extras.\n' >&2
  exit 2
fi
base_python="$(cd "$(dirname "$base_python")" && pwd -P)/$(basename "$base_python")"
script_dir=$(cd "$(dirname "$0")" && pwd -P)

unset PYTHONPATH PYTHONHOME
mkdir -m 700 "$5"
output=$(cd "$5" && pwd -P)
project="$output/project"
mkdir "$project"
for file in pyproject.toml uv.lock; do
  tar -xOzf "$source" "$project_name/$file" > "$project/$file"
done
requirements="$output/requirements.txt"
uv export --project "$project" --locked --extra mcp --extra signing --no-emit-project \
  --output-file "$requirements"
(
  cd "$project"
  bash "$script_dir/build-intel-cryptography.sh" "$requirements" "$output/build" "$base_python"
)
(cd "$output/build/wheelhouse" && shasum -a 256 -c "$output/build/local-wheel.sha256")

"$base_python" -I -m venv "$output/venv"
consumer="$output/venv/bin/python"
"$consumer" -I -m pip --isolated --disable-pip-version-check install --no-index --no-deps \
  "$wheel" "$output/build/wheelhouse/"*.whl
"$consumer" -I -m pip --isolated --disable-pip-version-check install --require-hashes --no-deps \
  --only-binary :all: -r "$output/build/runtime-without-cryptography.txt"
"$consumer" -I -m pip check
"$consumer" -I -m verify_anything --version
printf 'Environment ready at %s\n' "$output/venv"
