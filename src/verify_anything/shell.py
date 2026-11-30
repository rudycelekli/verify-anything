"""Explicit verifier-owned shell checks in a local Docker container."""

from pathlib import Path
import re
import subprocess
from tempfile import TemporaryDirectory
from time import monotonic
from uuid import uuid4

from .checks import Checker, CheckOutcome, CheckStatus
from .common import VerifyAnythingError, canonical_json, fields, read_json, sha256

_MAX_SCRIPT_BYTES = 65_536


def _stage(snapshot, root):
    root.mkdir(mode=0o755)
    for name, entry in sorted(snapshot.entries.items()):
        path = root / name
        if entry.data is None:
            path.mkdir(mode=0o755)
        else:
            path.write_bytes(entry.data)
            path.chmod(0o555 if entry.mode & 0o111 else 0o444)


def docker_shell_checker(
    script: bytes, *, image: str, socket: Path, docker: Path, timeout_seconds: int = 15,
) -> Checker:
    """Register one fixed POSIX shell script and exact, locally available Docker image.

    The contract supplies no script, arguments, environment, mounts, or Docker options.
    Script exit codes 0 and 1 are conclusive. Other exits are inconclusive.
    """
    if type(script) is not bytes or not 1 <= len(script) <= _MAX_SCRIPT_BYTES or b"\0" in script:
        raise VerifyAnythingError("expected a nonempty text script of at most 65536 bytes")
    if type(image) is not str or re.fullmatch(r"sha256:[0-9a-f]{64}", image) is None:
        raise VerifyAnythingError("Docker image must be an exact local image ID")
    if type(timeout_seconds) is not int or not 1 <= timeout_seconds <= 60:
        raise VerifyAnythingError("shell timeout must be between 1 and 60 seconds")
    docker, socket = Path(docker), Path(socket)
    if not docker.is_absolute() or not socket.is_absolute() or not socket.is_socket():
        raise VerifyAnythingError("configure an absolute Docker client and a local Unix socket")
    version = sha256(canonical_json({
        "protocol": 1, "script_sha256": sha256(script), "image": image, "timeout": timeout_seconds,
    }))

    def validate(params):
        fields(params, ())

    def evaluate(context, params):
        with TemporaryDirectory(prefix="verify-anything-shell-") as temporary:
            root = Path(temporary).resolve()
            if any(char in str(root) for char in (",", '"', "\n", "\r")):
                return CheckOutcome(CheckStatus.INCONCLUSIVE, "invalid_mount_root")
            config = root / "client-config"
            config.mkdir()
            prefix = [str(docker), "--config", str(config), "--host", f"unix://{socket}"]

            def call(*args, timeout=5):
                return subprocess.run(
                    [*prefix, *args], timeout=timeout, check=True, env={"PATH": "/usr/bin:/bin"},
                    stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                ).stdout.strip()

            volumes = call("image", "inspect", "--format", "{{json .Config}}", image)
            if read_json(volumes).get("Volumes"):
                return CheckOutcome(CheckStatus.INCONCLUSIVE, "image_declares_volumes")
            _stage(context.before, root / "before")
            _stage(context.after, root / "after")
            (root / "check.sh").write_bytes(script)
            (root / "check.sh").chmod(0o444)
            name = f"verify-anything-{uuid4().hex}"
            mounts = []
            for source, destination in (("before", "/before"), ("after", "/after"), ("check.sh", "/check.sh")):
                mounts.extend(("--mount", f"type=bind,source={root / source},target={destination},readonly"))
            try:
                call(
                    "create", "--name", name, "--pull=never", "--network=none", "--read-only",
                    "--cap-drop=ALL", "--security-opt=no-new-privileges", "--ipc=none",
                    "--pids-limit=32", "--memory=64m", "--memory-swap=64m", "--cpus=0.5",
                    "--ulimit", "nofile=64:64", "--ulimit", "core=0:0", "--log-driver=none",
                    "--user=65534:65534", "--workdir=/", "--entrypoint=/bin/sh",
                    *mounts, image, "/check.sh", "/before", "/after",
                )
                deadline = monotonic() + timeout_seconds
                call("start", name, timeout=min(5, timeout_seconds))
                remaining = deadline - monotonic()
                if remaining <= 0:
                    raise subprocess.TimeoutExpired("Docker shell check", timeout_seconds)
                exit_code = call("wait", name, timeout=remaining)
                state = call("inspect", "--format", "{{.State.Status}} {{.State.OOMKilled}} {{json .State.Error}}", name)
                if state == b'exited false ""':
                    if exit_code == b"0":
                        outcome = CheckOutcome(CheckStatus.PASS, "script_passed")
                    elif exit_code == b"1":
                        outcome = CheckOutcome(CheckStatus.FAIL, "script_failed")
                    else:
                        outcome = CheckOutcome(CheckStatus.INCONCLUSIVE, "script_inconclusive")
                else:
                    outcome = CheckOutcome(CheckStatus.INCONCLUSIVE, "container_failure")
            except subprocess.TimeoutExpired:
                outcome = CheckOutcome(CheckStatus.INCONCLUSIVE, "script_timeout")
            except (OSError, subprocess.CalledProcessError):
                outcome = CheckOutcome(CheckStatus.INCONCLUSIVE, "container_unavailable")
            finally:
                try:
                    call("rm", "--force", name)
                except (OSError, subprocess.SubprocessError):
                    outcome = CheckOutcome(CheckStatus.INCONCLUSIVE, "container_cleanup_unconfirmed")
            return outcome

    return Checker(version, validate, evaluate)
