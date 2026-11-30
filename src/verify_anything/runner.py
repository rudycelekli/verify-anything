"""Opt-in outcome observation for a candidate in a local Docker sandbox."""

from dataclasses import dataclass
from io import BytesIO
from pathlib import Path
from selectors import DefaultSelector, EVENT_READ
import os
import re
import subprocess
import tarfile
from tempfile import TemporaryDirectory
from time import monotonic
from typing import Mapping
from uuid import uuid4

from .common import VerifyAnythingError, canonical_json, read_json, relative_path, sha256
from .snapshot import Entry, ObservationError, Snapshot, capture


_PROTOCOL = "docker-candidate/v1"
_CONTROL_SECONDS = 8
_COPY_SECONDS = 10
_SCRATCH_INODES = 4_096
_MIN_SCRATCH_BYTES = 1_048_576
_MAX_SCRATCH_BYTES = 33_554_432
_MEMORY_BYTES = 134_217_728
_RUNTIME_QUERY = (
    "[{{json .OSType}},{{json .MemoryLimit}},{{json .SwapLimit}},"
    "{{json .CPUCfsQuota}},{{json .PidsLimit}},{{json .SecurityOptions}}]"
)


@dataclass(frozen=True, slots=True)
class DockerCandidate:
    """Reviewer-owned executable, image and bounds for one local candidate run."""

    image: str
    docker: Path
    socket: Path
    argv: tuple[str, ...]
    observer_image: str
    timeout_seconds: int = 15
    scratch_bytes: int = 8_388_608

    def __post_init__(self):
        if type(self.image) is not str or not re.fullmatch(r"sha256:[a-f0-9]{64}", self.image):
            raise VerifyAnythingError("candidate image must be an exact local Docker image ID")
        if type(self.observer_image) is not str or not re.fullmatch(r"sha256:[a-f0-9]{64}", self.observer_image):
            raise VerifyAnythingError("observer image must be an exact local Docker image ID")
        if type(self.argv) not in (tuple, list) or not 1 <= len(self.argv) <= 128:
            raise VerifyAnythingError("candidate argv must contain 1–128 arguments")
        argv = tuple(self.argv)
        if any(type(arg) is not str or "\0" in arg for arg in argv) or not argv[0].startswith("/"):
            raise VerifyAnythingError("candidate argv requires strings and an absolute executable path")
        if len(canonical_json(list(argv))) > 32_768:
            raise VerifyAnythingError("candidate argv exceeds the serialized length limit")
        if type(self.timeout_seconds) is not int or not 1 <= self.timeout_seconds <= 60:
            raise VerifyAnythingError("candidate timeout must be between 1 and 60 seconds")
        if type(self.scratch_bytes) is not int or not _MIN_SCRATCH_BYTES <= self.scratch_bytes <= _MAX_SCRATCH_BYTES:
            raise VerifyAnythingError("candidate scratch must be between 1 MiB and 32 MiB")
        try:
            docker, socket = Path(self.docker), Path(self.socket)
            if not docker.is_absolute() or not socket.is_absolute() or not socket.is_socket():
                raise VerifyAnythingError("configure an absolute Docker client and a local Unix socket")
        except (TypeError, OSError) as exc:
            raise VerifyAnythingError("invalid local Docker client or Unix socket") from exc
        object.__setattr__(self, "docker", docker)
        object.__setattr__(self, "socket", socket)
        object.__setattr__(self, "argv", argv)


@dataclass(frozen=True, slots=True)
class CandidateObservation:
    """Snapshots and factual execution provenance for an independent verifier."""

    before: Snapshot | None
    after: Snapshot | None
    issue: str | None
    provenance: tuple[tuple[str, str], ...]


class _CandidateFailure(Exception):
    """A controlled candidate failure with a stable public reason code."""


class _Docker:
    def __init__(self, candidate, config):
        config.mkdir(mode=0o700)
        self.prefix = [str(candidate.docker), "--config", str(config), "--host", f"unix://{candidate.socket}"]
        self.options = {
            "stdin": subprocess.DEVNULL, "stdout": subprocess.PIPE,
            "stderr": subprocess.DEVNULL, "env": {"PATH": "/usr/bin:/bin"},
        }

    def call(self, *args, timeout=_CONTROL_SECONDS):
        return subprocess.run(
            [*self.prefix, *args], check=True, timeout=timeout, **self.options,
        ).stdout.strip()

    def read(self, *args, budget, deadline):
        with subprocess.Popen([*self.prefix, *args], **self.options) as process:
            try:
                result = bytearray()
                with DefaultSelector() as selector:
                    selector.register(process.stdout, EVENT_READ)
                    while selector.select(_remaining(deadline)):
                        chunk = os.read(process.stdout.fileno(), min(65_536, budget - len(result) + 1))
                        if not chunk:
                            break
                        result.extend(chunk)
                        if len(result) > budget:
                            raise _CandidateFailure("candidate_output_incomplete")
                    else:
                        raise _CandidateFailure("candidate_output_incomplete")
                if process.wait(timeout=_remaining(deadline)) != 0:
                    raise _CandidateFailure("candidate_output_incomplete")
                return result
            finally:
                if process.poll() is None:
                    process.kill()


def _remaining(deadline):
    remaining = deadline - monotonic()
    if remaining <= 0:
        raise subprocess.TimeoutExpired("Docker candidate operation", 0)
    return remaining


def _check_runtime(docker):
    capability = read_json(docker.call("info", "--format", _RUNTIME_QUERY))
    if (
        not isinstance(capability, list) or len(capability) != 6
        or capability[0] != "linux" or any(item is not True for item in capability[1:5])
        or not isinstance(capability[5], list)
        or not any(isinstance(item, str) and item.startswith("name=seccomp") for item in capability[5])
    ):
        raise _CandidateFailure("candidate_runtime_unsupported")


def _image_environment(docker, image):
    settings = read_json(docker.call("image", "inspect", "--format", "{{json .Config}}", image))
    if not isinstance(settings, dict) or settings.get("Volumes"):
        raise _CandidateFailure("candidate_image_unsupported")
    environment = settings.get("Env")
    if environment is None:
        environment = []
    if not isinstance(environment, list) or len(environment) > 64:
        raise _CandidateFailure("candidate_image_unsupported")
    names = set()
    for variable in environment:
        name = variable.partition("=")[0] if isinstance(variable, str) else ""
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]{0,127}", name):
            raise _CandidateFailure("candidate_image_unsupported")
        names.add(name)
    values = dict.fromkeys(sorted(names), "")
    values.update({"PATH": "/usr/local/bin:/usr/bin:/bin", "HOME": "/nonexistent", "TMPDIR": "/out"})
    return [item for key, value in values.items() for item in ("--env", f"{key}={value}")]


def _holder_mount(docker, holder, volume):
    config = read_json(docker.call(
        "inspect", "--format", "[{{json .State}},{{json .Mounts}}]", holder,
    ))
    if not isinstance(config, list) or len(config) != 2:
        raise _CandidateFailure("candidate_output_incomplete")
    state, mounts = config
    if not isinstance(state, dict) or not isinstance(mounts, list):
        raise _CandidateFailure("candidate_output_incomplete")
    if state.get("Running") is not True or state.get("Status") != "running" or not any(
        isinstance(mount, dict) and mount.get("Type") == "volume" and mount.get("Name") == volume
        and mount.get("Destination") == "/out" and mount.get("RW") is False
        and mount.get("Driver") == "local" for mount in mounts
    ):
        raise _CandidateFailure("candidate_output_incomplete")
    mountinfo = docker.call("exec", holder, "/bin/cat", "/proc/self/mountinfo")
    for line in mountinfo.splitlines():
        identity, separator, filesystem = line.partition(b" - ")
        fields = identity.split()
        if len(fields) >= 6 and fields[4] == b"/out":
            if b"ro" in fields[5].split(b",") and separator and filesystem.startswith(b"tmpfs "):
                return fields[0], fields[2]
    raise _CandidateFailure("candidate_output_incomplete")


def _stage_before(snapshot, directory):
    directory.mkdir(mode=0o755)
    directory.chmod(0o755)
    for name, entry in sorted(snapshot.entries.items()):
        path = directory / name
        if entry.data is None:
            path.mkdir(mode=0o700)
        else:
            path.write_bytes(entry.data)
            path.chmod(entry.mode)
    for name, entry in sorted(snapshot.entries.items(), reverse=True):
        if entry.data is None:
            (directory / name).chmod(entry.mode)


def _inventory_paths(payload, max_entries):
    if not payload:
        return set()
    if payload[-1] != 0:
        raise _CandidateFailure("candidate_output_incomplete")
    paths = set()
    for record in payload[:-1].split(b"\0"):
        if record == b"/out":
            path = ""
        elif record.startswith(b"/out/"):
            path = relative_path(record[5:].decode("utf-8"))
        else:
            raise _CandidateFailure("candidate_output_incomplete")
        if path in paths or path.count("/") >= 64 or len(paths) >= max_entries:
            raise _CandidateFailure("candidate_output_incomplete")
        paths.add(path)
    return paths


def _output_inventory(docker, holder, max_entries, deadline):
    # Four UTF-8 bytes per allowed path character, the mount prefix and a NUL.
    budget = max_entries * (4 * 1024 + len("/out/") + 1)
    find = ("exec", holder, "/usr/bin/find", "/out")
    all_paths = _inventory_paths(docker.read(*find, "-print0", budget=budget, deadline=deadline), max_entries)
    files = _inventory_paths(docker.read(*find, "-type", "f", "-print0", budget=budget, deadline=deadline), max_entries)
    directories = _inventory_paths(
        docker.read(*find, "-type", "d", "-print0", budget=budget, deadline=deadline), max_entries,
    )
    if "" not in directories or files & directories or (files | directories) != all_paths:
        raise _CandidateFailure("candidate_output_incomplete")
    return dict.fromkeys(files, False) | dict.fromkeys(directories - {""}, True)


def _snapshot_archive(payload, limits):
    entries = {}
    seen_root = False
    used_bytes = 0
    with tarfile.open(fileobj=BytesIO(payload), mode="r:") as archive:
        for member in archive:
            name = member.name.removeprefix("./")
            if name in ("", ".") and member.isdir() and not seen_root and not member.size:
                seen_root = True
                continue
            path = relative_path(name)
            if not seen_root or path in entries or len(entries) >= limits["max_files"] or path.count("/") >= 64:
                raise _CandidateFailure("candidate_output_incomplete")
            if member.isdir() and not member.size:
                entries[path] = Entry(member.mode & 0o7777, None)
                continue
            if (
                member.type not in (tarfile.REGTYPE, tarfile.AREGTYPE) or member.sparse is not None
                or not 0 <= member.size <= limits["max_file_bytes"]
                or used_bytes + member.size > limits["max_total_bytes"]
            ):
                raise _CandidateFailure("candidate_output_incomplete")
            with archive.extractfile(member) as artifact:
                content = artifact.read()
            if len(content) != member.size:
                raise _CandidateFailure("candidate_output_incomplete")
            used_bytes += len(content)
            entries[path] = Entry(member.mode & 0o7777, content)
        if not seen_root or len(payload) - archive.offset < 1_024 or any(memoryview(payload)[archive.offset:]):
            raise _CandidateFailure("candidate_output_incomplete")
    for path in entries:
        if "/" in path:
            parent = entries.get(path.rsplit("/", 1)[0])
            if parent is None or parent.data is not None:
                raise _CandidateFailure("candidate_output_incomplete")
    snapshot = Snapshot(entries)
    canonical_json(snapshot.manifest())
    return snapshot


def _container_options(label, environment):
    return [
        "--pull=never", "--network=none", "--read-only", "--cap-drop=ALL",
        "--security-opt=no-new-privileges", "--ipc=none", "--pids-limit=32",
        f"--memory={_MEMORY_BYTES}", f"--memory-swap={_MEMORY_BYTES}", "--cpus=0.5",
        "--ulimit=nofile=64:64", "--ulimit=core=0:0", "--log-driver=none",
        "--user=65534:65534", "--hostname=verify-anything", "--no-healthcheck", "--label", label,
        *environment,
    ]


def _execute(docker, snapshot, candidate, limits, root):
    if any(char in str(root) for char in (",", '"', "\r", "\n")):
        return None, "candidate_runtime_unsupported"
    name = f"verify-anything-candidate-{uuid4().hex}"
    holder, execution = f"{name}-holder", f"{name}-exec"
    label = f"verify-anything.runner={name}"
    before = root / "before"
    cleanup = []
    result, issue = None, None
    try:
        _check_runtime(docker)
        environment = _image_environment(docker, candidate.image)
        observer_environment = (
            environment if candidate.observer_image == candidate.image
            else _image_environment(docker, candidate.observer_image)
        )
        _stage_before(snapshot, before)
        options = _container_options(label, environment)
        mount = f"type=volume,source={name},target=/out,volume-nocopy"
        tmpfs = (
            f"uid=65534,gid=65534,mode=0700,size={candidate.scratch_bytes},"
            f"nr_inodes={_SCRATCH_INODES},nodev,nosuid,noexec"
        )
        cleanup.append(("volume", "rm", name))
        docker.call("volume", "create", "--driver=local", "--label", label,
                    "--opt=type=tmpfs", "--opt=device=tmpfs", f"--opt=o={tmpfs}", name)
        cleanup.append(("rm", "--force", holder))
        docker.call("create", *_container_options(label, observer_environment), "--name", holder,
                    "--mount", f"{mount},readonly", "--entrypoint", "/bin/sleep",
                    candidate.observer_image, "180")
        docker.call("start", holder)
        mount_identity = _holder_mount(docker, holder, name)
        cleanup.append(("rm", "--force", execution))
        docker.call(
            "create", *options, "--name", execution, "--mount", mount,
            "--mount", f"type=bind,source={before},target=/before,readonly",
            "--workdir", "/out", "--entrypoint", candidate.argv[0], candidate.image, *candidate.argv[1:],
        )
        deadline = monotonic() + candidate.timeout_seconds
        try:
            docker.call("start", execution, timeout=_remaining(deadline))
            exit_code = docker.call("wait", execution, timeout=_remaining(deadline))
        except subprocess.TimeoutExpired as exc:
            raise _CandidateFailure("candidate_timeout") from exc
        state = read_json(docker.call("inspect", "--format", "{{json .State}}", execution))
        if (
            not isinstance(state, dict) or state.get("Status") != "exited" or state.get("Running") is not False
            or state.get("OOMKilled") is not False or state.get("Error") != ""
            or type(state.get("ExitCode")) is not int or str(state["ExitCode"]).encode("ascii") != exit_code
        ):
            raise _CandidateFailure("candidate_execution_incomplete")
        if state["ExitCode"] != 0:
            raise _CandidateFailure("candidate_exit_nonzero")
        logical_limit = min(candidate.scratch_bytes, limits["max_total_bytes"])
        output_limits = {**limits, "max_total_bytes": logical_limit}
        budget = logical_limit
        budget += (min(_SCRATCH_INODES, limits["max_files"]) + 1) * 4_096 + 20_480
        try:
            if _holder_mount(docker, holder, name) != mount_identity:
                raise _CandidateFailure("candidate_output_incomplete")
            capture_deadline = monotonic() + _COPY_SECONDS
            max_entries = min(_SCRATCH_INODES, limits["max_files"]) + 1
            inventory = _output_inventory(docker, holder, max_entries, capture_deadline)
            payload = docker.read("cp", f"{holder}:/out/.", "-", budget=budget, deadline=capture_deadline)
            if _holder_mount(docker, holder, name) != mount_identity:
                raise _CandidateFailure("candidate_output_incomplete")
            result = _snapshot_archive(payload, output_limits)
            if inventory != {path: entry.data is None for path, entry in result.entries.items()}:
                raise _CandidateFailure("candidate_output_incomplete")
        except (OSError, subprocess.SubprocessError, tarfile.TarError, VerifyAnythingError, ValueError) as exc:
            raise _CandidateFailure("candidate_output_incomplete") from exc
    except _CandidateFailure as exc:
        issue = str(exc)
    except (OSError, subprocess.SubprocessError, VerifyAnythingError):
        issue = "candidate_runtime_unavailable"
    finally:
        for command in reversed(cleanup):
            try:
                docker.call(*command)
            except (OSError, subprocess.SubprocessError):
                issue = "candidate_cleanup_unconfirmed"
    return (result if issue is None else None), issue


def observe_candidate(
    before: Path, *, candidate: DockerCandidate, limits: Mapping[str, int],
) -> CandidateObservation:
    """Capture initial state, run the explicit candidate and capture its settled output."""
    if not isinstance(candidate, DockerCandidate):
        raise VerifyAnythingError("expected a DockerCandidate")
    argv_digest = sha256(canonical_json(list(candidate.argv)))
    config_digest = sha256(canonical_json({
        "protocol": _PROTOCOL, "image": candidate.image, "observer_image": candidate.observer_image,
        "argv_sha256": argv_digest, "inventory": "find-null-typed/v1", "scratch_inodes": _SCRATCH_INODES,
        "timeout_seconds": candidate.timeout_seconds, "scratch_bytes": candidate.scratch_bytes,
    }))
    try:
        initial = capture(Path(before), limits)
    except ObservationError:
        initial = None
    final, issue = None, "before_observation_incomplete"
    if initial is not None:
        try:
            with TemporaryDirectory(prefix="verify-anything-candidate-") as temporary:
                root = Path(temporary).resolve()
                final, issue = _execute(_Docker(candidate, root / "client-config"), initial, candidate, limits, root)
        except OSError:
            final, issue = None, "candidate_runtime_unavailable"
    return CandidateObservation(initial, final, issue, (
        ("candidate_argv_sha256", argv_digest),
        ("candidate_config_sha256", config_digest),
        ("candidate_image", candidate.image),
        ("candidate_observer_image", candidate.observer_image),
        ("candidate_status", issue or "completed"),
    ))
