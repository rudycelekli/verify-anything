#!/bin/sh
set -eu

examples=$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)
scratch=$(mktemp -d "${TMPDIR:-/tmp}/verify-anything-replay.XXXXXX")
trap 'rm -rf -- "$scratch"' EXIT

for family in software data filesystem; do
    fixture="$examples/$family"
    verify-anything validate "$fixture/contract.json" >/dev/null
    result=$(verify-anything verify "$fixture/contract.json" \
        --before "$fixture/before" --after "$fixture/after" --evidence-dir "$scratch")
    run_id=$(printf '%s\n' "$result" | python3 -c 'import json, sys; print(json.load(sys.stdin)["run_id"])')
    verify-anything inspect "$run_id" --evidence-dir "$scratch" >/dev/null
    verify-anything replay "$run_id" --evidence-dir "$scratch" >/dev/null
    printf '%s: accepted and replayed\n' "$family"
done
