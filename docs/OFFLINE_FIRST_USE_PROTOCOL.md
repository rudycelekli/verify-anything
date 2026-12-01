# Observed first-use session with a supplied wheel

Use an empty working directory on Linux or macOS. Your observer will provide the exact alpha 8 wheel before timing begins and ask for consent before collecting any files. Run the commands when the observer asks you to start. You can pause or end the session at any point.

## Participant commands

You need Python 3.11 or newer with `venv` and pip. If `python3` is older, set `VERIFY_ANYTHING_PYTHON` to a supported interpreter. Put the supplied wheel in your working directory. The install uses the pinned local wheel and saves a pip report.

```sh
verify_anything_python="${VERIFY_ANYTHING_PYTHON:-python3}"
verify_anything_wheel=./verify_anything-0.1.0a8-py3-none-any.whl
verify_anything_sha=fe8ebb7e7611e4aea002427733b63ee236ce440bbb21922faf45187e9173ca24
"$verify_anything_python" -I -c 'import hashlib, sys; sys.exit(0 if hashlib.file_digest(open(sys.argv[1], "rb"), "sha256").hexdigest() == sys.argv[2] else "The supplied wheel does not match the approved alpha 8 wheel.")' "$verify_anything_wheel" "$verify_anything_sha" &&
  mkdir .venv &&
  "$verify_anything_python" -m venv .venv &&
  (printf '%s --hash=sha256:%s\n' "$verify_anything_wheel" "$verify_anything_sha" |
    .venv/bin/python -m pip --isolated --disable-pip-version-check install --no-index --no-deps --require-hashes --report install.json -r /dev/stdin) &&
  .venv/bin/python -I -m verify_anything demo --evidence-dir demo-evidence
```

Find the `ACCEPTED` case in the output and replace `RUN_ID` with its `run_id`. Show the replay result to your observer.

```sh
.venv/bin/python -I -m verify_anything replay RUN_ID --evidence-dir demo-evidence > replay.json &&
  cat replay.json
```

Give the observer `install.json`, `replay.json`, and the `demo-evidence` directory through the agreed private channel. Pip may record your local file path.

## Observer procedure

Confirm first-use eligibility, consent, operating system and interpreter architecture. Provide the exact wheel and agree on a private handoff before timing. Freeze this document with a `supplied-wheel` plan. Record the start, stop and any assistance using the main study procedure. Keep these sessions separate from public-download sessions. [Onboarding study procedure](ONBOARDING.md#score-a-preregistered-cohort)
