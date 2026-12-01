"""Create or replay a synthetic demo handoff using the installed CLI."""

import argparse
import json
from pathlib import Path
import platform
import re
from shutil import copytree
import subprocess
import sys
from tempfile import TemporaryDirectory


VERDICTS = ("ACCEPTED", "REJECTED", "INCONCLUSIVE")
EVIDENCE = ("--evidence-dir", "evidence")
REVOCATION_REASON = "synthetic handoff revocation"


def _cli(root, *arguments, expected_exit=0):
    result = subprocess.run(
        [sys.executable, "-I", "-m", "verify_anything", *arguments],
        cwd=root, capture_output=True, text=True, timeout=30,
    )
    if result.returncode != expected_exit:
        raise ValueError(f"{arguments[0]} returned {result.returncode}, expected {expected_exit}: {result.stderr}")
    return json.loads(result.stdout)


def produce(root):
    root.mkdir()
    demo = _cli(root, "demo", *EVIDENCE)
    revocation_demo = _cli(root, "demo", *EVIDENCE)
    revoked_id = next(case["run_id"] for case in revocation_demo["cases"] if case["verdict"] == "ACCEPTED")
    demo["revocation"] = _cli(root, "revoke", revoked_id, "--reason", REVOCATION_REASON, *EVIDENCE)
    (root / "demo.json").write_text(json.dumps(demo) + "\n", encoding="utf-8")


def _check_revocation(root, event, expected_source, source_version):
    run_id = event["run_id"]
    inspection = _cli(root, "inspect", run_id, *EVIDENCE)
    original = inspection["manifest"]["result"]
    if (inspection["run_id"] != run_id or inspection["revocation"] != event
            or original["verdict"] != "ACCEPTED" or original["environment"]["system"] != expected_source
            or (source_version is not None and original["provenance"]["engine"] != source_version)
            or event["reason"] != REVOCATION_REASON):
        raise ValueError("transferred store lacks the expected revocation of accepted evidence")
    denied = _cli(root, "replay", run_id, *EVIDENCE, expected_exit=2)
    if (denied.get("verdict") != "INCONCLUSIVE" or denied["error"]["code"] != "EVIDENCE_UNAVAILABLE"
            or "revoked" not in denied["error"]["message"]):
        raise ValueError("transferred revocation did not block replay")
    return {"run_id": run_id, "policy": "revoked", "verdict": denied["verdict"], "exit_code": 2}


def _check_corruption(root, accepted_id):
    original = root / "evidence" / accepted_id
    blob = next(path for path in sorted((original / "blobs").iterdir()) if path.stat().st_size)
    results = {}
    for name, relative, diagnostic in (
        ("blob", blob.relative_to(original), "evidence blob digest mismatch"),
        ("manifest", Path("manifest.json"), "evidence manifest digest mismatch"),
    ):
        with TemporaryDirectory(prefix="verify-demo-corruption-") as directory:
            scratch = Path(directory)
            copy = scratch / "evidence" / accepted_id
            copytree(original, copy)
            changed = copy / relative
            payload = changed.read_bytes()
            changed.write_bytes(bytes([payload[0] ^ 1]) + payload[1:])
            denied = _cli(scratch, "replay", accepted_id, *EVIDENCE, expected_exit=2)
            if (denied.get("verdict") != "INCONCLUSIVE" or denied["error"]["code"] != "EVIDENCE_UNAVAILABLE"
                    or diagnostic not in denied["error"]["message"]):
                raise ValueError(f"corrupted {name} did not fail with its digest diagnostic")
            results[name] = {"verdict": denied["verdict"], "exit_code": 2, "diagnostic": diagnostic}
    return results


def _signing_key():
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    return Ed25519PrivateKey.generate()


def sign(root):
    from cryptography.hazmat.primitives import serialization

    demo = json.loads((root / "demo.json").read_bytes())
    run_id = next(case["run_id"] for case in demo["cases"] if case["verdict"] == "ACCEPTED")
    signed = root / "signed"
    signed.mkdir()
    key = _signing_key()
    public = signed / "signer.pem"
    public.write_bytes(key.public_key().public_bytes(
        serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo,
    ))
    with TemporaryDirectory(prefix="verify-demo-signer-") as directory:
        private = Path(directory) / "private.pem"
        private.write_bytes(key.private_bytes(
            serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption(),
        ))
        private.chmod(0o600)
        attestation = _cli(root, "attest", run_id, *EVIDENCE, "--private-key", private)
        envelope = Path(directory) / "attestation.json"
        envelope.write_text(json.dumps(attestation), encoding="utf-8")
        _cli(root, "export-portable", run_id, *EVIDENCE, "--attestation", envelope,
             "--public-key", public.resolve(), "--output", signed.resolve() / "run.va.zip")
    (signed / "trust.json").write_text(json.dumps({
        "run_id": run_id, "key_sha256": attestation["key_sha256"],
    }) + "\n", encoding="utf-8")


def _check_signature(root, accepted_case):
    from cryptography.hazmat.primitives import serialization

    signed = root / "signed"
    trust = json.loads((signed / "trust.json").read_bytes())
    run_id = accepted_case["run_id"]
    if trust["run_id"] != run_id:
        raise ValueError("signed handoff refers to a different accepted run")
    args = ("replay-portable", run_id, "--bundle", signed.resolve() / "run.va.zip")
    trusted = (*args, "--public-key", signed.resolve() / "signer.pem")
    observed = _cli(root, *trusted, "--offline")
    expected = {"algorithm": "Ed25519", **trust, "revocation_policy": "unchecked"}
    if (observed["authentication"] != expected or observed["verdict"] != "ACCEPTED"
            or [check for check in observed["checks"] if check["mandatory"]] != accepted_case["mandatory_checks"]):
        raise ValueError("portable replay changed its signer, policy, or result")
    with TemporaryDirectory(prefix="verify-demo-wrong-signer-") as directory:
        wrong = Path(directory) / "wrong.pem"
        wrong.write_bytes(_signing_key().public_key().public_bytes(
            serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo,
        ))
        denied = _cli(root, *args, "--offline", "--public-key", wrong, expected_exit=2)
        if (denied.get("verdict") != "INCONCLUSIVE"
                or denied["error"]["code"] != "PORTABLE_EVIDENCE_UNAVAILABLE"
                or "public-key digest differs" not in denied["error"]["message"]):
            raise ValueError("portable replay did not reject the wrong signer fingerprint")

    with TemporaryDirectory(prefix="verify-demo-receiver-policy-") as directory:
        policy = Path(directory)
        # Give the receiving operator a separate store for the one policy decision.
        copytree(root / "evidence" / run_id, policy / run_id)
        checked_args = (*trusted, "--revocation-store", policy)
        checked = _cli(root, *checked_args)
        if (checked["authentication"] != expected | {"revocation_policy": "selected_local_store"}
                or checked["verdict"] != observed["verdict"] or checked["checks"] != observed["checks"]):
            raise ValueError("portable replay did not report the selected receiver policy")
        _cli(root, "revoke", run_id, "--evidence-dir", policy, "--reason", "synthetic receiver policy update")
        blocked = _cli(root, *checked_args, expected_exit=2)
        if (blocked.get("verdict") != "INCONCLUSIVE"
                or blocked["error"]["code"] != "PORTABLE_EVIDENCE_UNAVAILABLE"
                or "revoked" not in blocked["error"]["message"]):
            raise ValueError("the receiver's revocation did not block signed replay")
        unchecked = _cli(root, *trusted, "--offline")
        if unchecked["authentication"] != expected or unchecked["verdict"] != "ACCEPTED":
            raise ValueError("offline replay must continue to report the policy as unchecked")
    return expected | {
        "verdict": observed["verdict"], "wrong_signer_exit_code": 2,
        "receiver_policy": {"mode": "selected_local_store", "before_revocation": checked["verdict"],
                            "after_revocation": blocked["verdict"], "revoked_exit_code": 2,
                            "offline_after_revocation": unchecked["authentication"]["revocation_policy"]},
    }


def replay(root, expected_source, *, require_revocation=False, require_signature=False,
           source_version=None, receiver_version=None):
    demo = json.loads((root / "demo.json").read_bytes())
    cases = demo["cases"]
    if (demo.get("synthetic") is not True or demo.get("passed") is not True
            or tuple(case["expected"] for case in cases) != VERDICTS
            or tuple(case["verdict"] for case in cases) != VERDICTS):
        raise ValueError("handoff does not contain the three expected demo verdicts")
    run_ids = [case["run_id"] for case in cases]
    if (any(not isinstance(run_id, str) or re.fullmatch(r"[0-9a-f]{64}", run_id) is None for run_id in run_ids)
            or len(set(run_ids)) != len(VERDICTS)):
        raise ValueError("handoff requires three distinct evidence IDs")
    receiver = platform.system()
    if receiver == expected_source:
        raise ValueError("the handoff receiver must use the other operating system")
    results = []
    for code, case in enumerate(cases):
        run_id = case["run_id"]
        original = _cli(root, "inspect", run_id, *EVIDENCE)["manifest"]["result"]
        observed = _cli(root, "replay", run_id, *EVIDENCE, expected_exit=code)
        if (original["environment"]["system"] != expected_source or observed["environment"]["system"] != receiver
                or (source_version is not None and original["provenance"]["engine"] != source_version)
                or (receiver_version is not None and observed["provenance"]["engine"] != receiver_version)
                or observed["provenance"]["observer"] != "evidence-replay/v1"
                or observed["provenance"]["source_run_id"] != run_id
                or observed["verdict"] != case["verdict"]
                or [check for check in observed["checks"] if check["mandatory"]] != case["mandatory_checks"]
                or observed["snapshots"] != original["snapshots"]):
            raise ValueError(f"handoff replay changed {case['verdict']} evidence or provenance")
        results.append({"run_id": run_id, "verdict": case["verdict"], "exit_code": code})
    report = {"source_system": expected_source, "receiver_system": receiver, "cases": results,
              "corruption_controls": _check_corruption(root, run_ids[0])}
    if source_version is not None:
        report["source_version"] = source_version
    if receiver_version is not None:
        report["receiver_version"] = receiver_version
    if "revocation" in demo:
        revocation = _check_revocation(root, demo["revocation"], expected_source, source_version)
        if revocation["run_id"] in run_ids:
            raise ValueError("the revocation must refer to a separate evidence run")
        report["revoked_case"] = revocation
    elif require_revocation:
        raise ValueError("handoff is missing its revocation test")
    if (root / "signed").is_dir() or require_signature:
        report["signed_case"] = _check_signature(root, cases[0])
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    producer = commands.add_parser("produce")
    producer.add_argument("handoff", type=Path)
    signer = commands.add_parser("sign")
    signer.add_argument("handoff", type=Path)
    receiver = commands.add_parser("replay")
    receiver.add_argument("handoff", type=Path)
    receiver.add_argument("--source-system", required=True, choices=("Linux", "Darwin"))
    receiver.add_argument("--source-version")
    receiver.add_argument("--receiver-version")
    receiver.add_argument("--require-revocation", action="store_true")
    receiver.add_argument("--require-signature", action="store_true")
    args = parser.parse_args()
    try:
        if args.command == "produce":
            produce(args.handoff)
        elif args.command == "sign":
            sign(args.handoff)
        else:
            report = replay(args.handoff, args.source_system, require_revocation=args.require_revocation,
                            require_signature=args.require_signature, source_version=args.source_version,
                            receiver_version=args.receiver_version)
            print(json.dumps(report, indent=2))
        return 0
    except (ImportError, KeyError, StopIteration, TypeError, ValueError, OSError, subprocess.SubprocessError) as exc:
        print(f"demo handoff: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
