"""Execution of a trusted contract against verifier-observed snapshots."""

from copy import deepcopy
from dataclasses import dataclass
from datetime import datetime, timezone
from enum import StrEnum
import platform
from pathlib import Path
from time import perf_counter_ns
from typing import Mapping
from uuid import uuid4

from .checks import Checker, CheckContext, CheckOutcome, CheckStatus, compile_checks
from .common import VerifyAnythingError, canonical_json, sha256, token
from .contract import Contract, snapshot_limits
from .snapshot import ObservationError, Snapshot, capture
from .version import __version__


class Verdict(StrEnum):
    ACCEPTED = "ACCEPTED"
    REJECTED = "REJECTED"
    INCONCLUSIVE = "INCONCLUSIVE"


@dataclass(frozen=True, slots=True)
class CheckResult:
    id: str
    type: str
    version: str
    mandatory: bool
    status: CheckStatus
    code: str

    def to_dict(self) -> dict:
        return {
            "id": self.id, "type": self.type, "version": self.version,
            "mandatory": self.mandatory, "status": self.status.value, "code": self.code,
        }


@dataclass(frozen=True, slots=True)
class Result:
    execution_id: str
    contract: Contract
    verdict: Verdict
    checks: tuple[CheckResult, ...]
    before: Snapshot | None
    after: Snapshot | None
    changed_paths: tuple[str, ...]
    unavailable_paths: tuple[str, ...]
    issues: tuple[str, ...]
    environment: tuple[tuple[str, str], ...]
    started_at: str
    finished_at: str
    total_ns: int
    checks_ns: int

    def to_dict(self) -> dict:
        value = self.contract.to_dict()
        environment = dict(self.environment)
        return {
            "schema_version": 1,
            "execution_id": self.execution_id,
            "verdict": self.verdict.value,
            "contract": {
                "id": value["id"], "version": value["version"], "sha256": self.contract.sha256,
                "family": value["family"], "risk": value["risk"],
            },
            "checks": [item.to_dict() for item in self.checks],
            "snapshots": {
                "before": self.before.sha256 if self.before is not None else None,
                "after": self.after.sha256 if self.after is not None else None,
            },
            "changed_paths": list(self.changed_paths),
            "missing_required_paths": list(self.unavailable_paths),
            "issues": list(self.issues),
            "environment": environment,
            "environment_sha256": sha256(canonical_json(environment)),
            "provenance": {"observer": "local-directory-snapshot/v1", "engine": __version__},
            "started_at": self.started_at,
            "finished_at": self.finished_at,
            "timing_ns": {
                "total": self.total_ns, "checks": self.checks_ns,
                "overhead": self.total_ns - self.checks_ns,
            },
        }


def _observe(path, limits, name, issues):
    try:
        return capture(Path(path), limits)
    except ObservationError:
        issues.append(f"{name}_observation_incomplete")
        return None


def _timestamp():
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")


def _environment():
    return tuple(sorted({
        "engine": __version__,
        "python": platform.python_version(),
        "implementation": platform.python_implementation(),
        "system": platform.system(),
        "system_release": platform.release(),
        "machine": platform.machine(),
    }.items()))


def _verdict(checks):
    required = {check.status for check in checks if check.mandatory}
    if CheckStatus.FAIL in required:
        return Verdict.REJECTED
    if required == {CheckStatus.PASS}:
        return Verdict.ACCEPTED
    return Verdict.INCONCLUSIVE


def _check(declaration, checker, context):
    if context is None:
        return CheckOutcome(CheckStatus.INCONCLUSIVE, "snapshot_unavailable")
    try:
        outcome = checker.evaluate(context, deepcopy(declaration["params"]))
    except Exception:
        return CheckOutcome(CheckStatus.INCONCLUSIVE, "checker_error")
    if (
        not isinstance(outcome, CheckOutcome) or not isinstance(outcome.status, CheckStatus)
        or not token(outcome.code)
    ):
        return CheckOutcome(CheckStatus.INCONCLUSIVE, "invalid_checker_result")
    return outcome


def _policy_result(name, status, code):
    return CheckResult(name, name, "1", True, status, code)


def _evaluate(contract, compiled, before, after, issues, started_at, started_ns):
    declarations = contract.to_dict()
    context = CheckContext(before, after) if before is not None and after is not None else None
    required_paths = declarations.get("evidence", {}).get("required_paths", [])
    changed_paths = ()
    missing_paths = ()
    results = []
    if context is None:
        results.append(_policy_result("@allowed_changes", CheckStatus.INCONCLUSIVE, "snapshot_unavailable"))
    else:
        paths = before.entries.keys() | after.entries.keys()
        changed_paths = tuple(sorted(path for path in paths if before.entries.get(path) != after.entries.get(path)))
        unauthorized = set(changed_paths) - set(declarations["allowed_changes"])
        results.append(_policy_result(
            "@allowed_changes",
            CheckStatus.FAIL if unauthorized else CheckStatus.PASS,
            "unexpected_changes" if unauthorized else "matched",
        ))
    if after is not None:
        missing_paths = tuple(sorted(set(required_paths) - after.entries.keys()))
    unavailable = after is None or bool(missing_paths)
    results.append(_policy_result(
        "@required_evidence",
        CheckStatus.INCONCLUSIVE if unavailable else CheckStatus.PASS,
        "evidence_unavailable" if unavailable else "matched",
    ))
    checks_ns = 0
    for declaration, checker in compiled:
        check_start = perf_counter_ns()
        outcome = _check(declaration, checker, context)
        checks_ns += perf_counter_ns() - check_start
        results.append(CheckResult(
            declaration["id"], declaration["type"], checker.version, declaration["mandatory"],
            outcome.status, outcome.code,
        ))
    verdict = _verdict(results)
    environment = _environment()
    finished_at = _timestamp()
    return Result(
        uuid4().hex, contract, verdict, tuple(results), before, after, changed_paths, missing_paths,
        tuple(issues), environment, started_at, finished_at, perf_counter_ns() - started_ns, checks_ns,
    )


def verify(
    contract: Contract, *, before: str | Path, after: str | Path,
    checkers: Mapping[str, Checker] | None = None,
) -> Result:
    """Validate first, then independently observe two quiescent directory trees."""
    started_at = _timestamp()
    started_ns = perf_counter_ns()
    if not isinstance(contract, Contract):
        raise VerifyAnythingError("expected a Contract")
    declarations = contract.to_dict()
    compiled = compile_checks(declarations["checks"], checkers)
    limits = snapshot_limits(declarations)
    issues = []
    initial = _observe(before, limits, "before", issues)
    final = _observe(after, limits, "after", issues)
    return _evaluate(contract, compiled, initial, final, issues, started_at, started_ns)


def _replay(contract, before, after, checkers):
    started_at = _timestamp()
    started_ns = perf_counter_ns()
    compiled = compile_checks(contract.to_dict()["checks"], checkers)
    issues = [
        f"{name}_observation_incomplete"
        for name, snapshot in (("before", before), ("after", after)) if snapshot is None
    ]
    return _evaluate(contract, compiled, before, after, issues, started_at, started_ns)
