"""Measure first use of a pinned local or GitHub release wheel in fresh Python environments."""

import argparse
from dataclasses import dataclass, field
from datetime import datetime, timezone
from hashlib import sha256
import json
import math
import os
from pathlib import Path
import platform
import re
from shutil import copytree
from statistics import median
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import perf_counter_ns

PACKAGE = "verify-anything"
DIGEST = re.compile(r"[0-9a-f]{64}\Z")
MAX_WHEEL_BYTES = 128 * 1024 * 1024
MAX_PIP_LOG_BYTES = 1024 * 1024
PIP_DOWNLOAD_HOST = r"github\.com|(?:[a-z0-9-]+\.)+githubusercontent\.com"
PIP_HTTP_GET = re.compile(
    rf'(?<!\S)https://({PIP_DOWNLOAD_HOST})(?::443)? '
    r'"GET [^"\r\n]* HTTP/\d(?:\.\d)?" ([1-9][0-9]{2}) (None|[0-9]{1,12})[ \t]*$'
)
PIP_DOWNLOAD_BYTES = re.compile(
    rf"(?<!\S)Downloading (?:https://(?:{PIP_DOWNLOAD_HOST})(?::443)?/\S+"
    r"|verify_anything-[0-9]+\.[0-9]+\.[0-9]+a[0-9]+-py3-none-any\.whl)"
    r" \(([0-9]{1,12}) bytes?\)[ \t]*$"
)
PIP_HASH_MISMATCH = re.compile(
    r"Expected sha256[ \t]+([0-9a-f]{64})[ \t]*\r?\n"
    r"(?:\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2},\d{3})?[ \t]*Got[ \t]+([0-9a-f]{64})(?=\s|$)"
)
EXIT_CODES = {"ACCEPTED": 0, "REJECTED": 1, "INCONCLUSIVE": 2}
ENVIRONMENT_PROBE = """import importlib.metadata as metadata, json, pathlib, sys, verify_anything
root = pathlib.Path(sys.prefix)
module = pathlib.Path(verify_anything.__file__).resolve()
if sys.prefix == sys.base_prefix or not module.is_relative_to(root.resolve()):
    raise SystemExit('package did not resolve inside the fresh virtual environment')
print(json.dumps({
    'version': metadata.version('verify-anything'), 'python': sys.version.split()[0],
    'module_version': verify_anything.__version__,
    'pip': metadata.version('pip'), 'module_location': str(module.relative_to(root.resolve())),
    'distributions': {record.metadata['Name']: record.version for record in metadata.distributions()},
}))
"""
KEY_SETUP = """import json, os, sys
from pathlib import Path
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding, NoEncryption, PrivateFormat, PublicFormat
key = Ed25519PrivateKey.generate()
private, public, wrong = map(Path, sys.argv[1:])
with os.fdopen(os.open(private, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), 'wb') as handle:
    handle.write(key.private_bytes(Encoding.PEM, PrivateFormat.PKCS8, NoEncryption()))
public.write_bytes(key.public_key().public_bytes(Encoding.PEM, PublicFormat.SubjectPublicKeyInfo))
wrong.write_bytes(Ed25519PrivateKey.generate().public_key().public_bytes(Encoding.PEM, PublicFormat.SubjectPublicKeyInfo))
print(json.dumps({'algorithm': 'Ed25519', 'credentials': 'ephemeral synthetic keys'}))
"""


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")


def canonical(data) -> bytes:
    return json.dumps(data, ensure_ascii=False, allow_nan=False, sort_keys=True, separators=(",", ":")).encode()


@dataclass(frozen=True)
class PinnedWheel:
    name: str
    digest: str
    content: bytes

    @classmethod
    def read(cls, path: Path, expected: str) -> "PinnedWheel":
        if path.suffix != ".whl" or DIGEST.fullmatch(expected) is None:
            raise ValueError("each wheel requires a .whl file and its lowercase SHA-256")
        with path.open("rb") as handle:
            content = handle.read(MAX_WHEEL_BYTES + 1)
        if len(content) > MAX_WHEEL_BYTES or sha256(content).hexdigest() != expected:
            raise ValueError(f"wheel SHA-256 mismatch or size limit exceeded: {path.name}")
        return cls(path.name, expected, content)

    def stage(self, directory: Path) -> Path:
        destination = directory / self.name
        with destination.open("xb") as handle:
            handle.write(self.content)
        actual = sha256(destination.read_bytes()).hexdigest()
        if actual != self.digest:
            raise ValueError("staged wheel SHA-256 mismatch")
        return destination

    def describe(self) -> dict:
        return {"filename": self.name, "sha256": self.digest, "size_bytes": len(self.content)}


@dataclass(frozen=True)
class GitHubWheel:
    repository: str
    version: str
    digest: str

    def __post_init__(self):
        if (
            not re.fullmatch(r"[A-Za-z0-9-]+/[A-Za-z0-9_][A-Za-z0-9_.-]*", self.repository)
            or not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+a[0-9]+", self.version)
            or not DIGEST.fullmatch(self.digest)
        ):
            raise ValueError("GitHub wheels require an owner/repository, an alpha version, and a lowercase SHA-256")

    @property
    def name(self) -> str:
        return f"verify_anything-{self.version}-py3-none-any.whl"

    @property
    def url(self) -> str:
        return f"https://github.com/{self.repository}/releases/download/v{self.version}/{self.name}"

    def describe(self) -> dict:
        return {"filename": self.name, "sha256": self.digest, "url": self.url}

    def check_install_report(self, path: Path) -> dict:
        report = json.loads(path.read_bytes())
        self.validate_install_report(report)
        return report

    def validate_install_report(self, report: dict, *, source_url=None) -> None:
        entries = report["install"]
        if report["version"] != "1" or type(entries) is not list or len(entries) != 1:
            raise ValueError("pip did not report exactly one installation")
        entry = entries[0]
        download = entry["download_info"]
        if (
            entry["requested"] is not True or entry["is_direct"] is not True or entry["is_yanked"] is not False
            or entry["metadata"]["name"] != PACKAGE or entry["metadata"]["version"] != self.version
            or download["url"] != (source_url or self.url) or download["archive_info"]["hashes"]["sha256"] != self.digest
        ):
            raise ValueError("pip install report does not match the approved GitHub wheel")


class AttemptFailed(Exception):
    """Stop one fresh-environment attempt while retaining its step receipts."""


def decoded(output: bytes | None) -> str:
    return output.decode("utf-8", "backslashreplace") if output else ""


def pip_download_trace(log, wheel_digest):
    """Keep only allowlisted HTTP fields and the hash comparison from pip's trace."""
    try:
        with log.open("rb") as handle:
            payload = handle.read(MAX_PIP_LOG_BYTES + 1)
    except OSError:
        return {"trace_available": False, "http_gets": [], "reported_download_bytes": [], "hash_mismatch": None}
    text = decoded(payload[:MAX_PIP_LOG_BYTES])
    responses = []
    sizes = []
    for line in text.splitlines():
        entry = PIP_HTTP_GET.search(line)
        if entry:
            host, status, length = entry.groups()
            responses.append({"host": host, "status": int(status), "content_length": None if length == "None" else int(length)})
        size = PIP_DOWNLOAD_BYTES.search(line)
        if size:
            sizes.append(int(size[1]))
    mismatch = PIP_HASH_MISMATCH.search(text)
    comparison = None
    if mismatch and mismatch[1] == wheel_digest and mismatch[2] != wheel_digest:
        comparison = {"expected_sha256": mismatch[1], "observed_sha256": mismatch[2]}
    return {"trace_available": True, "log_limit_exceeded": len(payload) > MAX_PIP_LOG_BYTES,
            "http_gets": responses[-16:], "reported_download_bytes": sizes[-16:], "hash_mismatch": comparison}


@dataclass
class Trace:
    directory: Path
    environment: dict[str, str]
    steps: list[dict] = field(default_factory=list)

    def step(self, name: str, action):
        t0 = perf_counter_ns()
        record = {"name": name}
        try:
            value = action(record)
        except (OSError, RuntimeError, TypeError, ValueError, KeyError, subprocess.SubprocessError) as exc:
            record |= {"status": "FAIL", "error": f"{type(exc).__name__}: {exc}"}
            raise AttemptFailed(name) from exc
        else:
            record["status"] = "PASS"
            return value
        finally:
            record["elapsed_ns"] = perf_counter_ns() - t0
            self.steps.append(record)

    def command(self, name: str, argv, *, expected_exit=0, inspect=None, retain_output=True):
        def execute(record):
            record["argv"] = [str(argument) for argument in argv]
            try:
                process = subprocess.run(
                    record["argv"], cwd=self.directory, env=self.environment,
                    capture_output=True, stdin=subprocess.DEVNULL, timeout=120,
                )
            except subprocess.TimeoutExpired as exc:
                record["exit_code"] = None
                if retain_output:
                    record |= {"stdout": decoded(exc.stdout), "stderr": decoded(exc.stderr)}
                raise
            record |= {
                "exit_code": process.returncode, "expected_exit_code": expected_exit,
            }
            if retain_output:
                record |= {"stdout": decoded(process.stdout), "stderr": decoded(process.stderr)}
            if process.returncode != expected_exit:
                raise ValueError(f"expected exit {expected_exit}, observed {process.returncode}")
            return inspect(process.stdout) if inspect else None

        return self.step(name, execute)


def child_environment(directory: Path) -> dict[str, str]:
    libraries = directory / "home"
    temporary = directory / "tmp"
    libraries.mkdir()
    temporary.mkdir()
    return {
        "HOME": str(libraries), "TMPDIR": str(temporary), "PATH": os.defpath,
        "PIP_CONFIG_FILE": os.devnull, "PIP_NO_INDEX": "1", "PIP_NO_CACHE_DIR": "1",
        "PIP_DISABLE_PIP_VERSION_CHECK": "1", "PYTHONNOUSERSITE": "1",
        "LC_ALL": "C", "LANG": "C",
    }


def make_fixtures(directory: Path) -> tuple[Path, dict[str, tuple[Path, Path]], str]:
    directory.mkdir()
    contract = {
        "schema_version": 1, "id": "onboarding-fixture", "version": "1.0.0",
        "family": "data", "risk": "low", "allowed_changes": ["result.json", "receipt.txt"],
        "evidence": {"required_paths": ["receipt.txt"]},
        "checks": [{
            "id": "expected-result", "type": "json_equal", "mandatory": True,
            "params": {"path": "result.json", "expected": {"count": 2}},
        }],
    }
    encoded = canonical(contract)
    contract_path = directory / "contract.json"
    contract_path.write_bytes(encoded + b"\n")
    observations = {}
    for verdict in EXIT_CODES:
        area = directory / verdict.lower()
        before, after = area / "before", area / "after"
        before.mkdir(parents=True)
        after.mkdir()
        (before / "result.json").write_bytes(b'{"count":1}\n')
        count = 3 if verdict == "REJECTED" else 2
        (after / "result.json").write_bytes(canonical({"count": count}) + b"\n")
        if verdict != "INCONCLUSIVE":
            (after / "receipt.txt").write_bytes(b"synthetic complete evidence\n")
        observations[verdict] = before, after
    return contract_path, observations, sha256(encoded).hexdigest()


def install(trace: Trace, python: Path, wheels: list[Path], step: str) -> None:
    trace.command(step, [
        python, "-I", "-m", "pip", "install", "--no-index", "--no-deps", "--no-cache-dir",
        *wheels,
    ])


def check_installation(raw: bytes, expected_version: str) -> dict:
    document = json.loads(raw)
    if any(reported != expected_version for reported in (
        document["version"], document["module_version"], document["distributions"].get(PACKAGE),
    )):
        raise ValueError("installed version differs from the pinned release")
    return document


def check_verdict(raw: bytes, value: str, identity: str, *, original: bool) -> dict:
    document = json.loads(raw)
    if document["verdict"] != value or document["contract"]["sha256"] != identity:
        raise ValueError("CLI output changed a known verdict or contract identity")
    if original and not DIGEST.fullmatch(document.get("run_id", "")):
        raise ValueError("CLI did not return a content-addressed evidence run ID")
    if not original and document["provenance"]["observer"] != "evidence-replay/v1":
        raise ValueError("CLI did not return evidence replay provenance")
    return document


def check_demo(raw: bytes, *, with_evidence: bool = False) -> dict:
    document = json.loads(raw)
    expected = list(EXIT_CODES)
    if (
        document.get("synthetic") is not True or document.get("passed") is not True
        or [row["expected"] for row in document["cases"]] != expected
        or [row["verdict"] for row in document["cases"]] != expected
    ):
        raise ValueError("packaged demo did not produce all three intended outcomes")
    if with_evidence:
        run_ids = [row.get("run_id") for row in document["cases"]]
        if (
            any(not isinstance(run_id, str) or not DIGEST.fullmatch(run_id) for run_id in run_ids)
            or len(set(run_ids)) != 3
        ):
            raise ValueError("packaged demo did not produce three distinct evidence run IDs")
    return document


def check_demo_replay(raw: bytes, case: dict) -> None:
    document = json.loads(raw)
    provenance = document["provenance"]
    if (
        document["verdict"] != case["verdict"] or provenance["observer"] != "evidence-replay/v1"
        or provenance["source_run_id"] != case["run_id"]
        or [check for check in document["checks"] if check["mandatory"]] != case["mandatory_checks"]
    ):
        raise ValueError("packaged demo replay changed its original verdict, identity, or checks")


def check_demo_with_replay(raw: bytes) -> dict:
    demo = check_demo(raw, with_evidence=True)
    for case in demo["cases"]:
        replay = case.get("replay", {})
        if (replay.get("source_run_id") != case["run_id"] or replay.get("verdict") != case["expected"]
                or replay.get("matched") is not True):
            raise ValueError("automatic demo replay did not confirm the original case")
    return demo


def check_portable_replay(raw: bytes, run_id: str, signer: str, identity: str) -> None:
    document = check_verdict(raw, "ACCEPTED", identity, original=False)
    expected = {
        "algorithm": "Ed25519", "run_id": run_id, "key_sha256": signer,
        "revocation_policy": "unchecked",
    }
    if document.get("authentication") != expected:
        raise ValueError("portable replay did not retain algorithm, signer, run, and explicit revocation scope")


def signed_handoff(
    trace: Trace, interpreter: Path, base_python: Path, cli: Path, core_wheel: Path,
    signed_wheels: list[Path], sender: Path, run: dict, identity: str,
) -> None:
    base = trace.directory
    credential_dir = base / "signing-keys"
    receiver = base / "portable-inbox"
    credential_dir.mkdir(mode=0o700)
    receiver.mkdir(mode=0o700)
    private_key = credential_dir / "private.pem"
    public_key = receiver / "pinned-public.pem"
    wrong_key = receiver / "wrong-public.pem"
    envelope = base / "attestation.json"
    bundle = receiver / "signed-evidence.bundle"
    run_id = run["run_id"]
    install(trace, interpreter, signed_wheels, "install_signing_dependencies")
    trace.command("generate_ephemeral_signer", [
        interpreter, "-I", "-c", KEY_SETUP, private_key, public_key, wrong_key,
    ])

    def keep_attestation(raw):
        document = json.loads(raw)
        if document.get("run_id") != run_id or document.get("algorithm") != "Ed25519":
            raise ValueError("attestation is not bound to the accepted evidence")
        envelope.write_bytes(raw)
        return document["key_sha256"]

    signer = trace.command(
        "attest_accepted", [cli, "attest", run_id, "--evidence-dir", sender, "--private-key", private_key],
        inspect=keep_attestation,
    )
    def check_export(raw):
        exported = json.loads(raw)
        if exported.get("run_id") != run_id or exported.get("exported") != str(bundle):
            raise ValueError("portable export response differs from the requested handoff")

    trace.command("export_portable", [
        cli, "export-portable", run_id, "--evidence-dir", sender, "--attestation", envelope,
        "--public-key", public_key, "--output", bundle,
    ], inspect=check_export)

    def pin_exported_bundle(record):
        archive = bundle.read_bytes()
        record.update({"sha256": sha256(archive).hexdigest(), "size_bytes": len(archive)})

    trace.step("pin_portable_bundle", pin_exported_bundle)

    reviewer = receiver / "venv"
    reviewer_trace = Trace(receiver, child_environment(receiver), trace.steps)
    reviewer_trace.command("create_portable_reviewer_venv", [base_python, "-I", "-m", "venv", reviewer])
    install(reviewer_trace, reviewer / "bin" / "python", [core_wheel, *signed_wheels], "install_portable_reviewer_wheels")
    sender.rename(sender.with_name("portable-sender-store-unavailable"))
    private_key.rename(credential_dir / "sender-private-unavailable.pem")

    reviewer_cli = reviewer / "bin" / "verify-anything"
    replay = [reviewer_cli, "replay-portable", run_id, "--bundle", bundle]
    reviewer_trace.command("replay_portable_offline", [
        *replay, "--public-key", public_key, "--offline",
    ], inspect=lambda raw: check_portable_replay(raw, run_id, signer, identity))
    reviewer_trace.command("reject_wrong_portable_key", [
        *replay, "--public-key", wrong_key, "--offline",
    ], expected_exit=2, inspect=check_wrong_key)


def check_wrong_key(raw: bytes) -> None:
    document = json.loads(raw)
    if document.get("verdict") != "INCONCLUSIVE" or "error" not in document:
        raise ValueError("wrong signing key did not fail closed")


def replay_demo_cases(trace, cli, store, demo, started_demo, result):
    for case in demo["cases"]:
        verdict = case["verdict"]
        trace.command(f"replay_demo_{verdict.lower()}", [
            cli, "replay", case["run_id"], "--evidence-dir", store,
        ], expected_exit=EXIT_CODES[verdict], inspect=lambda raw: check_demo_replay(raw, case))
        if verdict == "ACCEPTED":
            result["demo_to_first_replay_ns"] = perf_counter_ns() - started_demo


def exercise(
    number: int, base_python: Path, wheel: PinnedWheel | GitHubWheel, version: str, signing: list[PinnedWheel], *,
    replay_demo: bool = False, demo_with_replay: bool = False, trace_public_download: bool = False,
) -> dict:
    started = perf_counter_ns()
    result = {"attempt": number, "started_at": utc_now(), "steps": [], "passed": False}
    try:
        with TemporaryDirectory(prefix="verify-anything-onboard-", dir="/tmp") as work:
            directory = Path(work).resolve()
            trace = Trace(directory, child_environment(directory))
            result["ephemeral_working_directory"] = str(directory)
            result["steps"] = trace.steps

            def stage_wheels(record):
                wheelhouse = directory / "wheels"
                wheelhouse.mkdir()
                record["artifacts"] = [item.describe() for item in (wheel, *signing)]
                return [item.stage(wheelhouse) for item in (wheel, *signing)]

            if isinstance(wheel, PinnedWheel):
                core_wheel, *signed_wheels = trace.step("stage_pinned_wheels", stage_wheels)
            venv = directory / "venv"
            trace.command("create_fresh_venv", [base_python, "-I", "-m", "venv", venv])
            interpreter, cli = venv / "bin" / "python", venv / "bin" / "verify-anything"
            if isinstance(wheel, GitHubWheel):
                install_report = directory / "pip-install.json"
                pip_log = directory / "pip-download.log"
                diagnostics = ["-vvv", "--log", pip_log] if trace_public_download else []
                try:
                    trace.command("install_public_wheel", [
                        interpreter, "-I", "-m", "pip", *diagnostics, "install", "--no-index", "--no-deps", "--no-cache-dir",
                        "--report", install_report, f"{wheel.url}#sha256={wheel.digest}",
                    ], retain_output=not trace_public_download)
                finally:
                    if trace_public_download:
                        result["public_download_trace"] = pip_download_trace(pip_log, wheel.digest)
                result["pip_install_report"] = trace.step(
                    "verify_public_install_report", lambda _: wheel.check_install_report(install_report),
                )
            else:
                install(trace, interpreter, [core_wheel], "install_core_wheel")
            demo_store = directory / "demo-evidence"
            public_demo = isinstance(wheel, GitHubWheel) and replay_demo
            started_demo = perf_counter_ns()
            demo_args = ["--evidence-dir", demo_store] if public_demo else []
            demo = trace.command("first_cli_demo", [cli, "demo", *demo_args],
                                 inspect=lambda raw: check_demo(raw, with_evidence=public_demo))
            result["time_to_first_cli_outcome_ns"] = perf_counter_ns() - started
            if public_demo:
                replay_demo_cases(trace, cli, demo_store, demo, started_demo, result)
                result["time_to_first_demo_replay_ns"] = started_demo - started + result["demo_to_first_replay_ns"]
            result["environment"] = trace.command(
                "verify_installed_provenance", [interpreter, "-I", "-c", ENVIRONMENT_PROBE],
                inspect=lambda raw: check_installation(raw, version),
            )
            contract, observed, identity = trace.step("stage_synthetic_fixtures", lambda _: make_fixtures(directory / "fixtures"))
            sender = directory / "origin-evidence"
            runs = {}
            for verdict, code in EXIT_CODES.items():
                before, after = observed[verdict]
                runs[verdict] = trace.command(f"verify_{verdict.lower()}", [
                    cli, "verify", contract, "--before", before, "--after", after, "--evidence-dir", sender,
                ], expected_exit=code, inspect=lambda raw: check_verdict(raw, verdict, identity, original=True))
                if verdict == "ACCEPTED":
                    result["time_to_first_accepted_ns"] = perf_counter_ns() - started

            receiver = directory / "receiver-evidence"

            def transfer(_):
                receiver.mkdir()
                for run in runs.values():
                    run_id = run["run_id"]
                    copytree(sender / run_id, receiver / run_id)
                (directory / "fixtures").rename(directory / "unavailable-original-fixtures")

            trace.step("copy_replay_evidence", transfer)
            for verdict, code in EXIT_CODES.items():
                trace.command(f"replay_{verdict.lower()}", [
                    cli, "replay", runs[verdict]["run_id"], "--evidence-dir", receiver,
                ], expected_exit=code, inspect=lambda raw: check_verdict(raw, verdict, identity, original=False))
            if replay_demo and not public_demo:
                started_demo = perf_counter_ns()
                demo = trace.command("save_demo_evidence", [cli, "demo", "--evidence-dir", demo_store],
                                     inspect=lambda raw: check_demo(raw, with_evidence=True))
                replay_demo_cases(trace, cli, demo_store, demo, started_demo, result)
            if isinstance(wheel, PinnedWheel) and signed_wheels:
                signed_handoff(
                    trace, interpreter, base_python, cli, core_wheel,
                    signed_wheels, sender, runs["ACCEPTED"], identity,
                )
            if demo_with_replay:
                trace.command("verify_demo_with_replay", [
                    cli, "demo", "--evidence-dir", directory / "automatic-demo-evidence", "--replay",
                ], inspect=check_demo_with_replay)
        result["passed"] = True
    except (AttemptFailed, OSError, RuntimeError, ValueError) as exc:
        result["failure"] = f"{type(exc).__name__}: {exc}"
    result["duration_ns"] = perf_counter_ns() - started
    return result


def timing(samples: list[int]) -> dict:
    if not samples:
        return {"samples": 0, "p50_ms": None, "p95_ms": None}
    selected = sorted(samples)
    return {
        "samples": len(selected), "p50_ms": round(median(selected) / 1e6, 3),
        "p95_ms": round(selected[math.ceil(len(selected) * 0.95) - 1] / 1e6, 3),
    }


def evaluate(args) -> dict:
    report = {
        "schema_version": 1, "started_at": utc_now(), "expected_version": args.version,
        "expected_core_wheel_sha256": args.wheel_sha256, "attempts_requested": args.runs,
        "host": {
            "system": platform.system(), "release": platform.release(), "machine": platform.machine(),
            "benchmark_python": platform.python_version(), "base_python": str(args.python),
        },
        "suite_source_sha256": sha256(Path(__file__).read_bytes()).hexdigest(),
        "claims": {"automated_synthetic": True, "human_onboarding_measured": False,
                   "independent_adoption_measured": False},
        "attempts": [],
    }
    try:
        wheel = (
            GitHubWheel(args.github_release, args.version, args.wheel_sha256)
            if args.github_release else PinnedWheel.read(args.wheel, args.wheel_sha256)
        )
        if isinstance(wheel, GitHubWheel) and args.signing_wheel:
            raise ValueError("signed handoff requires a local pinned wheel")
        signing = [PinnedWheel.read(Path(path), expected) for expected, path in args.signing_wheel]
        if len({item.name for item in (wheel, *signing)}) != len(signing) + 1:
            raise ValueError("wheel filenames in one run must be distinct")
        base_python = args.python.resolve(strict=True)
        if not base_python.is_file():
            raise ValueError("expected a Python executable")
    except (OSError, ValueError) as exc:
        return report | {"passed": False, "preflight_error": f"{type(exc).__name__}: {exc}"}
    report["core_wheel"] = wheel.describe()
    report["signing_wheels"] = [item.describe() for item in signing]
    for number in range(1, args.runs + 1):
        receipt = exercise(number, base_python, wheel, args.version, signing, replay_demo=args.replay_demo,
                           demo_with_replay=args.demo_with_replay, trace_public_download=args.trace_public_download)
        report["attempts"].append(receipt)
        print(f"Attempt {number}/{args.runs}: {'PASS' if receipt['passed'] else 'FAIL'}", file=sys.stderr)
    attempts = report["attempts"]
    report["passed"] = all(item["passed"] for item in attempts)
    report["finished_at"] = utc_now()
    report["first_cli_outcome"] = timing([
        item["time_to_first_cli_outcome_ns"] for item in attempts if "time_to_first_cli_outcome_ns" in item
    ])
    report["first_accepted"] = timing([
        item["time_to_first_accepted_ns"] for item in attempts if "time_to_first_accepted_ns" in item
    ])
    if args.replay_demo:
        report["demo_to_first_replay"] = timing([
            item["demo_to_first_replay_ns"] for item in attempts if "demo_to_first_replay_ns" in item
        ])
        if isinstance(wheel, GitHubWheel):
            report["first_demo_replay"] = timing([
                item["time_to_first_demo_replay_ns"] for item in attempts if "time_to_first_demo_replay_ns" in item
            ])
    report["suite_wall"] = timing([item["duration_ns"] for item in attempts])
    report["by_step"] = {
        name: timing([
            step["elapsed_ns"] for item in attempts for step in item["steps"]
            if step["name"] == name and step["status"] == "PASS"
        ])
        for name in sorted({step["name"] for item in attempts for step in item["steps"]})
    }
    return report


def positive_count(raw: str) -> int:
    value = int(raw)
    if value <= 0:
        raise argparse.ArgumentTypeError("runs must be positive")
    return value


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--wheel", type=Path)
    source.add_argument("--github-release", metavar="OWNER/REPOSITORY",
                        help="install the pinned alpha directly from the public GitHub release URL")
    parser.add_argument("--wheel-sha256", required=True, help="independently recorded lowercase SHA-256")
    parser.add_argument("--version", required=True, help="expected Verify Anything package version")
    parser.add_argument("--out", type=Path, required=True, help="new local JSON report path")
    parser.add_argument("--runs", type=positive_count, default=5)
    parser.add_argument("--python", type=Path, default=Path(sys._base_executable))
    parser.add_argument("--replay-demo", action="store_true", help="verify and time the packaged demo evidence path")
    parser.add_argument("--trace-public-download", action="store_true", help="record redacted pip HTTP metadata for a public wheel")
    parser.add_argument("--demo-with-replay", action="store_true", help="also test the demo's automatic replay option")
    parser.add_argument("--signing-wheel", nargs=2, action="append", default=[], metavar=("SHA256", "PATH"),
                        help="repeat for each already-local signing dependency wheel")
    args = parser.parse_args()
    if args.trace_public_download and not args.github_release:
        parser.error("--trace-public-download requires --github-release")
    # Reserve the report before starting so failures cannot overwrite an existing receipt.
    with args.out.open("xb") as output:
        report = evaluate(args)
        output.write(canonical(report) + b"\n")
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
