"""Demonstrate a separately registered checker that observes a frozen artifact."""

from __future__ import annotations

import json
from collections.abc import Mapping
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

from verify_anything import CheckContext, Checker, CheckOutcome, CheckStatus, Contract, verify


def validate_notice(params: Mapping[str, Any]) -> None:
    heading = params.get("heading")
    if set(params) != {"heading"} or not isinstance(heading, str) or not heading.strip():
        raise ValueError("heading must be a nonempty string.")
    if "\n" in heading or "\r" in heading or heading != heading.strip():
        raise ValueError("heading must be a trimmed single line.")


def evaluate_notice(context: CheckContext, params: Mapping[str, Any]) -> CheckOutcome:
    artifact = context.after.read("NOTICE.txt")
    if artifact is None:
        return CheckOutcome(CheckStatus.INCONCLUSIVE, "notice_unavailable")
    try:
        first_line = artifact.decode("utf-8").split("\n", 1)[0].strip()
    except UnicodeDecodeError:
        return CheckOutcome(CheckStatus.INCONCLUSIVE, "notice_invalid_encoding")
    if first_line == params["heading"]:
        return CheckOutcome(CheckStatus.PASS, "notice_heading_matches")
    return CheckOutcome(CheckStatus.FAIL, "notice_heading_differs")


NOTICE_CHECKER = Checker("1.0.0", validate_notice, evaluate_notice)


def notice_contract(heading: str) -> Contract:
    return Contract.from_dict({
        "schema_version": 1,
        "id": "notice-heading-example",
        "version": "1.0.0",
        "family": "software",
        "risk": "low",
        "checks": [{
            "id": "notice-heading",
            "type": "notice_heading",
            "mandatory": True,
            "params": {"heading": heading},
        }],
        "allowed_changes": ["NOTICE.txt"],
    })


def main() -> None:
    with TemporaryDirectory() as directory:
        before = Path(directory, "before")
        before.mkdir()
        after = Path(directory, "after")
        after.mkdir()
        (after / "NOTICE.txt").write_text("Release notice\n\nExample notices.\n", encoding="utf-8")
        result = verify(
            notice_contract("Release notice"),
            before=before,
            after=after,
            checkers={"notice_heading": NOTICE_CHECKER},
        )
        print(json.dumps(result.to_dict(), indent=2))


if __name__ == "__main__":
    main()
