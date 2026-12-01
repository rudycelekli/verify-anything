"""Self-contained examples for a fresh Verify Anything installation."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory

from .contract import Contract
from .engine import Verdict, verify
from .evidence import EvidenceStore


def _demo_contract() -> Contract:
    return Contract.from_dict({
        "schema_version": 1, "id": "demo-feature-flag", "version": "1", "family": "software", "risk": "low",
        "checks": [{
            "id": "feature-enabled", "type": "json_equal", "mandatory": True,
            "params": {"path": "settings.json", "expected": {"enabled": True}},
        }],
        "allowed_changes": ["settings.json", "receipt.txt"],
        "evidence": {"required_paths": ["receipt.txt"]},
    })


def run_demo(*, store: EvidenceStore | None = None) -> dict:
    """Run the normal verifier on three small synthetic directory transitions."""
    contract = _demo_contract()
    cases = (
        ("flag enabled and evidence present", True, True, Verdict.ACCEPTED),
        ("flag still disabled", False, True, Verdict.REJECTED),
        ("flag enabled and evidence missing", True, False, Verdict.INCONCLUSIVE),
    )
    observed = []
    with TemporaryDirectory(prefix="verify-anything-demo-") as temporary:
        root = Path(temporary)
        before = root / "before"
        before.mkdir()
        (before / "settings.json").write_text('{"enabled": false}', encoding="utf-8")
        for index, (description, enabled, receipt_present, expected) in enumerate(cases):
            after = root / f"after-{index}"
            after.mkdir()
            (after / "settings.json").write_text(json.dumps({"enabled": enabled}), encoding="utf-8")
            if receipt_present:
                (after / "receipt.txt").write_text("Synthetic demo evidence\n", encoding="utf-8")
            verification = verify(contract, before=before, after=after)
            row = {
                "case": description, "expected": expected.value, "verdict": verification.verdict.value,
                "mandatory_checks": [
                    check.to_dict() for check in verification.checks if check.mandatory
                ],
            }
            if store is not None:
                row["run_id"] = store.write(verification)
            observed.append(row)
    return {"synthetic": True, "passed": all(row["verdict"] == row["expected"] for row in observed), "cases": observed}
