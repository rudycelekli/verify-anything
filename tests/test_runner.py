"""A defensive archive test suite and opt-in local Docker candidate fixtures."""

from dataclasses import replace
from io import BytesIO
import os
from pathlib import Path
import subprocess
import tarfile
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch
from uuid import uuid4

from verify_anything import VerifyAnythingError
from verify_anything.runner import (
    DockerCandidate,
    _CandidateFailure,
    _execute,
    _snapshot_archive,
    observe_candidate,
)
from verify_anything.snapshot import Snapshot


LIMITS = {"max_files": 16, "max_file_bytes": 1_024, "max_total_bytes": 4_096}


def artifact_archive(*items):
    buffer = BytesIO()
    with tarfile.open(fileobj=buffer, mode="w") as archive:
        root = tarfile.TarInfo(".")
        root.type = tarfile.DIRTYPE
        archive.addfile(root)
        for name, mode, content in items:
            entry = tarfile.TarInfo(name)
            entry.mode = mode
            if content is None:
                entry.type = tarfile.DIRTYPE
                archive.addfile(entry)
            elif isinstance(content, str):
                entry.type = tarfile.SYMTYPE
                entry.linkname = content
                archive.addfile(entry)
            else:
                entry.size = len(content)
                archive.addfile(entry, BytesIO(content))
    return buffer.getvalue()


class CandidateArchiveTests(unittest.TestCase):
    def test_regular_files_modes_and_empty_directories(self):
        payload = artifact_archive(("./empty", 0o750, None), ("./result.txt", 0o640, b"finished"))
        snapshot = _snapshot_archive(payload, LIMITS)
        self.assertEqual(snapshot.read("result.txt"), b"finished")
        self.assertEqual(snapshot.entries["result.txt"].mode, 0o640)
        self.assertEqual(snapshot.entries["empty"].mode, 0o750)
        self.assertEqual(_snapshot_archive(artifact_archive(), LIMITS).manifest(), {})

    def test_incomplete_or_unsupported_observations(self):
        cases = (
            artifact_archive(("./double//separator", 0o640, b"data")),
            artifact_archive(("./unlisted-parent/result", 0o640, b"data")),
            artifact_archive(("./duplicate", 0o640, b""), ("./duplicate", 0o640, b"")),
            artifact_archive(("./file.txt", 0o640, b""), ("./alias.txt", 0o777, "file.txt")),
            artifact_archive(("./oversize", 0o640, b"x" * 1_025)),
            artifact_archive(*((f"./item-{index}", 0o640, b"") for index in range(17))),
            artifact_archive(*((f"./item-{index}", 0o640, b"x" * 1_024) for index in range(5))),
            artifact_archive(("./a", 0o640, b"data"))[:1_025],
            artifact_archive() + b"unexpected trailing archive data",
        )
        for payload in cases:
            with self.subTest(size=len(payload)):
                with self.assertRaises((_CandidateFailure, VerifyAnythingError, tarfile.TarError)):
                    _snapshot_archive(payload, LIMITS)

    def test_invalid_initial_state_cannot_start_candidate(self):
        with patch.object(Path, "is_socket", return_value=True):
            candidate = DockerCandidate(
                "sha256:" + "1" * 64, Path("/absolute/docker"), Path("/absolute/docker.sock"),
                ("/bin/true",), "sha256:" + "2" * 64,
            )
            with self.assertRaisesRegex(VerifyAnythingError, "exact local"):
                replace(candidate, observer_image="alpine:latest")
            with self.assertRaisesRegex(VerifyAnythingError, "absolute executable"):
                replace(candidate, argv=("sh",))
        with TemporaryDirectory() as temporary, patch("verify_anything.runner._Docker") as docker:
            observation = observe_candidate(Path(temporary) / "absent", candidate=candidate, limits=LIMITS)
        docker.assert_not_called()
        self.assertIsNone(observation.before)
        self.assertIsNone(observation.after)
        self.assertEqual(observation.issue, "before_observation_incomplete")
        details = dict(observation.provenance)
        self.assertEqual(details["candidate_status"], "before_observation_incomplete")
        self.assertRegex(details["candidate_argv_sha256"], "^[0-9a-f]{64}$")
        self.assertRegex(details["candidate_config_sha256"], "^[0-9a-f]{64}$")

    def test_archive_transport_and_cleanup_failures_withhold_output(self):
        good_state = b'{"Status":"exited","Running":false,"OOMKilled":false,"Error":"","ExitCode":0}'
        mount = (b"123", b"0:123")
        inventory = (b"/out\0/out/proof\0", b"/out/proof\0", b"/out\0")
        for case, observed_inventory, reason in (
            ("changed-mount", inventory, "candidate_output_incomplete"),
            ("cleanup-failed", inventory, "candidate_cleanup_unconfirmed"),
            ("omitted-file", (b"/out\0/out/proof\0/out/extra\0", b"/out/proof\0/out/extra\0", b"/out\0"),
             "candidate_output_incomplete"),
            ("different-type", (b"/out\0/out/proof\0", b"", b"/out\0/out/proof\0"),
             "candidate_output_incomplete"),
            ("inventory-error", (subprocess.CalledProcessError(1, "find"),), "candidate_output_incomplete"),
        ):
            with self.subTest(case=case), TemporaryDirectory() as temporary:
                docker = Mock()
                archive = artifact_archive(("./proof", 0o640, b"artifact"))
                docker.read.side_effect = (*observed_inventory, archive)
                cleanups = []

                def command(verb, *args, **kwargs):
                    if verb == "inspect":
                        return good_state
                    if verb == "wait":
                        return b"0"
                    if verb == "rm" or (verb == "volume" and args[0] == "rm"):
                        cleanups.append((verb, args[-1]))
                        if case == "cleanup-failed" and args[-1].endswith("-exec"):
                            raise subprocess.CalledProcessError(1, verb)
                    return b""

                docker.call.side_effect = command
                final_mount = (b"999", b"0:999") if case == "changed-mount" else mount
                with (
                    patch.object(Path, "is_socket", return_value=True),
                    patch("verify_anything.runner._check_runtime"),
                    patch("verify_anything.runner._image_environment", return_value=[]),
                    patch("verify_anything.runner._holder_mount", side_effect=(mount, mount, final_mount)),
                ):
                    candidate = DockerCandidate(
                        "sha256:" + "1" * 64, Path("/absolute/docker"), Path("/absolute/docker.sock"),
                        ("/bin/true",), "sha256:" + "2" * 64,
                    )
                    output, issue = _execute(docker, Snapshot({}), candidate, LIMITS, Path(temporary))
                self.assertIsNone(output)
                self.assertEqual(issue, reason)
                self.assertEqual([verb for verb, _ in cleanups], ["rm", "rm", "volume"])
                self.assertTrue(cleanups[0][1].endswith("-exec"))
                self.assertTrue(cleanups[1][1].endswith("-holder"))


@unittest.skipUnless(os.environ.get("VERIFY_ANYTHING_RUNNER_IMAGE"), "local candidate image not configured")
class RunnerIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.image = os.environ["VERIFY_ANYTHING_RUNNER_IMAGE"]
        self.observer_image = os.getenv("VERIFY_ANYTHING_RUNNER_OBSERVER_IMAGE", self.image)
        self.docker = Path(os.environ["VERIFY_ANYTHING_DOCKER"])
        self.socket = Path(os.environ["VERIFY_ANYTHING_DOCKER_SOCKET"])
        work = TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.before = Path(work.name)
        (self.before / "input.txt").write_bytes(b"initial\n")
        (self.before / "input.txt").chmod(0o644)

    def run_fixture(self, argv, *, timeout=8):
        candidate = DockerCandidate(
            image=self.image, observer_image=self.observer_image, docker=self.docker, socket=self.socket,
            argv=argv, timeout_seconds=timeout, scratch_bytes=1_048_576,
        )
        fixture_id = uuid4()
        with patch("verify_anything.runner.uuid4", return_value=fixture_id):
            observation = observe_candidate(self.before, candidate=candidate, limits=LIMITS)
        label = f"label=verify-anything.runner=verify-anything-candidate-{fixture_id.hex}"
        for resource in (("container", "ls", "-aq"), ("volume", "ls", "-q")):
            checked = subprocess.run(
                [str(self.docker), "--host", f"unix://{self.socket}", *resource, "--filter", label],
                env={"PATH": "/usr/bin:/bin"}, capture_output=True, check=True, timeout=10,
            )
            self.assertEqual(checked.stdout, b"")
        return observation

    def test_isolated_candidate_and_independent_output(self):
        script = (
            '[ "$(id -u)" = 65534 ] || exit 2\n'
            '[ -z "${VERIFY_ANYTHING_HOST_MARKER-}" ] || exit 2\n'
            '[ "$(cat /before/input.txt)" = initial ] || exit 2\n'
            '[ ! -e /out/input.txt ] || exit 2\n'
            'if touch /before/blocked 2>/dev/null; then exit 2; fi\n'
            'if touch /blocked 2>/dev/null; then exit 2; fi\n'
            '[ ! -S /var/run/docker.sock ] || exit 2\n'
            '[ -z "$(ip route show default)" ] || exit 2\n'
            '[ -z "$(ip -6 route show default)" ] || exit 2\n'
            'df -Pk /out | awk \'NR == 2 {exit $2 == 1024 ? 0 : 1}\' || exit 2\n'
            'mkdir /out/empty && chmod 750 /out/empty || exit 2\n'
            'printf "settled\\n" > /out/result.txt && chmod 640 /out/result.txt'
        )
        old_umask = os.umask(0o077)
        try:
            with patch.dict(os.environ, {"VERIFY_ANYTHING_HOST_MARKER": "synthetic fixture"}):
                observation = self.run_fixture(("/bin/sh", "-c", script))
        finally:
            os.umask(old_umask)
        self.assertIsNone(observation.issue)
        self.assertEqual(observation.before.read("input.txt"), b"initial\n")
        self.assertEqual(observation.after.read("result.txt"), b"settled\n")
        self.assertEqual(observation.after.entries["result.txt"].mode, 0o640)
        self.assertEqual(observation.after.entries["empty"].mode, 0o750)
        self.assertEqual(list(self.before.iterdir()), [self.before / "input.txt"])
        details = dict(observation.provenance)
        self.assertEqual(details["candidate_status"], "completed")
        self.assertEqual(details["candidate_observer_image"], self.observer_image)

    def test_empty_nonzero_and_timeout_outcomes(self):
        completed = self.run_fixture(("/bin/true",))
        self.assertIsNone(completed.issue)
        self.assertEqual(completed.after.manifest(), {})
        for argv, wanted_issue, timeout in (
            (("/bin/sh", "-c", "printf marker > /out/temporary; exit 2"), "candidate_exit_nonzero", 8),
            (("/bin/sleep", "4"), "candidate_timeout", 1),
        ):
            with self.subTest(issue=wanted_issue):
                outcome = self.run_fixture(argv, timeout=timeout)
                self.assertEqual(outcome.issue, wanted_issue)
                self.assertIsNotNone(outcome.before)
                self.assertIsNone(outcome.after)
                self.assertEqual(dict(outcome.provenance)["candidate_status"], wanted_issue)

    def test_unsupported_output_node_prevents_complete_observation(self):
        outcome = self.run_fixture(("/bin/sh", "-c", "printf hello > /out/result; mkfifo /out/status.pipe"))
        self.assertEqual(outcome.issue, "candidate_output_incomplete")
        self.assertIsNotNone(outcome.before)
        self.assertIsNone(outcome.after)
