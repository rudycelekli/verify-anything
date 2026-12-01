"""Execution of a trusted contract against verifier-observed snapshots."""

from copy import deepcopy
from dataclasses import dataclass
from datetime import datetime, timezone
from enum import StrEnum
import os
import platform
from pathlib import Path
from threading import Lock
from time import perf_counter_ns
from typing import TYPE_CHECKING, Mapping
from uuid import uuid4
from weakref import finalize

from .checks import Checker, CheckContext, CheckOutcome, CheckStatus, compile_checks
from .common import VerifyAnythingError, canonical_json, sha256, token
from .contract import Contract, snapshot_limits
from .snapshot import ObservationError, Snapshot, capture
from .version import __version__

if TYPE_CHECKING:
    from .runner import DockerCandidate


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
    observer: str = "local-directory-snapshot/v1"
    provenance_details: tuple[tuple[str, str], ...] = ()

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
            "provenance": {
                "observer": self.observer, "engine": __version__, **dict(self.provenance_details),
            },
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


def _evaluation_bytes(declaration, context):
    if context is None:
        return 0
    params = declaration["params"]
    if declaration["type"] == "file_equals":
        return len(context.before.read(params["reference"]) or b"") + len(
            context.after.read(params["path"]) or b""
        )
    if declaration["type"] in ("sha256", "text_contains", "json_equal", "json_pointer_equal", "csv_records"):
        return len(context.after.read(params["path"]) or b"")
    return 0


def _policy_result(name, status, code):
    return CheckResult(name, name, "1", True, status, code)


def _snapshot_policy(declarations, before, after):
    required_paths = declarations.get("evidence", {}).get("required_paths", [])
    changed_paths = ()
    missing_paths = ()
    results = []
    if before is None or after is None:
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
    return changed_paths, missing_paths, results


def _evaluate(
    contract, compiled, before, after, issues, started_at, started_ns, *,
    prior_work_ns=0, observer="local-directory-snapshot/v1", provenance_details=(),
):
    declarations = contract.to_dict()
    changed_paths, missing_paths, results = _snapshot_policy(declarations, before, after)
    context = (
        CheckContext(before, after, frozenset(changed_paths))
        if before is not None and after is not None else None
    )
    checks_ns = 0
    budget = snapshot_limits(declarations)["max_evaluation_bytes"]
    observed = {}
    # Optional predicates can use spare work budget without reducing mandatory coverage.
    for declaration, checker in sorted(compiled, key=lambda item: not item[0]["mandatory"]):
        check_start = perf_counter_ns()
        cost = _evaluation_bytes(declaration, context)
        if cost > budget:
            outcome = CheckOutcome(CheckStatus.INCONCLUSIVE, "evaluation_byte_budget_exhausted")
        else:
            budget -= cost
            outcome = _check(declaration, checker, context)
        checks_ns += perf_counter_ns() - check_start
        observed[declaration["id"]] = CheckResult(
            declaration["id"], declaration["type"], checker.version, declaration["mandatory"],
            outcome.status, outcome.code,
        )
    results.extend(observed[declaration["id"]] for declaration, _ in compiled)
    verdict = _verdict(results)
    environment = _environment()
    finished_at = _timestamp()
    return Result(
        uuid4().hex, contract, verdict, tuple(results), before, after, changed_paths, missing_paths,
        tuple(issues), environment, started_at, finished_at,
        prior_work_ns + perf_counter_ns() - started_ns, checks_ns, observer, provenance_details,
    )


def _prepare(contract, checkers):
    if not isinstance(contract, Contract):
        raise VerifyAnythingError("expected a Contract")
    declarations = contract.to_dict()
    compiled = compile_checks(declarations["checks"], checkers)
    return compiled, snapshot_limits(declarations)


def verify(
    contract: Contract, *, before: str | Path, after: str | Path,
    checkers: Mapping[str, Checker] | None = None,
) -> Result:
    """Validate first, then independently observe two quiescent directory trees."""
    started_at = _timestamp()
    started_ns = perf_counter_ns()
    compiled, limits = _prepare(contract, checkers)
    issues = []
    initial = _observe(before, limits, "before", issues)
    final = _observe(after, limits, "after", issues)
    return _evaluate(contract, compiled, initial, final, issues, started_at, started_ns)


def verify_candidate(
    contract: Contract, *, before: str | Path, candidate: "DockerCandidate",
    checkers: Mapping[str, Checker] | None = None,
) -> Result:
    """Run an explicitly configured local candidate, then verify its captured state."""
    from .runner import observe_candidate

    started_at = _timestamp()
    started_ns = perf_counter_ns()
    compiled, limits = _prepare(contract, checkers)
    observed = observe_candidate(Path(before), candidate=candidate, limits=limits)
    issues = [
        f"{name}_observation_incomplete"
        for name in ("before", "after") if getattr(observed, name) is None
    ]
    return _evaluate(
        contract, compiled, observed.before, observed.after, issues, started_at, started_ns,
        observer="docker-candidate/v1", provenance_details=observed.provenance,
    )


class VerificationSession:
    """Observe the same staged directory before and after an externally managed operation."""

    def __init__(
        self, contract: Contract, *, directory: str | Path,
        checkers: Mapping[str, Checker] | None = None,
    ):
        self._started_at = _timestamp()
        started_ns = perf_counter_ns()
        self._contract = contract
        self._compiled, self._limits = _prepare(contract, checkers)
        self._directory = Path(directory).absolute()
        self._issues = []
        self._finished = False
        self._lock = Lock()
        self._unpin = None
        self._before = None
        try:
            if not hasattr(os, "O_NOFOLLOW") or os.open not in os.supports_dir_fd:
                raise OSError("descriptor-relative observation is unavailable")
            descriptor = os.open(self._directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
            self._unpin = finalize(self, os.close, descriptor)
            info = os.fstat(descriptor)
            observed = _observe(self._directory, self._limits, "before", self._issues)
            if observed is not None and observed.root_identity == (info.st_dev, info.st_ino):
                self._before = observed
        except OSError:
            pass
        if self._before is None:
            self._issues = ["before_observation_incomplete"]
            if self._unpin is not None:
                self._unpin()
        self._before_finished = _timestamp()
        self._prior_work_ns = perf_counter_ns() - started_ns

    @property
    def ready(self) -> bool:
        """Whether a complete initial snapshot was captured."""
        return self._before is not None

    def finish(self) -> Result:
        """Observe the final state and issue the only result for this session."""
        with self._lock:
            if self._finished:
                raise VerifyAnythingError("verification session was already finished")
            self._finished = True
            started_ns = perf_counter_ns()
            after_started = _timestamp()
            try:
                after = _observe(self._directory, self._limits, "after", self._issues)
                if (
                    self._before is not None and after is not None
                    and self._before.root_identity != after.root_identity
                ):
                    after = None
                    self._issues.append("after_observation_incomplete")
            finally:
                if self._unpin is not None:
                    self._unpin()
        return _evaluate(
            self._contract, self._compiled, self._before, after, self._issues, self._started_at,
            started_ns, prior_work_ns=self._prior_work_ns, observer="local-directory-session/v1",
            provenance_details=(
                ("before_observation_finished_at", self._before_finished),
                ("after_observation_started_at", after_started),
            ),
        )

    def close(self) -> None:
        """Abandon the session and release its workspace descriptor."""
        with self._lock:
            self._finished = True
            if self._unpin is not None:
                self._unpin()

    def __enter__(self) -> "VerificationSession":
        return self

    def __exit__(self, exc_type, exc_value, traceback) -> None:
        self.close()


def _replay(contract, before, after, checkers, run_id):
    started_at = _timestamp()
    started_ns = perf_counter_ns()
    compiled = compile_checks(contract.to_dict()["checks"], checkers)
    issues = [
        f"{name}_observation_incomplete"
        for name, snapshot in (("before", before), ("after", after)) if snapshot is None
    ]
    return _evaluate(
        contract, compiled, before, after, issues, started_at, started_ns,
        observer="evidence-replay/v1", provenance_details=(("source_run_id", run_id),),
    )
