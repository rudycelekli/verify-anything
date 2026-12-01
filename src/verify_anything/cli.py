"""Command-line interface for contract verification and evidence replay."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Any

from . import Contract, DockerCandidate, EvidenceStore, VerifyAnythingError, __version__, verify, verify_candidate
from .common import digest, encode_json
from .comparison_policy import ComparisonPolicyError, load_policy, policy_run_ids


_EXIT_CODES = {"ACCEPTED": 0, "REJECTED": 1, "INCONCLUSIVE": 2}
_INVALID_INVOCATION = 3


class _ArgumentParser(argparse.ArgumentParser):
    def error(self, message: str) -> None:
        self.print_usage(sys.stderr)
        self.exit(_INVALID_INVOCATION, f"{self.prog}: error: {message}\n")


def _run_id(value: str) -> str:
    if not digest(value):
        raise argparse.ArgumentTypeError("expected a 64-character lowercase hexadecimal run ID")
    return value


def _parser() -> argparse.ArgumentParser:
    parser = _ArgumentParser(
        prog="verify-anything",
        description="Verify a candidate outcome against an independent contract.",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    commands = parser.add_subparsers(dest="command", required=True)
    demo = commands.add_parser("demo", help="Run three self-contained synthetic verification examples.")
    demo.add_argument("--evidence-dir", type=Path, help="Save replayable evidence for each demo case.")
    demo.add_argument("--replay", action="store_true",
                      help="Replay and check each saved case automatically. Requires --evidence-dir.")
    validate = commands.add_parser("validate", help="Validate a verification contract.")
    validate.add_argument("contract", type=Path)

    verification = commands.add_parser("verify", help="Verify two local state directories.")
    verification.add_argument("contract", type=Path)
    verification.add_argument("--before", type=Path, required=True)
    verification.add_argument("--after", type=Path, required=True)
    verification.add_argument("--evidence-dir", type=Path, help="Persist a replayable evidence bundle.")

    run = commands.add_parser("run", help="Run and verify an explicit candidate in local Docker.")
    run.add_argument("contract", type=Path)
    run.add_argument("--before", type=Path, required=True)
    run.add_argument("--image", required=True, help="Exact local Docker candidate image ID.")
    run.add_argument("--observer-image", required=True, help="Trusted local observer image ID.")
    run.add_argument("--docker", type=Path, required=True, help="Absolute Docker executable path.")
    run.add_argument("--socket", type=Path, required=True, help="Local Docker Unix socket.")
    run.add_argument("--exec", dest="executable", required=True, help="Absolute executable path in the image.")
    run.add_argument("--arg", action="append", default=[], help="One candidate argument, repeat as needed.")
    run.add_argument("--timeout", type=int, default=15, help="Candidate start/wait budget in seconds.")
    run.add_argument("--scratch-bytes", type=int, default=8_388_608, help="Writable scratch byte limit.")
    run.add_argument("--evidence-dir", type=Path, help="Persist a replayable evidence bundle.")

    inspect = commands.add_parser("inspect", help="Read the integrity-checked evidence manifest.")
    replay = commands.add_parser("replay", help="Re-run checks against stored state snapshots.")
    compare = commands.add_parser("compare-contract", help="Evaluate a proposed contract against saved snapshots.")
    compare.add_argument("--contract", type=Path, required=True)
    compare.add_argument("--evidence-dir", type=Path, required=True)
    policy = compare.add_mutually_exclusive_group()
    policy.add_argument("--preserve-verdicts", action="store_true",
                        help="Require every requested receipt to retain its original verdict.")
    policy.add_argument("--expect-transitions", type=Path,
                        help="Require exactly the receipt changes declared in a JSON policy. Reads its run IDs by default.")
    compare.add_argument("run_ids", nargs="*", type=_run_id, metavar="RUN_ID",
                         help="Saved run IDs. Optional with --expect-transitions.")
    revoke = commands.add_parser("revoke", help="Append an operator revocation for a stored run.")
    revoke.add_argument("--reason", required=True)
    attest = commands.add_parser("attest", help="Sign the exact identity of a replayed evidence run.")
    attest.add_argument("--private-key", type=Path, required=True)
    replay_attested = commands.add_parser("replay-attested", help="Authenticate the signer and replay a run.")
    replay_attested.add_argument("--attestation", type=Path, required=True)
    replay_attested.add_argument("--public-key", type=Path, required=True)
    export_portable = commands.add_parser("export-portable", help="Export one authenticated evidence file.")
    export_portable.add_argument("--attestation", type=Path, required=True)
    export_portable.add_argument("--public-key", type=Path, required=True)
    export_portable.add_argument("--output", type=Path, required=True)
    for command in (inspect, replay, revoke, attest, replay_attested, export_portable):
        command.add_argument("--evidence-dir", type=Path, required=True)
        command.add_argument("run_id", type=_run_id)

    replay_portable = commands.add_parser("replay-portable", help="Authenticate and replay one portable bundle.")
    replay_portable.add_argument("run_id", type=_run_id)
    replay_portable.add_argument("--bundle", type=Path, required=True)
    replay_portable.add_argument("--public-key", type=Path, required=True)
    policy = replay_portable.add_mutually_exclusive_group(required=True)
    policy.add_argument("--revocation-store", type=Path, help="Existing reviewer-selected local policy store.")
    policy.add_argument("--offline", action="store_true", help="Explicitly replay with current revocation unchecked.")

    mcp = commands.add_parser("mcp", help="Serve read-only evidence tools over stdio (experimental).")
    mcp.add_argument("--evidence-dir", type=Path, required=True)
    return parser


def _emit(payload: dict[str, Any]) -> None:
    print(encode_json(payload))


def _error(code: str, error: Exception, *, inconclusive: bool = False) -> int:
    payload: dict[str, Any] = {"error": {"code": code, "message": str(error)}}
    if inconclusive:
        payload["verdict"] = "INCONCLUSIVE"
    _emit(payload)
    return _EXIT_CODES["INCONCLUSIVE"] if inconclusive else _INVALID_INVOCATION


def _validate_store_location(store: Path, *observed_roots: Path) -> None:
    destination = store.resolve()
    for observed in (root.resolve() for root in observed_roots):
        if destination.is_relative_to(observed):
            raise VerifyAnythingError("the evidence store must be outside the observed directories")
        # Existing ancestors can also refer to the observed directory by a filesystem alias.
        for ancestor in (destination, *destination.parents):
            try:
                if ancestor.samefile(observed):
                    raise VerifyAnythingError("the evidence store must be outside the observed directories")
            except (FileNotFoundError, NotADirectoryError):
                continue


def main(argv: list[str] | None = None) -> int:
    """Run a CLI invocation and return its stable process exit code."""
    parser = _parser()
    args = parser.parse_args(argv)
    if args.command == "demo":
        from .demo import run_demo

        if args.replay and args.evidence_dir is None:
            parser.error("demo --replay requires --evidence-dir")
        try:
            store = EvidenceStore(args.evidence_dir) if args.evidence_dir is not None else None
            demonstration = run_demo(store=store, replay=args.replay)
        except (VerifyAnythingError, OSError) as error:
            return _error("DEMO_UNAVAILABLE", error, inconclusive=True)
        _emit(demonstration)
        return 0 if demonstration["passed"] else 2

    if args.command == "mcp":
        from .mcp import serve

        try:
            serve(args.evidence_dir)
        except (VerifyAnythingError, OSError, ImportError) as error:
            print(f"verify-anything mcp: {error}", file=sys.stderr)
            return _INVALID_INVOCATION
        return 0

    if args.command in {"export-portable", "replay-portable"}:
        from .portable import export_portable_evidence, replay_portable_evidence
        from .signing import EvidenceAttestation, _MAX_PEM_BYTES, _read_small_file

        try:
            public_key = _read_small_file(args.public_key, _MAX_PEM_BYTES, "public key")
            if args.command == "export-portable":
                destination = export_portable_evidence(
                    EvidenceStore(args.evidence_dir), args.run_id, args.output,
                    attestation=EvidenceAttestation.load(args.attestation),
                    trusted_public_key_pem=public_key,
                )
                _emit({"run_id": args.run_id, "exported": str(destination)})
                return 0
            store = EvidenceStore(args.revocation_store) if args.revocation_store is not None else None
            replay = replay_portable_evidence(
                args.bundle, args.run_id, trusted_public_key_pem=public_key,
                revocation_store=store, allow_unchecked_revocation=args.offline,
            )
        except VerifyAnythingError as error:
            return _error("PORTABLE_EVIDENCE_UNAVAILABLE", error, inconclusive=True)
        _emit(replay.to_dict())
        return _EXIT_CODES[replay.result.verdict]

    if args.command in {"attest", "replay-attested"}:
        from .signing import (
            EvidenceAttestation, _MAX_PEM_BYTES, _read_small_file, attest_evidence,
            replay_attested_evidence,
        )

        try:
            store = EvidenceStore(args.evidence_dir)
            if args.command == "attest":
                private_key = _read_small_file(args.private_key, _MAX_PEM_BYTES, "private key")
                _emit(attest_evidence(store, args.run_id, private_key_pem=private_key).to_dict())
                return 0
            attestation = EvidenceAttestation.load(args.attestation)
            public_key = _read_small_file(args.public_key, _MAX_PEM_BYTES, "public key")
            result = replay_attested_evidence(
                store, args.run_id, attestation=attestation, trusted_public_key_pem=public_key,
            )
        except VerifyAnythingError as error:
            return _error("ATTESTATION_UNAVAILABLE", error, inconclusive=True)
        payload = result.to_dict()
        payload["authentication"] = {
            "algorithm": "Ed25519", "key_sha256": attestation.key_sha256,
            "run_id": attestation.run_id,
        }
        _emit(payload)
        return _EXIT_CODES[result.verdict]

    if args.command in {"inspect", "replay", "revoke"}:
        if args.command == "revoke" and (not args.reason.strip() or len(args.reason) > 1024):
            return _error("INVALID_REASON", ValueError("Supply a reason of 1–1024 characters."))
        try:
            store = EvidenceStore(args.evidence_dir)
            if args.command == "inspect":
                _emit(store.inspect(args.run_id))
                return 0
            if args.command == "revoke":
                _emit(store.revoke(args.run_id, args.reason))
                return 0
            result = store.replay(args.run_id)
        except (VerifyAnythingError, OSError) as error:
            return _error("EVIDENCE_UNAVAILABLE", error, inconclusive=True)
        _emit(result.to_dict())
        return _EXIT_CODES[result.verdict]

    if args.command == "compare-contract":
        if not args.run_ids and args.expect_transitions is None:
            parser.error("compare-contract requires at least one run ID or --expect-transitions")
        if len(set(args.run_ids)) != len(args.run_ids):
            parser.error("compare-contract requires distinct run IDs")
        try:
            proposed = Contract.load(args.contract)
            proposed.validate()
        except (VerifyAnythingError, OSError) as error:
            return _error("INVALID_CONTRACT", error)
        try:
            store = EvidenceStore(args.evidence_dir)
            expected = load_policy(args.expect_transitions) if args.expect_transitions is not None else None
            if expected is not None:
                run_ids = args.run_ids or policy_run_ids(expected)
                comparison = store.compare_contracts(run_ids, proposed, expected_transitions=expected)
            elif args.preserve_verdicts:
                comparison = store.compare_contracts(args.run_ids, proposed, preserve_verdicts=True)
            elif len(args.run_ids) == 1:
                comparison = store.compare_contract(args.run_ids[0], proposed)
                verdict = comparison["proposed"]["verdict"]
            else:
                comparison = store.compare_contracts(args.run_ids, proposed)
                verdict = comparison["verdict"]
        except ComparisonPolicyError as error:
            return _error("INVALID_TRANSITION_POLICY", error)
        except (VerifyAnythingError, OSError) as error:
            return _error("CONTRACT_COMPARISON_UNAVAILABLE", error, inconclusive=True)
        _emit(comparison)
        if args.preserve_verdicts or expected is not None:
            return {"PASS": 0, "FAIL": 1, "INCONCLUSIVE": 2}[comparison["gate"]["status"]]
        return _EXIT_CODES[verdict]

    try:
        contract = Contract.load(args.contract)
        contract.validate()
    except (VerifyAnythingError, OSError) as error:
        return _error("INVALID_CONTRACT", error)
    if args.command == "validate":
        _emit({"valid": True})
        return 0

    if args.evidence_dir is not None:
        try:
            observed_roots = (args.before, args.after) if args.command == "verify" else (args.before,)
            _validate_store_location(args.evidence_dir, *observed_roots)
        except (VerifyAnythingError, OSError, RuntimeError) as error:
            return _error("INVALID_EVIDENCE_DIRECTORY", error)

    candidate = None
    if args.command == "run":
        try:
            candidate = DockerCandidate(
                image=args.image, observer_image=args.observer_image, docker=args.docker,
                socket=args.socket, argv=(args.executable, *args.arg),
                timeout_seconds=args.timeout, scratch_bytes=args.scratch_bytes,
            )
        except VerifyAnythingError as error:
            return _error("INVALID_RUN_CONFIGURATION", error)
    try:
        if candidate is None:
            result = verify(contract, before=args.before, after=args.after)
        else:
            result = verify_candidate(contract, before=args.before, candidate=candidate)
    except (VerifyAnythingError, OSError) as error:
        return _error("VERIFICATION_UNAVAILABLE", error, inconclusive=True)
    payload = result.to_dict()
    if args.evidence_dir is not None:
        try:
            payload["run_id"] = EvidenceStore(args.evidence_dir).write(result)
        except (VerifyAnythingError, OSError) as error:
            return _error("EVIDENCE_WRITE_FAILED", error, inconclusive=True)
    _emit(payload)
    return _EXIT_CODES[result.verdict]


if __name__ == "__main__":
    sys.exit(main())
