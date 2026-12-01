# Observed first-use session

Open the participant commands when your observer asks you to start. Allow about five minutes for the task. You can pause or end the session at any point. Use an empty working directory and the packaged demo data on Linux or macOS. The observer will ask for consent before timing or collecting files.

## Participant commands

Run this in the terminal. You need Python 3.11 or newer with `venv` and pip available. If `python3` is older, set `VERIFY_ANYTHING_PYTHON` to a supported interpreter. The install command downloads the exact public alpha wheel and saves its installation report.

```sh
verify_anything_python="${VERIFY_ANYTHING_PYTHON:-python3}"
"$verify_anything_python" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 11) else "Select Python 3.11 or newer with VERIFY_ANYTHING_PYTHON.")' &&
  mkdir .venv &&
  "$verify_anything_python" -m venv .venv &&
  .venv/bin/python -m pip install --report install.json 'https://github.com/rudycelekli/verify-anything/releases/download/v0.1.0a8/verify_anything-0.1.0a8-py3-none-any.whl#sha256=fe8ebb7e7611e4aea002427733b63ee236ce440bbb21922faf45187e9173ca24' &&
  .venv/bin/python -I -m verify_anything demo --evidence-dir demo-evidence
```

Find the case with verdict `ACCEPTED` in the demo output. Replace `RUN_ID` below with that case's `run_id`, then run the command. Show the replay result to your observer.

```sh
.venv/bin/python -I -m verify_anything replay RUN_ID --evidence-dir demo-evidence > replay.json &&
  cat replay.json
```

Give the observer `install.json`, `replay.json`, and the `demo-evidence` directory through the agreed private channel. The files contain synthetic evidence and may include local file paths. You can tell the observer where you got stuck even if the task ended early.

## Observer procedure

Before timing, confirm first-use eligibility, consent, Python and platform, and the participant's interpreter architecture. Agree on the private evidence handoff. Freeze this page with the public wheel pin and the pseudonymous roster in the study plan.

Start timing when the participant opens the participant commands. Record the UTC start and stop and elapsed seconds. Stop when you see the replay return successfully and display the accepted result. Record any help you provided. Collect the original reports and evidence directory and copy them into the participant's private study entry. Use the main procedure for failed or abandoned attempts and scoring. [Onboarding study procedure](ONBOARDING.md#score-a-preregistered-cohort)
