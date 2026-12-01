# Contributing

You can help by volunteering for an observed first-use session or an independent review of protected outcomes. If you want to join the first-use study, sign up before installing or running the demo. [Volunteer form](https://github.com/rudycelekli/verify-anything/issues/new?template=study_volunteer.yml) · [Protected reviewer procedure](docs/REVIEWER.md)

Use Python 3.11 or newer on macOS or Linux. From the checkout run:

```sh
python -m pip install -e .
python -m unittest discover -s tests -v
python -m unittest discover -s benchmarks -p 'test_*.py' -v
sh examples/replay.sh
python examples/compare_contracts.py
```

Add or revise a focused test when changing verdict semantics, parsing, observation, adapters or evidence. Include negative and ambiguous outcomes for new checkers. Version an adapter when its behavior changes and explain migration effects on old receipts.

To contribute an example, start with a contract and small public or synthetic before-and-after fixtures. Include the expected verdict and commands to verify and replay it. If the example demonstrates a contract revision, show which saved outcomes change and why. Link the example from the [example catalog](examples/README.md).

Use generated or approved public fixtures. Keep protected cases and private originals outside the checkout. Review benchmark changes separately from core behavior changes when practical. Contributions are made under Apache-2.0.
