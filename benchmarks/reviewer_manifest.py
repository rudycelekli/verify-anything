"""Private manifest format, input binding and known-development overlap checks."""

from collections import defaultdict
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from importlib.metadata import PackageNotFoundError, distribution
from io import BytesIO
from itertools import chain
import os
from pathlib import Path, PurePosixPath
import stat
from tempfile import TemporaryDirectory
from zipfile import BadZipFile, ZipFile

import verify_anything
from verify_anything import Contract, VerifyAnythingError, __version__
from verify_anything.common import digest, fields, read_json, relative_path, sha256, token
from verify_anything.contract import MAX_CONTRACT_BYTES, snapshot_limits
from verify_anything.snapshot import Entry, Snapshot, capture

from .corpus import generate_cases
from .evaluator_audit import interventions
from .json_pointer_relations import fixture_files, fixtures as pointer_fixtures
from .reviewer_handoff_cases import LEGACY_BEFORE, LEGACY_FIXTURES, handoff_panels
from .run import canonical
from .workflow_run import parent_directories
from .workflows import workflows


SCHEMA = 1
CLASSES = ("synthetic-validation", "reviewer-held")
LABELS = ("ACCEPTED", "REJECTED", "INCONCLUSIVE")
FAMILIES = ("software", "data", "filesystem")
RISKS = ("low", "medium", "high", "critical")
IDENTIFIERS = ("suite_id", "suite_version", "reviewer")
RATE_GATES = (
    "maximum_false_acceptance", "maximum_false_rejection", "minimum_conclusive_coverage",
    "minimum_valid_acceptance_recall", "minimum_unverifiable_abstention",
)
COUNT_GATES = (
    "minimum_known_invalid", "minimum_known_valid", "minimum_unverifiable", "minimum_critical_invalid",
)
UPPER_GATE = "maximum_false_acceptance_upper95"
CUSTOM_PROFILE = "custom"
MVP_LIMITS = {
    "maximum_false_acceptance": ("<=", 0.02),
    "maximum_false_rejection": ("<=", 0.10),
    "minimum_conclusive_coverage": (">=", 0.85),
    "minimum_valid_acceptance_recall": (">=", 0.85),
    "minimum_unverifiable_abstention": (">=", 0.95),
}
ACCEPTANCE_PROFILES = {
    "mvp": MVP_LIMITS,
    "research-v1": MVP_LIMITS | {
        "maximum_false_acceptance": ("<=", 0.01),
        UPPER_GATE: ("<=", 0.02),
        "minimum_known_invalid": (">=", 300),
        "minimum_known_valid": (">=", 300),
    },
    CUSTOM_PROFILE: {},
}
MANIFEST_FIELDS = (
    "schema_version", *IDENTIFIERS, "classification", "independence", "thresholds", "cases",
)
CASE_FIELDS = ("id", "group", "family", "risk", "expected", "contract", "before", "after")
REFERENCES = ("contract", "before", "after")
MAX_PRIVATE_DOCUMENT_BYTES = 32 * 1024 * 1024


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")


def parse_utc(value):
    if type(value) is not str:
        raise ValueError("expected a UTC timestamp")
    instant = datetime.fromisoformat(value)
    if instant.utcoffset() != timedelta(0):
        raise ValueError("expected a UTC timestamp")
    return instant


def require(condition, message: str) -> None:
    if not condition:
        raise VerifyAnythingError(message)


def private_root(path: str | Path) -> Path:
    root = Path(path).resolve(strict=True)
    metadata = root.stat()
    require(
        stat.S_ISDIR(metadata.st_mode) and metadata.st_uid == os.getuid()
        and not (metadata.st_mode & 0o077),
        "review root must be a directory owned by the invoking user with private permissions",
    )
    return root


def require_untracked_root(root: Path) -> None:
    repo = Path(__file__).resolve().parents[1]
    require(not root.is_relative_to(repo), "reviewer-held root must be outside this source checkout")
    require(
        not any((path / ".git").exists() for path in (root, *root.parents)),
        "reviewer-held root must be outside Git worktrees",
    )


def private_path(root: Path, name: str, *, input_path: bool = False) -> Path:
    path = relative_path(name)
    components = path.split("/")
    if input_path:
        require(components[0] == "inputs" and len(components) > 1, "case references must be below inputs/")
    else:
        require(components[0] != "inputs", "review documents and evidence must be separate from inputs/")
    current = root
    for part in components:
        current /= part
        require(not current.is_symlink(), "review paths must not contain symbolic links")
    return current


def read_bytes(path: Path, maximum: int = MAX_PRIVATE_DOCUMENT_BYTES, *, single_link: bool = True) -> bytes:
    flags = os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW
    with os.fdopen(os.open(path, flags), "rb") as handle:
        metadata = os.fstat(handle.fileno())
        require(
            stat.S_ISREG(metadata.st_mode) and (not single_link or metadata.st_nlink == 1) and metadata.st_size <= maximum,
            "review resource must be a bounded regular file" + (" with a single link" if single_link else ""),
        )
        data = handle.read(maximum + 1)
        finished = os.fstat(handle.fileno())
        require(
            len(data) == metadata.st_size and metadata.st_mtime_ns == finished.st_mtime_ns
            and metadata.st_ctime_ns == finished.st_ctime_ns and metadata.st_size == finished.st_size,
            "review resource changed while reading",
        )
    return data


def write_bytes(path: Path, data: bytes):
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW
    with os.fdopen(os.open(path, flags, 0o600), "wb") as handle:
        handle.write(data)
        handle.flush()
        os.fsync(handle.fileno())


def write_document(path: Path, document: dict) -> str:
    data = canonical(document)
    write_bytes(path, data)
    return sha256(data)


def reviewer_kit_sha256() -> str:
    """Fingerprint the checkout's benchmark Python sources, apart from test modules."""
    sources = Path(__file__).resolve().parent
    inventory = [
        (path.name, sha256(read_bytes(path, single_link=False)))
        for path in sorted(sources.glob("*.py"))
        if not path.name.startswith("test_")
    ]
    return sha256(canonical(inventory))


def replace_document(path: Path, document: dict):
    with TemporaryDirectory(prefix=".record-write-", dir=path.parent) as temporary:
        staged = Path(temporary) / "record.json"
        write_document(staged, document)
        os.replace(staged, path)
    sync_directory(path.parent)


def sync_directory(path: Path):
    directory = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(directory)
    finally:
        os.close(directory)


def _thresholds(value, profile) -> None:
    fields(value, (*RATE_GATES, *COUNT_GATES, UPPER_GATE))
    for name in (*RATE_GATES, UPPER_GATE):
        threshold = value[name]
        if name == UPPER_GATE and threshold is None:
            continue
        require(type(threshold) in (int, float) and 0 <= threshold <= 1, f"invalid threshold {name}")
    for name in COUNT_GATES:
        require(type(value[name]) is int and value[name] > 0, f"invalid threshold {name}")
    for name, (comparison, limit) in ACCEPTANCE_PROFILES[profile].items():
        configured = value[name]
        require(configured is not None and (configured <= limit if comparison == "<=" else configured >= limit),
                f"{profile} requires {name} {comparison} {limit}")


def verify_installed_wheel(root: Path, pin: dict) -> None:
    """Check the approved archive and compare its payload with the imported installation."""
    path = private_path(root, pin["path"])
    payload = read_bytes(path)
    require(sha256(payload) == pin["sha256"], "review wheel SHA-256 differs from its pin")
    metadata_prefix = f"verify_anything-{__version__}.dist-info/"
    package_prefix = "verify_anything/"
    record = metadata_prefix + "RECORD"
    try:
        installed = distribution("verify-anything")
        package = Path(installed.locate_file("verify_anything"))
        require(
            installed.version == __version__
            and Path(verify_anything.__file__).resolve() == (package / "__init__.py").resolve(),
            "review runtime must import the installed verify-anything distribution",
        )
        with ZipFile(BytesIO(payload)) as wheel:
            members = {relative_path(item.filename): item for item in wheel.infolist()}
            require(len(members) == len(wheel.infolist()), "review wheel contains duplicate members")
            require(
                {package_prefix + "__init__.py", metadata_prefix + "METADATA", record} <= members.keys(),
                "review wheel lacks the expected package and version metadata",
            )
            expected_package = {name for name in members if name.startswith(package_prefix)}
            installed_package = {
                f"{package_prefix}{item.relative_to(package).as_posix()}"
                for item in package.rglob("*")
                if (item.is_file() or item.is_symlink()) and "__pycache__" not in item.relative_to(package).parts
            }
            require(installed_package == expected_package, "installed verifier file set differs from the pinned wheel")
            for name, member in members.items():
                require(name.startswith((package_prefix, metadata_prefix)), "unexpected review wheel member")
                if name != record:  # Installation updates RECORD with installer-generated files.
                    actual = read_bytes(Path(installed.locate_file(name)), single_link=False)
                    require(len(actual) == member.file_size and actual == wheel.read(member),
                            f"installed verifier file differs from the pinned wheel: {name}")
    except (BadZipFile, PackageNotFoundError, OSError, RuntimeError) as exc:
        raise VerifyAnythingError("review wheel or installed verifier could not be read") from exc


def _path_name(case: dict, reference: str, *, frozen: bool) -> str:
    value = case[reference]
    if frozen:
        required = (
            ("path", "sha256", "raw_sha256", "rules_sha256")
            if reference == "contract" else ("path", "sha256")
        )
        fields(value, required)
        require(bool(digest(value["sha256"])), "invalid case digest")
        if reference == "contract":
            require(bool(digest(value["rules_sha256"])), "invalid contract rules digest")
            require(bool(digest(value["raw_sha256"])), "invalid raw contract digest")
        value = value["path"]
    value = relative_path(value)
    require(value.startswith("inputs/"), "case references must be below inputs/")
    return value


def _validate(raw: dict, *, frozen: bool) -> None:
    fields(raw, (*MANIFEST_FIELDS, "engine_version", "frozen_at") if frozen else MANIFEST_FIELDS,
           ("wheel", "acceptance_profile", "reviewer_kit_sha256") if frozen else ("wheel", "acceptance_profile"))
    require(type(raw["schema_version"]) is int and raw["schema_version"] == SCHEMA, "unsupported review schema")
    require(all(token(raw[name]) for name in IDENTIFIERS), "invalid suite or reviewer identity")
    require(raw["classification"] in CLASSES, "invalid review classification")
    require(raw["classification"] != "reviewer-held" or "wheel" in raw,
            "reviewer-held suites require an exact wheel pin")
    if "wheel" in raw:
        pin = raw["wheel"]
        fields(pin, ("path", "sha256"))
        require(relative_path(pin["path"]).endswith(".whl") and digest(pin["sha256"]), "invalid review wheel pin")
    require(raw["independence"] in ("clustered", "independent-cases"), "invalid independence declaration")
    profile = raw.get("acceptance_profile", CUSTOM_PROFILE)
    require(type(profile) is str and profile in ACCEPTANCE_PROFILES, "unsupported acceptance profile")
    _thresholds(raw["thresholds"], profile)
    if frozen:
        require("reviewer_kit_sha256" not in raw or digest(raw["reviewer_kit_sha256"]), "invalid reviewer kit SHA-256")
        require(raw["engine_version"] == __version__, "review manifest engine version differs from runtime")
        timestamp = raw["frozen_at"]
        require(type(timestamp) is str, "invalid freeze timestamp")
        instant = datetime.fromisoformat(timestamp)
        require(
            instant.tzinfo is not None and instant.utcoffset().total_seconds() == 0,
            "invalid UTC freeze timestamp",
        )
    cases = raw["cases"]
    require(type(cases) is list and bool(cases), "review manifest requires at least one case")
    identifiers = set()
    pin_sets = set()
    for case in cases:
        fields(case, CASE_FIELDS)
        require(token(case["id"]) and token(case["group"]), "invalid case ID or group")
        require(case["id"] not in identifiers, "duplicate case ID")
        identifiers.add(case["id"])
        require(case["family"] in FAMILIES and case["risk"] in RISKS, "invalid case family or risk")
        require(case["expected"] in LABELS, "invalid expected label")
        paths = [_path_name(case, name, frozen=frozen) for name in REFERENCES]
        require(len(set(paths)) == len(paths), "case references must use distinct paths")
        if frozen:
            pins = (case["contract"]["rules_sha256"], case["before"]["sha256"], case["after"]["sha256"])
            require(pins not in pin_sets, "duplicate contract and snapshot combination")
            pin_sets.add(pins)


def rules_sha256(declaration: dict) -> str:
    # Catch public contract reuse even when its public identifier or version was renamed.
    return sha256(canonical({key: value for key, value in declaration.items() if key not in ("id", "version")}))


def case_group_conflicts(cases):
    groups_by_input = defaultdict(set)
    for case in cases:
        rule = ("contract_rules", case["contract"]["rules_sha256"])
        snapshots = ("snapshot_pair", case["before"]["sha256"], case["after"]["sha256"])
        for identity in (rule, snapshots):
            groups_by_input[identity].add(case["group"])
    return [
        {"dimension": dimension, "input_digests": list(pins), "groups": sorted(groups)}
        for (dimension, *pins), groups in sorted(groups_by_input.items())
        if len(groups) > 1
    ]


def paired_inputs(first, second):
    return (
        first["group"] == second["group"]
        and first["contract"]["rules_sha256"] == second["contract"]["rules_sha256"]
        and first["before"]["sha256"] == second["before"]["sha256"]
        and first["after"]["sha256"] != second["after"]["sha256"]
    )


def _generated_snapshot(files: dict, directories: tuple[str, ...]) -> str:
    directory_names = set(directories)
    for name in files:
        directory_names.update(str(parent) for parent in PurePosixPath(name).parents if str(parent) != ".")
    observed = {name: Entry(0o755, None) for name in directory_names}
    observed.update({name: Entry(0o644, content) for name, content in files.items()})
    return Snapshot(observed).sha256


@lru_cache(maxsize=1)
def development_sources() -> tuple[set[str], set[str], set[tuple[str, str]]]:
    ids, rules, snapshots = set(), set(), set()
    generated = generate_cases()
    audit_cases = (case for intervention in interventions(generated) for case in intervention.cases)
    for case in chain(generated, audit_cases):
        ids.update((case.id, case.template, case.contract["id"]))
        rules.add(rules_sha256(case.contract))
        snapshots.add(tuple(_generated_snapshot(files, case.directories) for files in (case.before, case.after)))
    handoff_cases, _, _ = handoff_panels()
    for case in handoff_cases:
        ids.update((case.id, case.contract["id"]))
        rules.add(rules_sha256(case.contract))
        snapshots.add((_generated_snapshot(case.before, ()), _generated_snapshot(case.after, ())))
    for contract_id, rule, after in LEGACY_FIXTURES:
        ids.add(contract_id)
        rules.add(rule)
        snapshots.add((LEGACY_BEFORE, after))
    for workflow in workflows():
        ids.add(workflow.id)
        rules.add(rules_sha256(workflow.contract()))
        directories = parent_directories(workflow)
        before = _generated_snapshot(workflow.before, directories)
        for variant in workflow.variants:
            ids.add(f"{workflow.id}/{variant.id}")
            snapshots.add((before, _generated_snapshot(variant.after, directories)))
    empty = _generated_snapshot({}, ())
    for contract, variants in pointer_fixtures():
        ids.add(contract["id"])
        rules.add(rules_sha256(contract))
        for name, payload, proof, _ in variants:
            ids.add(f"{contract['id']}/{name}")
            snapshots.add((empty, _generated_snapshot(fixture_files(payload, proof), ())))
    return ids, rules, snapshots


def exclude_development(case: dict, contract: Contract) -> None:
    ids, rules, snapshots = development_sources()
    require(
        case["id"] not in ids and case["group"] not in ids and contract.to_dict()["id"] not in ids
        and case["contract"]["rules_sha256"] not in rules
        and (case["before"]["sha256"], case["after"]["sha256"]) not in snapshots,
        "reviewer-held cases must exclude known public development inputs and rules",
    )


def bind_case(root: Path, case: dict, *, frozen: bool) -> tuple[Contract, dict, dict]:
    path_names = {name: _path_name(case, name, frozen=frozen) for name in REFERENCES}
    paths = {name: private_path(root, path, input_path=True) for name, path in path_names.items()}
    raw_contract = read_bytes(paths["contract"], MAX_CONTRACT_BYTES)
    contract = Contract.from_dict(read_json(raw_contract))
    contract.validate()  # Built-ins only.
    declaration = contract.to_dict()
    require(
        (case["family"], case["risk"]) == (declaration["family"], declaration["risk"]),
        "case family or risk differs from its contract",
    )
    limits = snapshot_limits(declaration)
    bound = {
        "contract": {
            "path": path_names["contract"], "sha256": contract.sha256,
            "raw_sha256": sha256(raw_contract), "rules_sha256": rules_sha256(declaration),
        },
        **{
            name: {"path": path_names[name], "sha256": capture(paths[name], limits).sha256}
            for name in ("before", "after")
        },
    }
    if frozen:
        require(all(case[name] == bound[name] for name in REFERENCES), "case input differs from frozen digest")
    return contract, paths, bound


def freeze(root: Path, draft: str, destination: str) -> str:
    raw = read_json(read_bytes(private_path(root, draft)))
    _validate(raw, frozen=False)
    protected = raw["classification"] == "reviewer-held"
    if protected:
        require_untracked_root(root)
    if "wheel" in raw:
        verify_installed_wheel(root, raw["wheel"])
    kit_sha = reviewer_kit_sha256()
    cases = []
    for case in raw["cases"]:
        contract, _, bound = bind_case(root, case, frozen=False)
        frozen = {**case, **bound}
        if protected:
            exclude_development(frozen, contract)
        cases.append(frozen)
    require(reviewer_kit_sha256() == kit_sha, "reviewer kit sources changed during freeze")
    manifest = {**raw, "cases": cases, "frozen_at": now(), "engine_version": __version__,
                "reviewer_kit_sha256": kit_sha}
    _validate(manifest, frozen=True)
    return write_document(private_path(root, destination), manifest)


def load_frozen(root: Path, manifest: str, expected_sha256: str) -> dict:
    require(bool(digest(expected_sha256)), "expected manifest SHA-256 must be provided")
    payload = read_bytes(private_path(root, manifest))
    require(sha256(payload) == expected_sha256, "frozen manifest digest mismatch")
    raw = read_json(payload)
    require(canonical(raw) == payload, "frozen manifest uses an unexpected encoding")
    _validate(raw, frozen=True)
    if "reviewer_kit_sha256" in raw:
        require(reviewer_kit_sha256() == raw["reviewer_kit_sha256"],
                "reviewer kit sources differ from the frozen manifest")
    if raw["classification"] == "reviewer-held":
        require_untracked_root(root)
    if "wheel" in raw:
        verify_installed_wheel(root, raw["wheel"])
    return raw
