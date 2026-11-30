"""Opt-in integration with a local Docker daemon and preloaded trusted POSIX image."""

import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from verify_anything import Contract, Verdict, VerifyAnythingError, verify
from verify_anything.shell import docker_shell_checker
from verify_anything.checks import CheckContext
from verify_anything.snapshot import Snapshot


class ShellCheckerTests(unittest.TestCase):
    def test_cancellation_attempts_cleanup(self):
        calls = []

        def call(argv, **kwargs):
            verb = argv[5]
            calls.append(verb)
            if verb == "wait":
                raise KeyboardInterrupt
            return subprocess.CompletedProcess(argv, 0, stdout=b"{}")

        with patch.object(Path, "is_socket", return_value=True):
            checker = docker_shell_checker(
                b"exit 0", image="sha256:" + "1" * 64,
                docker=Path("/absolute/docker"), socket=Path("/absolute/docker.sock"),
            )
        context = CheckContext(Snapshot({}), Snapshot({}))
        with patch("verify_anything.shell.subprocess.run", side_effect=call):
            with self.assertRaises(KeyboardInterrupt):
                checker.evaluate(context, {})
        self.assertEqual(calls, ["image", "create", "start", "wait", "rm"])

    def test_mutable_image_reference_is_invalid(self):
        with self.assertRaisesRegex(VerifyAnythingError, "exact local image"):
            docker_shell_checker(
                b"exit 0", image="alpine:latest",
                docker=Path("/absolute/docker"), socket=Path("/absolute/docker.sock"),
            )

    @unittest.skipUnless(os.environ.get("VERIFY_ANYTHING_SHELL_IMAGE"), "local shell image not configured")
    def test_observed_snapshot_and_container_boundaries(self):
        image = os.environ["VERIFY_ANYTHING_SHELL_IMAGE"]
        docker = Path(os.environ["VERIFY_ANYTHING_DOCKER"])
        socket = Path(os.environ["VERIFY_ANYTHING_DOCKER_SOCKET"])
        contract = Contract.from_dict({
            "schema_version": 1, "id": "shell-test", "version": "1", "family": "filesystem",
            "risk": "medium", "allowed_changes": ["proof"],
            "checks": [{"id": "shell", "type": "shell", "mandatory": True, "params": {}}],
        })
        cases = [
            (
                b'[ "$(id -u)" = 65534 ] || exit 2\n'
                b'[ "$(cat "$2/proof")" = hello ] || exit 2\n'
                b'test ! -e "$1/proof" || exit 2\n'
                b'if touch "$2/unexpected" 2>/dev/null; then exit 2; fi\n'
                b'if touch /unexpected 2>/dev/null; then exit 2; fi\n'
                b'routes=$(ip route show default) || exit 2\n'
                b'ipv6=$(ip -6 route show default) || exit 2\n'
                b'[ -z "$routes" ] && [ -z "$ipv6" ]',
                Verdict.ACCEPTED, "script_passed",
            ),
            (b"exit 1", Verdict.REJECTED, "script_failed"),
            (b"exit 2", Verdict.INCONCLUSIVE, "script_inconclusive"),
            (b"sleep 5", Verdict.INCONCLUSIVE, "script_timeout"),
        ]
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            before, after = root / "before", root / "after"
            before.mkdir()
            after.mkdir()
            (after / "proof").write_text("hello\n")
            for script, verdict, reason in cases:
                with self.subTest(script=script):
                    checker = docker_shell_checker(
                        script, image=image, socket=socket, docker=docker, timeout_seconds=2,
                    )
                    result = verify(contract, before=before, after=after, checkers={"shell": checker})
                    self.assertIs(result.verdict, verdict)
                    self.assertEqual(result.checks[-1].code, reason)
            self.assertEqual(sorted(path.name for path in after.iterdir()), ["proof"])
