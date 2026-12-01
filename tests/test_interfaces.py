"""Exercise public interfaces with the published example contracts."""

from __future__ import annotations

import importlib.util
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

from examples.external_checker import NOTICE_CHECKER, notice_contract
from verify_anything import Contract, EvidenceStore, __version__, verify
from verify_anything.cli import main


EXAMPLE = Path(__file__).resolve().parents[1] / "examples" / "software"


def verification_arguments(after: Path) -> list[str]:
    return [
        "verify",
        str(EXAMPLE / "contract.json"),
        "--before",
        str(EXAMPLE / "before"),
        "--after",
        str(after),
    ]


def cli(*arguments: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "verify_anything.cli", *arguments],
        capture_output=True,
        text=True,
        timeout=20,
        check=False,
    )


class CliTests(unittest.TestCase):
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.store = self.root / "evidence"

    def test_validate_help_and_invalid_invocation(self) -> None:
        self.assertEqual(cli("--help").returncode, 0)
        version = cli("--version")
        self.assertEqual(version.returncode, 0, version.stderr)
        self.assertEqual(version.stdout.strip(), f"verify-anything {__version__}")
        self.assertEqual(cli("verify").returncode, 3)
        self.assertEqual(cli("unknown").returncode, 3)
        self.assertEqual(cli("inspect", "invalid", "--evidence-dir", str(self.store)).returncode, 3)
        good = cli("validate", str(EXAMPLE / "contract.json"))
        self.assertEqual(good.returncode, 0, good.stderr)
        self.assertEqual(json.loads(good.stdout), {"valid": True})
        bad_contract = self.root / "bad-contract.json"
        bad_contract.write_text("{}", encoding="utf-8")
        bad = cli("validate", str(bad_contract))
        self.assertEqual(bad.returncode, 3, bad.stderr)
        self.assertEqual(json.loads(bad.stdout)["error"]["code"], "INVALID_CONTRACT")

    def test_check_exit_statuses(self) -> None:
        cases = (
            (EXAMPLE / "after", 0, "ACCEPTED"),
            (EXAMPLE / "before", 1, "REJECTED"),
            (self.root / "missing", 2, "INCONCLUSIVE"),
        )
        for after, expected_exit, expected_verdict in cases:
            with self.subTest(expected_verdict=expected_verdict):
                completed = cli(*verification_arguments(after))
                self.assertEqual(completed.returncode, expected_exit, completed.stderr)
                self.assertEqual(json.loads(completed.stdout)["verdict"], expected_verdict)

    def test_cli_uses_exact_sdk_serialization(self) -> None:
        result = verify(
            Contract.load(EXAMPLE / "contract.json"),
            before=EXAMPLE / "before",
            after=EXAMPLE / "after",
        )
        stream = io.StringIO()
        with patch("verify_anything.cli.verify", return_value=result), redirect_stdout(stream):
            self.assertEqual(main(verification_arguments(EXAMPLE / "after")), 0)
        self.assertEqual(json.loads(stream.getvalue()), result.to_dict())

    def test_evidence_round_trip(self) -> None:
        verified = cli(*verification_arguments(EXAMPLE / "after"), "--evidence-dir", str(self.store))
        self.assertEqual(verified.returncode, 0, verified.stderr)
        run_id = json.loads(verified.stdout)["run_id"]
        self.assertRegex(run_id, r"^[0-9a-f]{64}$")
        inspected = cli("inspect", run_id, "--evidence-dir", str(self.store))
        self.assertEqual(inspected.returncode, 0, inspected.stderr)
        payload = json.loads(inspected.stdout)
        self.assertEqual(payload, {
            "run_id": run_id,
            "manifest": EvidenceStore(self.store).read(run_id),
            "revocation": None,
        })
        replayed = cli("replay", run_id, "--evidence-dir", str(self.store))
        self.assertEqual(replayed.returncode, 0, replayed.stderr)
        self.assertEqual(json.loads(replayed.stdout)["verdict"], "ACCEPTED")
        revoked = cli("revoke", run_id, "--evidence-dir", str(self.store), "--reason", "Oracle review")
        self.assertEqual(revoked.returncode, 0, revoked.stderr)
        inspected = cli("inspect", run_id, "--evidence-dir", str(self.store))
        self.assertEqual(inspected.returncode, 0, inspected.stderr)
        self.assertEqual(json.loads(inspected.stdout), {
            **payload,
            "revocation": json.loads(revoked.stdout),
        })
        replay_after_revocation = cli("replay", run_id, "--evidence-dir", str(self.store))
        self.assertEqual(replay_after_revocation.returncode, 2, replay_after_revocation.stderr)
        self.assertEqual(json.loads(replay_after_revocation.stdout)["verdict"], "INCONCLUSIVE")

    def test_storage_failure_cannot_promote_an_acceptance(self) -> None:
        self.store.write_text("A file occupies the requested store path.", encoding="utf-8")
        completed = cli(*verification_arguments(EXAMPLE / "after"), "--evidence-dir", str(self.store))
        self.assertEqual(completed.returncode, 2, completed.stderr)
        payload = json.loads(completed.stdout)
        self.assertEqual(payload["verdict"], "INCONCLUSIVE")
        self.assertEqual(payload["error"]["code"], "EVIDENCE_WRITE_FAILED")
        self.assertIn("already exists", payload["error"]["message"])
        self.assertNotIn("run_id", payload)
        self.assertEqual(self.store.read_text(encoding="utf-8"), "A file occupies the requested store path.")

    def test_evidence_storage_cannot_change_observed_state(self) -> None:
        after = self.root / "candidate"
        after.mkdir()
        artifact = after / "settings.json"
        artifact.write_bytes((EXAMPLE / "after" / "settings.json").read_bytes())
        store = after / "nested" / "evidence"
        completed = cli(*verification_arguments(after), "--evidence-dir", str(store))
        self.assertEqual(completed.returncode, 3, completed.stderr)
        self.assertEqual(json.loads(completed.stdout)["error"]["code"], "INVALID_EVIDENCE_DIRECTORY")
        self.assertEqual(list(after.iterdir()), [artifact])


class ExternalCheckerTests(unittest.TestCase):
    def test_registered_checker_observes_frozen_state(self) -> None:
        cases = (
            (b"Release notice\r\n", "ACCEPTED"),
            (b"Other notice\n", "REJECTED"),
            (b"\xff", "INCONCLUSIVE"),
            (None, "INCONCLUSIVE"),
        )
        for content, verdict in cases:
            with self.subTest(verdict=verdict), tempfile.TemporaryDirectory() as temporary:
                before = Path(temporary, "before")
                after = Path(temporary, "after")
                before.mkdir()
                after.mkdir()
                if content is not None:
                    (after / "NOTICE.txt").write_bytes(content)
                result = verify(
                    notice_contract("Release notice"),
                    before=before,
                    after=after,
                    checkers={"notice_heading": NOTICE_CHECKER},
                )
                self.assertEqual(result.verdict, verdict)


@unittest.skipUnless(importlib.util.find_spec("mcp"), "optional MCP extra is not installed")
class McpTests(unittest.IsolatedAsyncioTestCase):
    async def test_stdio_can_read_and_replay_scoped_evidence(self) -> None:
        from mcp import Client, StdioServerParameters

        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            store = EvidenceStore(directory)
            run_id = store.write(verify(
                Contract.load(EXAMPLE / "contract.json"),
                before=EXAMPLE / "before",
                after=EXAMPLE / "after",
            ))
            prior_paths = sorted(directory.rglob("*"))
            pythonpath = os.environ.get("PYTHONPATH")
            client_args = StdioServerParameters(
                command=sys.executable,
                args=["-m", "verify_anything.cli", "mcp", "--evidence-dir", str(directory)],
                env={"PYTHONPATH": pythonpath} if pythonpath else None,
            )
            async with Client(client_args, read_timeout_seconds=10) as client:
                tools = (await client.list_tools()).tools
                self.assertEqual(
                    {tool.name for tool in tools},
                    {"get_evidence_manifest", "verify_evidence_replay"},
                )
                for tool in tools:
                    self.assertTrue(tool.annotations.read_only_hint)
                    self.assertEqual(set(tool.input_schema["properties"]), {"run_id"})
                evidence = await client.call_tool("get_evidence_manifest", {"run_id": run_id})
                self.assertFalse(evidence.is_error)
                self.assertEqual(evidence.structured_content, {
                    "run_id": run_id,
                    "manifest": store.read(run_id),
                    "revocation": None,
                })
                replay = await client.call_tool("verify_evidence_replay", {"run_id": run_id})
                self.assertFalse(replay.is_error)
                self.assertEqual(replay.structured_content["verdict"], "ACCEPTED")
                absent = await client.call_tool("get_evidence_manifest", {"run_id": "a" * 64})
                self.assertTrue(absent.is_error)
                malformed = await client.call_tool("verify_evidence_replay", {"run_id": "invalid"})
                self.assertTrue(malformed.is_error)
                self.assertEqual(sorted(directory.rglob("*")), prior_paths)
                event = store.revoke(run_id, "Oracle review")
                status = await client.call_tool("get_evidence_manifest", {"run_id": run_id})
                self.assertFalse(status.is_error)
                self.assertEqual(status.structured_content["revocation"], event)
                self.assertEqual(status.structured_content["manifest"], evidence.structured_content["manifest"])
                replay_after_revocation = await client.call_tool("verify_evidence_replay", {"run_id": run_id})
                self.assertTrue(replay_after_revocation.is_error)


if __name__ == "__main__":
    unittest.main()
