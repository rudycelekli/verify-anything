"""Offline benchmark tests with synthetic artifacts and no installed-package dependency."""

import argparse
from contextlib import redirect_stderr, redirect_stdout
from email.message import Message
from hashlib import sha256
from io import BytesIO, StringIO
import os
from pathlib import Path
import sys
from tarfile import TarInfo, open as open_archive
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from benchmarks.onboarding import (
    AttemptFailed, GitHubWheel, PinnedWheel, Trace, canonical, check_demo, check_demo_replay, check_installation,
    check_portable_replay, check_verdict, child_environment, evaluate, make_fixtures, pip_download_trace, timing,
)
from benchmarks.public_install_summary import summarize
from benchmarks.public_install_summary import main as public_install_summary_main
from benchmarks.public_install_archive import _stage_reports
from benchmarks.release_download_probe import _receive


class OnboardingTests(unittest.TestCase):
    def test_install_archive_rejects_noncanonical_and_incomplete_inventory(self):
        report = "1/published-smoke-ubuntu-24.04-3.12-attempt-1/install-replay.json"
        for names, count, problem in (
            ([report, report], 2, "duplicate"),
            ([report], 2, "retained report count"),
            ([report.replace("1/", "../", 1)], 1, "unexpected attempt archive member"),
            ([report.replace("3.12", "3.10")], 1, "unexpected attempt archive member"),
        ):
            with self.subTest(names=names, count=count), TemporaryDirectory() as temporary:
                buffer = BytesIO()
                with open_archive(fileobj=buffer, mode="w:gz") as archive:
                    for name in names:
                        member = TarInfo(name)
                        member.size = 2
                        archive.addfile(member, BytesIO(b"{}"))
                with self.assertRaisesRegex(ValueError, problem):
                    _stage_reports(buffer.getvalue(), Path(temporary), {"1"}, count)

    def test_public_pip_trace_retains_metadata_without_paths_or_tokens(self):
        expected, observed = "a" * 64, "b" * 64
        with TemporaryDirectory() as temporary:
            file = Path(temporary) / "pip.log"
            file.write_text(
                'timestamp https://github.com:443 "GET /public-wheel HTTP/1.1" 302 0\n'
                'timestamp https://release-assets.githubusercontent.com:443 "GET /path?token=fixture-secret HTTP/1.1" 200 214\n'
                'timestamp https://release-assets.githubusercontent.com:443 "GET /path?token=fixture-secret HTTP/1.1" 618 None\n'
                'timestamp Downloading https://github.com/wheel?token=fixture-secret (430 bytes)\n'
                'timestamp Downloading verify_anything-0.1.0a8-py3-none-any.whl (431 bytes)\n'
                'timestamp Downloading https://github.com/wheel (48 kB)\n'
                'timestamp Downloading https://example.org/private (99 bytes)\n'
                'timestamp https://example.org:443 "GET /private HTTP/1.1" 200 15\n'
                f'2026-12-01T10:32:04,755 Expected sha256 {expected}\n2026-12-01T10:32:04,755 Got {observed}\n'
            )
            report = pip_download_trace(file, expected)
            self.assertEqual(report["http_gets"], [
                {"host": "github.com", "status": 302, "content_length": 0},
                {"host": "release-assets.githubusercontent.com", "status": 200, "content_length": 214},
                {"host": "release-assets.githubusercontent.com", "status": 618, "content_length": None},
            ])
            self.assertEqual(report["reported_download_bytes"], [430, 431])
            self.assertEqual(report["hash_mismatch"], {"expected_sha256": expected, "observed_sha256": observed})
            for secret in (b"fixture-secret", b"/path", b"example.org"):
                self.assertNotIn(secret, canonical(report))
            self.assertIsNone(pip_download_trace(file, "c" * 64)["hash_mismatch"])

    def test_release_download_probe_classifies_expiry_without_recording_redirect_credentials(self):
        headers = Message()
        headers["Content-Type"] = "text/html; charset=utf-8"
        body = b"<html>jwt:expired</html>"
        response = SimpleNamespace(headers=headers, read=lambda _: body, getcode=lambda: 618,
                                   geturl=lambda: "https://release-assets.githubusercontent.com/path?token=fixture-token")
        report = _receive(response, "a" * 64)
        self.assertEqual(report["outcome"], "expired_redirect")
        self.assertEqual(report["response_host"], "release-assets.githubusercontent.com")
        self.assertEqual(report["body_sha256"], sha256(body).hexdigest())
        self.assertNotIn(b"fixture-token", canonical(report))
        self.assertNotIn(body, canonical(report))

    def test_public_install_summary_retains_failed_first_attempt_after_recovery(self):
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            wheel = GitHubWheel("example/verify-anything", "0.1.0a8", "a" * 64)
            install = {"version": "1", "install": [{
                "requested": True, "is_direct": True, "is_yanked": False,
                "metadata": {"name": "verify-anything", "version": wheel.version},
                "download_info": {"url": wheel.url, "archive_info": {"hashes": {"sha256": wheel.digest}}},
            }], "environment": {"platform_system": "Linux", "platform_machine": "x86_64",
                                 "python_full_version": "3.12.16"}}
            cases = [
                {"expected": verdict, "verdict": verdict, "run_id": digit * 64, "mandatory_checks": []}
                for digit, verdict in zip("abc", ("ACCEPTED", "REJECTED", "INCONCLUSIVE"), strict=True)
            ]
            steps = [{"name": name, "status": "PASS", "exit_code": 0}
                     for name in ("create_fresh_venv", "install_public_wheel", "first_cli_demo")]
            steps[-1]["stdout"] = canonical({"passed": True, "synthetic": True, "cases": cases}).decode()
            for code, case in enumerate(cases):
                verdict = case["verdict"]
                replay = {"verdict": verdict, "checks": [], "provenance": {
                    "observer": "evidence-replay/v1", "source_run_id": case["run_id"],
                }}
                steps.append({"name": f"replay_demo_{verdict.lower()}", "status": "PASS",
                              "exit_code": code, "stdout": canonical(replay).decode()})
            successful = {
                "passed": True, "pip_install_report": install, "environment": {"python": "3.12.16"},
                "steps": steps, "time_to_first_demo_replay_ns": 500_000_000, "duration_ns": 650_000_000,
            }
            failed = {"passed": False, "steps": [{"name": "install_public_wheel", "status": "FAIL",
                                                  "stderr": "THESE PACKAGES DO NOT MATCH THE HASHES"}]}
            header = {"core_wheel": wheel.describe(), "host": {"system": "Linux", "machine": "x86_64",
                                                              "benchmark_python": "3.12.16"}}
            traced = failed | {"steps": [{"name": "install_public_wheel", "status": "FAIL"}],
                               "public_download_trace": {"hash_mismatch": {"expected_sha256": wheel.digest,
                                                                          "observed_sha256": "c" * 64}}}
            for number, result in ((1, failed), (2, traced), (3, successful)):
                folder = root / f"published-smoke-ubuntu-24.04-3.12-attempt-{number}"
                folder.mkdir()
                (folder / "install-replay.json").write_bytes(canonical(header | {
                    "passed": result["passed"], "attempts": [result], "first_demo_replay": timing([500_000_000]),
                }))
            summary = summarize(root, wheel, "b" * 64)
            self.assertEqual((summary["first_attempt_passed"], summary["latest_attempt_passed"],
                              summary["recovered_after_failure"], summary["first_attempt_unobserved"]), (0, 1, 1, 15))
            configuration = next(row for row in summary["configurations"] if row["attempt_history"])
            self.assertTrue(configuration["attempt_history"][0]["wheel_hash_mismatch"])
            self.assertEqual(configuration["attempt_history"][1]["observed_wheel_sha256"], "c" * 64)
            self.assertEqual(configuration["time_to_first_replay_ms"], 500)

            payload = canonical(summary) + b"\n"
            out = root / "verified-summary.json"
            argv = [
                "public_install_summary", "--root", str(root), "--out", str(out),
                "--repository", wheel.repository, "--version", wheel.version,
                "--wheel-sha256", wheel.digest, "--source-sha256", "b" * 64,
                "--expected-summary-sha256",
            ]
            with patch.object(sys, "argv", [*argv, "d" * 64]), redirect_stderr(StringIO()) as diagnostic:
                self.assertEqual(public_install_summary_main(), 2)
            self.assertIn("summary SHA-256 differs", diagnostic.getvalue())
            self.assertFalse(out.exists())
            with patch.object(sys, "argv", [*argv, sha256(payload).hexdigest()]), redirect_stdout(StringIO()):
                self.assertEqual(public_install_summary_main(), 1)
            self.assertEqual(out.read_bytes(), payload)

            source = folder / "install-replay.json"
            valid = header | {"passed": True, "attempts": [successful], "first_demo_replay": timing([500_000_000])}
            missing = successful | {"steps": steps[:-1]}
            wrong_id = steps[-2] | {"stdout": steps[-2]["stdout"].replace("b" * 64, "a" * 64)}
            mismatched = successful | {"steps": [*steps[:-2], wrong_id, steps[-1]]}
            wrong_exit = successful | {"steps": [*steps[:-1], steps[-1] | {"exit_code": 0}]}
            for label, altered in {
                "missing replay": valid | {"attempts": [missing]},
                "wrong receipt identity": valid | {"attempts": [mismatched]},
                "wrong exit code": valid | {"attempts": [wrong_exit]},
                "changed timing": valid | {"first_demo_replay": timing([450_000_000])},
            }.items():
                with self.subTest(label=label):
                    source.write_bytes(canonical(altered))
                    with self.assertRaisesRegex(ValueError, "invalid successful public replay"):
                        summarize(root, wheel, "b" * 64)

    def test_wheel_and_staging_bind_exact_bytes(self):
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            supplied = root / "example.whl"
            supplied.write_bytes(b"synthetic pinned wheel identity")
            digest = sha256(supplied.read_bytes()).hexdigest()
            wheel = PinnedWheel.read(supplied, digest)
            supplied.write_bytes(b"source drift after pinning")
            target = root / "staging"
            target.mkdir()
            staged = wheel.stage(target)
            self.assertEqual(staged.read_bytes(), b"synthetic pinned wheel identity")
            self.assertEqual(sha256(staged.read_bytes()).hexdigest(), digest)
            with self.assertRaisesRegex(ValueError, "SHA-256 mismatch"):
                PinnedWheel.read(supplied, digest)
            with self.assertRaises(FileExistsError):
                wheel.stage(target)

    def test_code_import_or_index_environment_cannot_leak_into_child(self):
        with TemporaryDirectory() as temporary, patch.dict(os.environ, {
            "PIP_INDEX_URL": "https://example.invalid/", "PIP_EXTRA_INDEX_URL": "https://example.invalid/",
            "PYTHONPATH": "/outside-source", "VIRTUAL_ENV": "/old-venv", "HTTP_PROXY": "old-proxy",
        }):
            directory = Path(temporary)
            env = child_environment(directory)
            for key in ("PYTHONPATH", "VIRTUAL_ENV", "HTTP_PROXY", "PIP_INDEX_URL", "PIP_EXTRA_INDEX_URL"):
                self.assertNotIn(key, env)
            self.assertEqual(env["PIP_NO_INDEX"], "1")
            self.assertEqual(env["PIP_CONFIG_FILE"], os.devnull)
            self.assertEqual(Path(env["HOME"]), directory / "home")

    def test_process_failures_keep_stdout_stderr_and_expected_exit(self):
        with TemporaryDirectory() as temporary:
            directory = Path(temporary)
            trace = Trace(directory, child_environment(directory))
            with self.assertRaises(AttemptFailed):
                trace.command("fixture", [
                    sys.executable, "-I", "-c",
                    "import sys; print('fixture out'); print('fixture err', file=sys.stderr); sys.exit(2)",
                ])
            row = trace.steps[0]
            self.assertEqual(row["status"], "FAIL")
            self.assertEqual(row["exit_code"], 2)
            self.assertEqual(row["stdout"], "fixture out\n")
            self.assertEqual(row["stderr"], "fixture err\n")

    def test_preflight_digest_failure_does_not_start_installation(self):
        with TemporaryDirectory() as temporary:
            source = Path(temporary) / "broken.whl"
            source.write_bytes(b"synthetic content")
            args = argparse.Namespace(wheel=source, github_release=None, wheel_sha256="0" * 64, version="0.1.0a5", runs=5,
                                      python=Path(sys.executable), signing_wheel=[], replay_demo=False)
            with patch("benchmarks.onboarding.exercise") as exercise:
                report = evaluate(args)
            exercise.assert_not_called()
            self.assertFalse(report["passed"])
            self.assertIn("SHA-256 mismatch", report["preflight_error"])
            self.assertEqual(report["attempts"], [])

    def test_public_install_report_binds_the_direct_url_and_digest(self):
        wheel = GitHubWheel("example/verify-anything", "0.1.0a8", "a" * 64)
        self.assertEqual(wheel.url, "https://github.com/example/verify-anything/releases/download/"
                                   "v0.1.0a8/verify_anything-0.1.0a8-py3-none-any.whl")
        with self.assertRaises(ValueError):
            GitHubWheel("example/../demo", wheel.version, wheel.digest)
        entry = {
            "requested": True, "is_direct": True, "is_yanked": False,
            "metadata": {"name": "verify-anything", "version": wheel.version},
            "download_info": {"url": wheel.url, "archive_info": {"hashes": {"sha256": wheel.digest}}},
        }
        report = {"version": "1", "install": [entry]}
        with TemporaryDirectory() as temporary:
            path = Path(temporary) / "pip.json"
            path.write_bytes(canonical(report))
            self.assertEqual(wheel.check_install_report(path), report)
            entry["download_info"]["archive_info"]["hashes"]["sha256"] = "b" * 64
            path.write_bytes(canonical(report))
            with self.assertRaisesRegex(ValueError, "approved GitHub wheel"):
                wheel.check_install_report(path)

    def test_semantic_controls_and_result_identity(self):
        with TemporaryDirectory() as temporary:
            contract, cases, digest = make_fixtures(Path(temporary) / "fixture")
            self.assertEqual(sha256(contract.read_bytes().rstrip()).hexdigest(), digest)
            self.assertEqual(set(cases), {"ACCEPTED", "REJECTED", "INCONCLUSIVE"})
            self.assertTrue((cases["ACCEPTED"][1] / "receipt.txt").is_file())
            self.assertFalse((cases["INCONCLUSIVE"][1] / "receipt.txt").exists())
            self.assertNotEqual(
                (cases["ACCEPTED"][1] / "result.json").read_bytes(),
                (cases["REJECTED"][1] / "result.json").read_bytes(),
            )
        good = {"verdict": "ACCEPTED", "contract": {"sha256": digest}, "run_id": "a" * 64}
        self.assertEqual(check_verdict(canonical(good), "ACCEPTED", digest, original=True), good)
        with self.assertRaisesRegex(ValueError, "contract identity"):
            check_verdict(canonical(good), "ACCEPTED", "c" * 64, original=True)
        with self.assertRaisesRegex(ValueError, "evidence run ID"):
            check_verdict(canonical({**good, "run_id": "wrong"}), "ACCEPTED", digest, original=True)

    def test_installed_versions_and_timing_denominators_are_checked(self):
        valid = {
            "version": "0.1.0a5", "module_version": "0.1.0a5",
            "distributions": {"verify-anything": "0.1.0a5"},
        }
        self.assertEqual(check_installation(canonical(valid), "0.1.0a5"), valid)
        with self.assertRaisesRegex(ValueError, "version differs"):
            check_installation(canonical({**valid, "module_version": "0.1.0a4"}), "0.1.0a5")
        self.assertEqual(timing([0, 1_000_000, 2_000_000, 3_000_000, 200_000_000]), {
            "samples": 5, "p50_ms": 2.0, "p95_ms": 200.0,
        })
        self.assertEqual(timing([]), {"samples": 0, "p50_ms": None, "p95_ms": None})

    def test_demo_output_uses_independently_expected_verdicts(self):
        demo = {
            "synthetic": True, "passed": True,
            "cases": [
                {"expected": verdict, "verdict": verdict}
                for verdict in ("ACCEPTED", "REJECTED", "INCONCLUSIVE")
            ],
        }
        check_demo(canonical(demo))
        demo["cases"][2] = {"expected": "ACCEPTED", "verdict": "ACCEPTED"}
        with self.assertRaisesRegex(ValueError, "intended outcomes"):
            check_demo(canonical(demo))

    def test_demo_evidence_benchmark_requires_distinct_ids_and_replayed_checks(self):
        demo = {"synthetic": True, "passed": True, "cases": [
            {"expected": verdict, "verdict": verdict, "run_id": digit * 64, "mandatory_checks": []}
            for verdict, digit in zip(("ACCEPTED", "REJECTED", "INCONCLUSIVE"), "abc")
        ]}
        self.assertEqual(check_demo(canonical(demo), with_evidence=True), demo)
        case = demo["cases"][0]
        provenance = {"observer": "evidence-replay/v1", "source_run_id": case["run_id"]}
        replay = {"verdict": "ACCEPTED", "provenance": provenance, "checks": []}
        check_demo_replay(canonical(replay), case)
        for altered in (
            {"provenance": {**provenance, "source_run_id": "b" * 64}},
            {"checks": [{"id": "extra", "mandatory": True}]},
            {"verdict": "INCONCLUSIVE"},
        ):
            with self.subTest(altered=altered), self.assertRaisesRegex(ValueError, "changed its original"):
                check_demo_replay(canonical(replay | altered), case)
        demo["cases"][1]["run_id"] = case["run_id"]
        with self.assertRaisesRegex(ValueError, "distinct evidence run IDs"):
            check_demo(canonical(demo), with_evidence=True)

    def test_portable_receipt_requires_exact_algorithm_signer_run_and_scope(self):
        run_id, signer, identity = "a" * 64, "b" * 64, "c" * 64
        authentication = {
            "algorithm": "Ed25519", "run_id": run_id, "key_sha256": signer,
            "revocation_policy": "unchecked",
        }
        result = {
            "verdict": "ACCEPTED", "contract": {"sha256": identity},
            "provenance": {"observer": "evidence-replay/v1"}, "authentication": authentication,
        }
        check_portable_replay(canonical(result), run_id, signer, identity)
        for altered in (
            {field: value for field, value in authentication.items() if field != "algorithm"},
            authentication | {"algorithm": "unexpected"},
            authentication | {"run_id": "d" * 64},
            authentication | {"key_sha256": "d" * 64},
            authentication | {"revocation_policy": "selected_local_store"},
        ):
            with self.subTest(authentication=altered), self.assertRaisesRegex(ValueError, "algorithm"):
                check_portable_replay(canonical(result | {"authentication": altered}), run_id, signer, identity)


if __name__ == "__main__":
    unittest.main()
