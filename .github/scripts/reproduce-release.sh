#!/bin/sh
# Run the benchmark sources from a pinned release archive against its pinned wheel.
set -eu

if [ "$#" -ne 5 ]; then
    printf 'Usage: %s WHEEL WHEEL_SHA256 SOURCE_TAR_GZ SOURCE_SHA256 NEW_RESULTS_DIR\n' "$0" >&2
    exit 2
fi

wheel_path=$1
wheel_sha=$2
source_path=$3
source_sha=$4
results_path=$5
python_cmd=${VA_RELEASE_PYTHON:-python3}
if ! python_cmd=$(command -v "$python_cmd") ||
    ! "$python_cmd" -I -c 'import sys; sys.exit(sys.version_info < (3, 11))'; then
    printf 'Python 3.11 or newer is required. Set VA_RELEASE_PYTHON to a supported Python executable.\n' >&2
    exit 2
fi
case "$python_cmd" in
    /*) ;;
    *) python_cmd="$PWD/$python_cmd" ;;
esac

check_pin() {
    case "$2" in
        *[!0123456789abcdef]*) return 1 ;;
    esac
    [ "${#2}" -eq 64 ] && [ "$(shasum -a 256 < "$1" | cut -d ' ' -f 1)" = "$2" ]
}

unset PYTHONPATH PYTHONHOME
work=$(mktemp -d)
trap 'rm -rf "$work"' 0
wheel="$work/${wheel_path##*/}"
source_archive="$work/${source_path##*/}"
case "$wheel" in
    *.whl) ;;
    *) printf 'Expected a .whl file\n' >&2; exit 2 ;;
esac
case "$source_archive" in
    *.tar.gz) ;;
    *) printf 'Expected a .tar.gz source distribution\n' >&2; exit 2 ;;
esac
cp "$wheel_path" "$wheel"
cp "$source_path" "$source_archive"
if ! check_pin "$wheel" "$wheel_sha" || ! check_pin "$source_archive" "$source_sha"; then
    printf 'Wheel or source SHA-256 differs from its pin\n' >&2
    exit 2
fi

mkdir "$results_path"
results=$(cd "$results_path" && pwd -P)
printf '%s  %s\n' "$wheel_sha" "${wheel##*/}" "$source_sha" "${source_archive##*/}" > "$results/SHA256SUMS"
mkdir "$work/source"
tar -xzf "$source_archive" -C "$work/source"
source_name=${source_archive##*/}
cd "$work/source/${source_name%.tar.gz}"

"$python_cmd" -I -m venv "$work/venv"
python="$work/venv/bin/python"
PIP_CONFIG_FILE=/dev/null "$python" -I -m pip --isolated --disable-pip-version-check install \
    --no-index --no-deps --no-cache-dir "$wheel"
version=$("$python" -I -c 'import tomllib; print(tomllib.load(open("pyproject.toml", "rb"))["project"]["version"])')
"$python" -I -c 'from importlib.metadata import version; import sys; sys.exit(version("verify-anything") != sys.argv[1])' "$version"

status=0
"$python" -m benchmarks.run --manifest "$results/development-manifest.json" \
    --audit-manifest "$results/evaluator-manifest.json" --out "$results/development-report.json" || status=1
"$python" -m benchmarks.workflow_run --manifest "$results/workflow-manifest.json" \
    --out "$results/workflow-report.json" || status=1
if [ -f benchmarks/json_pointer_relations.py ]; then
    "$python" -m benchmarks.json_pointer_relations --manifest "$results/pointer-relations-manifest.json" \
        --out "$results/pointer-relations-report.json" || status=1
fi
set --
if "$python" -m benchmarks.onboarding --help | grep -qF -- '--demo-with-replay'; then
    set -- --demo-with-replay
fi
"$python" -m benchmarks.onboarding \
    --wheel "$wheel" --wheel-sha256 "$wheel_sha" --version "$version" --runs 5 --replay-demo \
    --out "$results/onboarding-report.json" "$@" || status=1
if [ -f benchmarks/demo_handoff.py ]; then
    "$python" -m benchmarks.demo_handoff produce "$results/demo-handoff" || status=1
fi
if [ -f benchmarks/reviewer_handoff.py ]; then
    "$python" -m benchmarks.reviewer_handoff --wheel "$wheel" --wheel-sha256 "$wheel_sha" \
        --out "$results/reviewer-handoff" || status=1
fi
printf 'Wrote benchmark reports to %s\n' "$results"
exit "$status"
