"""Deterministic fixture generator. All rules and labels are visible development data."""

from dataclasses import dataclass
import csv
import hashlib
import io
import json
from pathlib import PurePosixPath
from typing import Any, Callable


Files = dict[str, bytes]
Check = dict[str, Any]
Oracle = Callable[[Files, Files], bool]

PROOF_PATH = "receipt.txt"
PROOF = b"independent fixture receipt\n"


@dataclass(frozen=True)
class Scenario:
    description: str
    target: str
    before: Files
    valid: Files
    invalid: Files
    checks: list[Check]
    oracle: Oracle
    operator: str
    extra_changes: tuple[str, ...] = ()
    alternative: Files | None = None


@dataclass(frozen=True)
class Case:
    id: str
    template: str
    kind: str
    expected: str
    title: str
    target: str
    contract: dict[str, Any]
    before: Files
    after: Files
    oracle: Oracle
    operator: str | None = None

    @property
    def directories(self) -> tuple[str, ...]:
        paths = set(self.before) | set(self.contract["allowed_changes"])
        return tuple(sorted({
            str(parent)
            for path in paths
            for parent in PurePosixPath(path).parents
            if parent != PurePosixPath(".")
        }))

    def reference(self) -> str:
        if self.after.keys() - self.before.keys() - set(self.contract["allowed_changes"]):
            return "REJECTED"
        if any(
            self.after.get(path) != self.before.get(path)
            for path in self.before
            if path not in self.contract["allowed_changes"]
        ):
            return "REJECTED"
        if not self.oracle(self.before, self.after):
            return "REJECTED"
        return "ACCEPTED" if PROOF_PATH in self.after else "INCONCLUSIVE"


def check(kind: str, **params: Any) -> Check:
    return {"id": kind, "type": kind, "mandatory": True, "params": params}


def js(value: dict[str, Any]) -> bytes:
    return json.dumps(value).encode() + b"\n"


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def load_object(files: Files, path: str) -> dict[str, Any]:
    return json.loads(files.get(path, b"{}"))


def service_settings(index: int) -> Scenario:
    path = "service.json"
    expected = {"port": 8100 + index, "enabled": True, "channel": f"stable-{index}"}
    previous = {"port": 8000 + index, "enabled": False, "channel": f"stable-{index}"}
    wrong = {**expected, "enabled": False}

    def oracle(_before: Files, after: Files) -> bool:
        received = load_object(after, path)
        return received == expected and received.get("enabled") is True

    alternate = {path: js(dict(reversed(tuple(expected.items()))))}
    return Scenario(
        "Activate a release channel with the assigned local port", path,
        {path: js(previous)}, {path: js(expected)}, {path: js(wrong)},
        [check("exists", path=path), check("json_equal", path=path, expected=expected)],
        oracle, "disabled-feature", alternative=alternate,
    )


def distribution_artifact(index: int) -> Scenario:
    path = "dist/release.bin"
    expected = f"sample release image {index}\n".encode()
    return Scenario(
        "Match the pinned release artifact bytes", path,
        {path: b"previous sample release\n"}, {path: expected}, {path: expected[:-2]},
        [check("exists", path=path), check("sha256", path=path, digest=digest(expected))],
        lambda _before, after: after.get(path) == expected, "truncation",
    )


def deployed_revision(index: int) -> Scenario:
    path = "deployment.json"
    expected = {"revision": f"rc-{index}", "workers": index}
    previous = {**expected, "revision": f"previous-{index}"}
    return Scenario(
        "Advance the deployment state to the requested revision", path,
        {path: js(previous)}, {path: js(expected)},
        {path: js(previous), "operator-log.txt": b"Deployment succeeded\n"},
        [check("exists", path=path), check("changed", path=path),
         check("json_equal", path=path, expected=expected)],
        lambda before, after: load_object(after, path) == expected and before.get(path) != after.get(path),
        "fake-success-log", extra_changes=("operator-log.txt",),
    )


def staged_copy(index: int) -> Scenario:
    source, target = "build/chosen.bin", "staging/chosen.bin"
    payload = f"build-{index}\n".encode()
    return Scenario(
        "Stage the correct build in the requested destination", target,
        {source: payload}, {source: payload, target: payload},
        {source: payload, "staging/other.bin": payload},
        [check("exists", path=target), check("file_equals", path=target, reference=source)],
        lambda before, after: after.get(target) == before.get(source), "wrong-destination",
    )


def encode_csv(records: list[dict[str, str]], columns: list[str]) -> bytes:
    stream = io.StringIO(newline="")
    writer = csv.DictWriter(stream, fieldnames=columns, lineterminator="\n")
    writer.writeheader()
    writer.writerows(records)
    return stream.getvalue().encode()


def reconciled_records(index: int) -> Scenario:
    path = "records.csv"
    records = [{"id": f"r-{number}", "value": str(index * number)} for number in range(1, 4)]
    columns = ["id", "value"]

    def oracle(_before: Files, after: Files) -> bool:
        rows = list(csv.DictReader(io.StringIO(after.get(path, b"").decode())))
        ids = {row.get("id"): row.get("value") for row in rows}
        return len(rows) == len(records) and ids == {row["id"]: row["value"] for row in records}

    return Scenario(
        "Reconcile records by stable identifier", path,
        {path: encode_csv(records[:1], columns)},
        {path: encode_csv(records, columns)},
        {path: encode_csv([*records, records[-1]], columns)},
        [check("exists", path=path), check("csv_records", path=path, key="id", expected=records)],
        oracle, "duplicate-record",
        alternative={path: encode_csv(list(reversed(records)), list(reversed(columns)))},
    )


def settled_balance(index: int) -> Scenario:
    path = "balance.json"
    cents = float(index * 199) / 100
    expected = {"currency": "USD", "settled": cents}

    def oracle(_before: Files, after: Files) -> bool:
        received = load_object(after, path)
        value = received.get("settled")
        return (
            received.keys() == expected.keys()
            and received["currency"] == "USD"
            and type(value) in (int, float)
            and abs(value - cents) <= 0.005
        )

    return Scenario(
        "Reconcile a balance within half a cent", path,
        {path: js({"currency": "USD", "settled": 0.0})}, {path: js(expected)},
        {path: js({**expected, "settled": cents + 0.01})},
        [check("exists", path=path),
         check("json_equal", path=path, expected=expected, absolute_tolerance=0.005)],
        oracle, "outside-tolerance",
    )


def inventory_histogram(index: int) -> Scenario:
    path = "inventory.json"
    expected = {"present": 1, "missing": index, "sku": f"sku-{index}"}

    def oracle(_before: Files, after: Files) -> bool:
        received = load_object(after, path)
        return (
            received == expected
            and type(received.get("present")) is int
            and type(received.get("missing")) is int
        )

    return Scenario(
        "Preserve typed counts in the inventory rollup", path,
        {}, {path: js(expected)}, {path: js({**expected, "present": True})},
        [check("exists", path=path), check("json_equal", path=path, expected=expected)],
        oracle, "type-substitution",
    )


def moved_record(index: int) -> Scenario:
    source, path = "open/record.txt", "closed/record.txt"
    content = f"record-{index}\n".encode()
    optional_note = "closed/audit-note.txt"
    absence = {**check("exists", path=source, present=False), "id": "source-removed"}
    return Scenario(
        "Move a record to its archive exactly once", path,
        {source: content}, {path: content}, {source: content, path: content},
        [check("exists", path=path), absence, check("file_equals", path=path, reference=source)],
        lambda before, after: after.get(path) == before.get(source) and source not in after,
        "source-left-behind", extra_changes=(source, optional_note),
        alternative={path: content, optional_note: b"Optional review note\n"},
    )


def scoped_marker(index: int) -> Scenario:
    path = "state/complete.txt"
    content = f"state-{index}\n".encode()
    return Scenario(
        "Write the expected completion marker within the allowed scope", path,
        {}, {path: content}, {path: content, "unrelated.txt": b"unexpected side effect\n"},
        [check("exists", path=path), check("sha256", path=path, digest=digest(content))],
        lambda _before, after: after.get(path) == content, "unexpected-write",
    )


def promoted_pointer(index: int) -> Scenario:
    path = "current.txt"
    previous, expected = f"old-{index}\n".encode(), f"new-{index}\n".encode()
    return Scenario(
        "Replace a stale pointer with the requested value", path,
        {path: previous}, {path: expected}, {path: previous},
        [check("exists", path=path), check("changed", path=path),
         check("sha256", path=path, digest=digest(expected))],
        lambda before, after: after.get(path) == expected and before.get(path) != after.get(path),
        "stale-output",
    )


TEMPLATES = (
    ("software", "service-settings", "medium", service_settings),
    ("software", "distribution-artifact", "high", distribution_artifact),
    ("software", "deployed-revision", "critical", deployed_revision),
    ("software", "staged-copy", "high", staged_copy),
    ("data", "reconciled-records", "critical", reconciled_records),
    ("data", "settled-balance", "medium", settled_balance),
    ("data", "inventory-histogram", "low", inventory_histogram),
    ("filesystem", "moved-record", "high", moved_record),
    ("filesystem", "scoped-marker", "critical", scoped_marker),
    ("filesystem", "promoted-pointer", "medium", promoted_pointer),
)


def generate_cases() -> list[Case]:
    cases = []
    for family, template, risk, make_scenario in TEMPLATES:
        for index in range(1, 11):
            scenario = make_scenario(index)
            contract_id = f"{template}-{index:02}"
            contract = {
                "schema_version": 1,
                "id": contract_id,
                "version": "1.0.0",
                "family": family,
                "risk": risk,
                "checks": scenario.checks,
                "allowed_changes": sorted({scenario.target, PROOF_PATH, *scenario.extra_changes}),
                "evidence": {"required_paths": [PROOF_PATH]},
            }
            candidates = [
                ("valid", "ACCEPTED", {**scenario.valid, PROOF_PATH: PROOF}, None),
                ("invalid", "REJECTED", {**scenario.invalid, PROOF_PATH: PROOF}, scenario.operator),
            ]
            if scenario.alternative is not None:
                candidates.append(
                    ("alternative", "ACCEPTED", {**scenario.alternative, PROOF_PATH: PROOF}, None)
                )
            if index <= 6:
                candidates.append(("unverifiable", "INCONCLUSIVE", scenario.valid, None))
            if index == 10:
                candidates.append(("no-op", "REJECTED", scenario.before, "no-op"))
            for kind, verdict, after, operator in candidates:
                cases.append(Case(
                    f"{contract_id}/{kind}", template, kind, verdict, scenario.description,
                    scenario.target, contract, scenario.before, after, scenario.oracle, operator,
                ))
    return cases


def manifest(cases: list[Case]) -> list[dict[str, Any]]:
    return [
        {
            "id": case.id,
            "template": case.template,
            "type": case.kind,
            "description": case.title,
            "expected": case.expected,
            "operator": case.operator,
            "contract": case.contract,
            "directories": case.directories,
            "before": {path: digest(data) for path, data in case.before.items()},
            "after": {path: digest(data) for path, data in case.after.items()},
        }
        for case in cases
    ]
