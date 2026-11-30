"""Command-line interface for contract verification and evidence replay."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from . import Contract, EvidenceStore, VerifyAnythingError, __version__, verify
from .common import digest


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
    validate = commands.add_parser("validate", help="Validate a verification contract.")
    validate.add_argument("contract", type=Path)

    verification = commands.add_parser("verify", help="Verify two local state directories.")
    verification.add_argument("contract", type=Path)
    verification.add_argument("--before", type=Path, required=True)
    verification.add_argument("--after", type=Path, required=True)
    verification.add_argument("--evidence-dir", type=Path, help="Persist a replayable evidence bundle.")

    inspect = commands.add_parser("inspect", help="Read the integrity-checked evidence manifest.")
    replay = commands.add_parser("replay", help="Re-run checks against stored state snapshots.")
    revoke = commands.add_parser("revoke", help="Append an operator revocation for a stored run.")
    revoke.add_argument("--reason", required=True)
    for command in (inspect, replay, revoke):
        command.add_argument("--evidence-dir", type=Path, required=True)
        command.add_argument("run_id", type=_run_id)

    mcp = commands.add_parser("mcp", help="Serve read-only evidence tools over stdio (experimental).")
    mcp.add_argument("--evidence-dir", type=Path, required=True)
    return parser


def _emit(payload: dict[str, Any]) -> None:
    print(json.dumps(payload, sort_keys=True, allow_nan=False))


def _error(code: str, error: Exception, *, inconclusive: bool = False) -> int:
    payload: dict[str, Any] = {"error": {"code": code, "message": str(error)}}
    if inconclusive:
        payload["verdict"] = "INCONCLUSIVE"
    _emit(payload)
    return _EXIT_CODES["INCONCLUSIVE"] if inconclusive else _INVALID_INVOCATION


def _validate_store_location(store: Path, before: Path, after: Path) -> None:
    destination = store.resolve()
    for observed in (before.resolve(), after.resolve()):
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
    args = _parser().parse_args(argv)
    if args.command == "mcp":
        from .mcp import serve

        try:
            serve(args.evidence_dir)
        except (VerifyAnythingError, OSError, ImportError) as error:
            print(f"verify-anything mcp: {error}", file=sys.stderr)
            return _INVALID_INVOCATION
        return 0

    if args.command in {"inspect", "replay", "revoke"}:
        if args.command == "revoke" and (not args.reason.strip() or len(args.reason) > 1024):
            return _error("INVALID_REASON", ValueError("Supply a reason of 1–1024 characters."))
        try:
            store = EvidenceStore(args.evidence_dir)
            if args.command == "inspect":
                _emit({
                    "run_id": args.run_id,
                    "manifest": store.read(args.run_id),
                    "revocation": store.revocation(args.run_id),
                })
                return 0
            if args.command == "revoke":
                _emit(store.revoke(args.run_id, args.reason))
                return 0
            result = store.replay(args.run_id)
        except (VerifyAnythingError, OSError) as error:
            return _error("EVIDENCE_UNAVAILABLE", error, inconclusive=True)
        _emit(result.to_dict())
        return _EXIT_CODES[result.verdict]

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
            _validate_store_location(args.evidence_dir, args.before, args.after)
        except (VerifyAnythingError, OSError, RuntimeError) as error:
            return _error("INVALID_EVIDENCE_DIRECTORY", error)

    try:
        result = verify(contract, before=args.before, after=args.after)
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
