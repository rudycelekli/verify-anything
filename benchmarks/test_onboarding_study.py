"""Synthetic tests for frozen cohorts and first-use evidence accounting."""

from datetime import datetime, timedelta, timezone
from fcntl import LOCK_EX, flock
from pathlib import Path
import platform
from shutil import copytree
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from uuid import UUID
from zipfile import ZipFile

from verify_anything import EvidenceStore, VerifyAnythingError, __version__
from verify_anything.common import read_json, sha256
from verify_anything.demo import run_demo

from benchmarks.onboarding_intake import _stage_bundle, intake, intake_archive
from benchmarks.onboarding_review import CHECKS, record
from benchmarks.onboarding_study import (
    _capture_draft, _evaluate_loaded, capture_observations, extend_plan, freeze_plan, inspect_plan,
    inspect_progress, prepare_session, score,
)
from benchmarks.release_studies import write_status
from benchmarks.reviewer_manifest import write_document


class OnboardingStudyTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.platform = {"Linux": "Linux", "Darwin": "macOS"}[platform.system()]
        self.architecture = "arm64" if platform.machine() in ("arm64", "aarch64") else "x86_64"
        self.wheel_sha = "a" * 64

    def attempt(self, participant, *, verdict="ACCEPTED", **overrides):
        start = datetime.now(timezone.utc).isoformat()
        store = EvidenceStore(self.root / "evidence" / participant)
        demo = run_demo(store=store)
        run_id = next(row["run_id"] for row in demo["cases"] if row["verdict"] == verdict)
        return {"participant": participant, "status": "completed", "assisted": False, "elapsed_seconds": 300,
                "python": platform.python_version(), "wheel_sha256": self.wheel_sha, "run_id": run_id,
                "started_at": start} | overrides

    def installation(self, participant, environment=None, *, url="file:///tmp/test.whl", direct=True):
        directory = self.root / "install-reports"
        directory.mkdir(exist_ok=True)
        return write_document(directory / f"{participant}.json", {
            "version": "1",
            "install": [{
                "metadata": {"name": "verify-anything", "version": __version__},
                "requested": True,
                "is_yanked": False,
                "is_direct": direct,
                "download_info": {"url": url, "archive_info": {"hashes": {"sha256": self.wheel_sha}}},
            }],
            "environment": environment or {
                "python_full_version": platform.python_version(), "platform_system": platform.system(),
                "platform_machine": platform.machine(),
            },
        })

    def replay_output(self, row, **overrides):
        participant = row["participant"]
        store = EvidenceStore(self.root / "evidence" / participant)
        directory = self.root / "replay-outputs"
        directory.mkdir(exist_ok=True)
        pin = write_document(directory / f"{participant}.json", store.replay(row["run_id"]).to_dict() | overrides)
        return row | {"replay_output_sha256": pin, "finished_at": datetime.now(timezone.utc).isoformat()}

    def write_plan(self, path, roster, classification, *, version=4, source=None, architectures=None):
        wheel = {"path": "test.whl", "sha256": self.wheel_sha}
        if source is not None:
            wheel["public_source"] = source
        return write_document(self.root / path, {
            "schema_version": version, "study_id": "synthetic", "classification": classification,
            "delivery_route": "supplied-wheel" if source is None else "public-download", "wheel": wheel,
            "roster": [{"participant": name, "platform": self.platform} |
                       ({"architecture": (architectures or {}).get(name, self.architecture)} if version == 4 else {})
                       for name in roster],
        })

    def report(self, roster, rows, *, classification="synthetic-validation", plan_sha=None):
        if plan_sha is None:
            plan_sha = self.write_plan("plan.json", roster, classification, version=2)
        rows_sha = write_document(self.root / "observations.json", rows)
        with patch("benchmarks.onboarding_study.verify_installed_wheel"):
            score(self.root, plan="plan.json", plan_sha=plan_sha, observations="observations.json",
                  observations_sha=rows_sha, out="report.json")
        return read_json((self.root / "report.json").read_bytes())

    def test_keeps_all_preregistered_outcomes_in_denominator(self):
        rows = [
            self.attempt("on-time"), self.attempt("late", elapsed_seconds=300.01),
            self.attempt("assisted", assisted=True), self.attempt("rejected", verdict="REJECTED"),
            self.attempt("wrong-wheel", wheel_sha256="b" * 64), self.attempt("wrong-python", python="0"),
            {"participant": "abandoned", "status": "abandoned", "elapsed_seconds": 30, "assisted": False,
             "python": None, "wheel_sha256": None, "run_id": None, "failure_stage": "install"},
        ]
        report = self.report([row["participant"] for row in rows] + ["unobserved"], rows)
        result = report["platforms"][self.platform]
        self.assertEqual(result["attempts_preregistered"], 8)
        self.assertEqual(result["success_rate"], 1 / 8)
        self.assertEqual(result["outcomes"], {"success": 1, "late": 1, "assisted": 1, "replay_unverified": 2,
                                              "wheel_mismatch": 1, "abandoned": 1, "missing": 1})
        self.assertEqual(result["failure_stages"], {"install": 1})
        self.assertFalse(report["targets_met"])
        self.assertFalse(report["independence_verified"])

    def test_intake_keeps_only_the_accepted_bundle_and_scores_it_with_original_reports(self):
        self.write_plan("draft.json", ["fixture"], "synthetic-validation")
        (self.root / "protocol.md").write_bytes(b"Private handoff rehearsal")
        source = self.root / "handoff"
        source.mkdir()
        with patch("benchmarks.onboarding_study.verify_installed_wheel"):
            plan = freeze_plan(self.root, draft="draft.json", protocol="protocol.md", out="plan.json")
            progress_inputs = {"plan": "plan.json", "plan_sha": plan}
            self.assertEqual(inspect_progress(self.root, **progress_inputs)["platforms"][self.platform]["preview_outcomes"],
                             {"awaiting_session": 1})
            original = self.replay_output(self.attempt("fixture"))
            self.installation("fixture")
            (self.root / "install-reports/fixture.json").rename(source / "install.json")
            (self.root / "replay-outputs/fixture.json").rename(source / "replay.json")
            (self.root / "evidence/fixture").rename(source / "demo-evidence")
            args = dict(plan="plan.json", plan_sha=plan, participant="fixture", source=source)
            recovery = {key: value for key, value in args.items() if key != "source"}
            with self.assertRaisesRegex(VerifyAnythingError, "no published handoff"):
                intake(self.root, **recovery)
            self.assertFalse((self.root / "intake").exists())
            report = (source / "install.json").read_bytes()
            mislabeled = read_json(report)
            mislabeled["install"][0]["download_info"]["archive_info"]["hashes"]["sha256"] = "b" * 64
            (source / "install.json").unlink()
            write_document(source / "install.json", mislabeled)
            with self.assertRaisesRegex(VerifyAnythingError, "pip report differs"):
                intake(self.root, **args)
            saved = self.root / "intake/fixture"
            self.assertFalse(saved.exists())
            (source / "install.json").write_bytes(report)
            with patch("benchmarks.onboarding_intake._stage_bundle", side_effect=OSError("interrupted handoff")):
                with self.assertRaisesRegex(OSError, "interrupted handoff"):
                    intake(self.root, **args)
            self.assertFalse(saved.exists())
            from benchmarks.onboarding_intake import _stage_bundle, sync_directory

            withdrawing = self.root / "withdrawn-handoff"
            copytree(source, withdrawing)

            def withdraw_after_stage(*stage_args):
                _stage_bundle(*stage_args)
                EvidenceStore(withdrawing / "demo-evidence").revoke(original["run_id"], "synthetic withdrawal")

            with patch("benchmarks.onboarding_intake._stage_bundle", side_effect=withdraw_after_stage):
                with self.assertRaisesRegex(VerifyAnythingError, "handoff evidence run has been revoked"):
                    intake(self.root, **(args | {"source": withdrawing}))
            self.assertFalse(saved.exists())

            def pack(name, directory):
                transfer = self.root / name
                with ZipFile(transfer, "w") as archive:
                    for path in sorted(directory.rglob("*")):
                        archive.write(path, path.relative_to(directory))
                return transfer

            bundle = pack("handoff.zip", source)
            bundle_sha = sha256(bundle.read_bytes())
            with self.assertRaisesRegex(VerifyAnythingError, "ZIP size or SHA-256 differs"):
                intake_archive(self.root, **recovery, archive=bundle, archive_sha="0" * 64)
            revoked = pack("withdrawn.zip", withdrawing)
            with self.assertRaisesRegex(VerifyAnythingError, "revoked"):
                intake_archive(self.root, **recovery, archive=revoked, archive_sha=sha256(revoked.read_bytes()))
            unexpected = pack("unexpected.zip", source)
            with ZipFile(unexpected, "a") as archive:
                archive.writestr("unrelated.txt", b"not part of the handoff")
            with self.assertRaisesRegex(VerifyAnythingError, "unexpected, duplicate, or non-regular path"):
                intake_archive(self.root, **recovery, archive=unexpected, archive_sha=sha256(unexpected.read_bytes()))
            self.assertFalse(saved.exists())

            def fail_after_publish(directory):
                if directory == saved.parent and saved.is_dir():
                    raise OSError("interrupted after publish")
                sync_directory(directory)

            with patch("benchmarks.onboarding_intake.sync_directory", side_effect=fail_after_publish):
                with self.assertRaisesRegex(OSError, "interrupted after publish"):
                    intake_archive(self.root, **recovery, archive=bundle, archive_sha=bundle_sha)
            self.assertTrue(saved.is_dir())
            transferred = source.rename(self.root / "transfer-unavailable")
            pins = intake(self.root, **recovery)
            unobserved = inspect_progress(self.root, **progress_inputs)
            self.assertEqual(unobserved["platforms"][self.platform]["preview_outcomes"], {"handoff_without_observation": 1})
            self.assertNotIn("fixture", repr(unobserved["platforms"]))
            transferred.rename(source)
            self.assertEqual(intake(self.root, **args), pins)
            self.assertEqual(intake_archive(self.root, **recovery, archive=bundle, archive_sha=bundle_sha),
                             pins | {"archive_sha256": bundle_sha})
            self.assertEqual([path.name for path in (saved / "evidence").iterdir()], [original["run_id"]])
            self.assertEqual((saved / "install.json").read_bytes(), report)
            (source / "install.json").write_bytes(report + b"\n")
            with self.assertRaisesRegex(VerifyAnythingError, "different handoff is already imported"):
                intake(self.root, **args)
            self.assertEqual((saved / "install.json").read_bytes(), report)
            write_document(self.root / "log.json", [{key: original[key] for key in (
                "participant", "status", "assisted", "elapsed_seconds", "started_at", "finished_at",
            )}])
            preview = inspect_progress(self.root, **progress_inputs, observer_log="log.json")
            self.assertEqual(preview["platforms"][self.platform]["preview_outcomes"], {"success": 1})
            self.assertEqual(preview["observer_log_sha256"], sha256((self.root / "log.json").read_bytes()))
            self.assertFalse(preview["independence_verified"])
            self.assertFalse((self.root / "observations.json").exists())
            observations = capture_observations(self.root, plan="plan.json", plan_sha=plan,
                                                 draft="log.json", out="observations.json")
            score(self.root, plan="plan.json", plan_sha=plan, observations="observations.json",
                  observations_sha=observations, out="report.json")
            result = read_json((self.root / "report.json").read_bytes())
            self.assertEqual(result["participant_outcomes"], {"fixture": "success"})
            self.assertFalse(result["targets_met"])

            EvidenceStore(saved / "evidence").revoke(original["run_id"], "synthetic local withdrawal")
            with self.assertRaisesRegex(VerifyAnythingError, "revoked"):
                intake(self.root, **recovery)
            score(self.root, plan="plan.json", plan_sha=plan, observations="observations.json",
                  observations_sha=observations, out="withdrawn-report.json")
            withdrawn = read_json((self.root / "withdrawn-report.json").read_bytes())
            self.assertEqual(withdrawn["participant_outcomes"], {"fixture": "replay_unverified"})
            self.assertEqual(withdrawn["platforms"][self.platform]["attempts_preregistered"], 1)

    def test_session_export_requires_current_unused_enrollment_and_preserves_protocol(self):
        draft = {
            "schema_version": 5, "study_id": "session-control", "classification": "synthetic-validation",
            "delivery_route": "supplied-wheel", "wheel": {"path": "test.whl", "sha256": self.wheel_sha},
            "enrollment_targets": {"Linux": 30, "macOS": 30}, "roster": [],
        }
        instructions = b"Exact frozen participant instructions\n"
        write_document(self.root / "draft.json", draft)
        (self.root / "protocol.md").write_bytes(instructions)
        row = {"participant": "fixture", "platform": self.platform, "architecture": self.architecture}
        write_document(self.root / "additions.json", [row])
        with patch("benchmarks.onboarding_study.verify_installed_wheel"):
            initial = freeze_plan(self.root, draft="draft.json", protocol="protocol.md", out="plan-0.json")
            first = extend_plan(self.root, plan="plan-0.json", plan_sha=initial, additions="additions.json", out="plan-1.json")
            write_document(self.root / "more.json", [row | {"participant": "other"}])
            latest = extend_plan(self.root, plan="plan-1.json", plan_sha=first, additions="more.json", out="plan-2.json")
            options = {"participant": "fixture", "out": "session.md"}
            with self.assertRaisesRegex(VerifyAnythingError, "plan is stale"):
                prepare_session(self.root, plan="plan-1.json", plan_sha=first, **options)
            self.assertFalse((self.root / "session.md").exists())
            current = {"plan": "plan-2.json", "plan_sha": latest}
            summary = prepare_session(self.root, **current, **options)
            self.assertEqual((self.root / "session.md").read_bytes(), instructions)
            self.assertEqual(summary["protocol_sha256"], sha256(instructions))
            self.assertEqual((summary["platform"], summary["architecture"]), (self.platform, self.architecture))
            self.assertEqual(summary["deadline_seconds"], 300)
            with self.assertRaises(FileExistsError):
                prepare_session(self.root, **current, **options)
            write_document(self.root / "observer-log.json", [
                {"participant": "fixture", "status": "abandoned", "elapsed_seconds": 15,
                 "assisted": False, "failure_stage": "setup"},
            ])
            with self.assertRaisesRegex(VerifyAnythingError, "already has an observer record"):
                prepare_session(self.root, **current, participant="fixture", out="repeat.md")
            (self.root / "intake" / "other" / "evidence").mkdir(parents=True)
            with self.assertRaisesRegex(VerifyAnythingError, "participant has a handoff"):
                prepare_session(self.root, **current, participant="other", out="other.md")
            self.assertFalse((self.root / "other.md").exists())
            self.assertFalse((self.root / "repeat.md").exists())

    def test_enrollment_advance_blocks_staged_handoff_and_observation_publication(self):
        row = {"participant": "fixture", "platform": self.platform, "architecture": self.architecture}
        write_document(self.root / "draft.json", {
            "schema_version": 5, "study_id": "parallel-observers", "classification": "synthetic-validation",
            "delivery_route": "supplied-wheel", "wheel": {"path": "test.whl", "sha256": self.wheel_sha},
            "enrollment_targets": {"Linux": 30, "macOS": 30}, "roster": [row],
        })
        (self.root / "protocol.md").write_bytes(b"Frozen first-use instructions")
        write_document(self.root / "additional.json", [row | {"participant": "new"}])
        write_document(self.root / "third.json", [row | {"participant": "later"}])
        write_document(self.root / "fourth.json", [row | {"participant": "final"}])
        source = self.root / "handoff"
        source.mkdir()
        with patch("benchmarks.onboarding_study.verify_installed_wheel"):
            pin = freeze_plan(self.root, draft="draft.json", protocol="protocol.md", out="plan.json")
            original = self.replay_output(self.attempt("fixture"))
            self.installation("fixture")
            (self.root / "install-reports/fixture.json").rename(source / "install.json")
            (self.root / "replay-outputs/fixture.json").rename(source / "replay.json")
            (self.root / "evidence/fixture").rename(source / "demo-evidence")
            write_document(self.root / "observer-log.json", [{
                "participant": "fixture", "status": "completed", "elapsed_seconds": 30, "assisted": False,
            }])
            old = {"plan": "plan.json", "plan_sha": pin}
            latest = {}

            def stage_and_enroll(*args):
                _stage_bundle(*args)
                updated = extend_plan(self.root, **old, additions="additional.json", out="updated.json")
                latest.update(plan="updated.json", plan_sha=updated)

            with patch("benchmarks.onboarding_intake._stage_bundle", side_effect=stage_and_enroll):
                with self.assertRaisesRegex(VerifyAnythingError, "rolling enrollment plan is stale"):
                    intake(self.root, **old, participant="fixture", source=source)
            self.assertFalse((self.root / "intake/fixture").exists())
            self.assertEqual(list((self.root / "intake").glob(".handoff-*")), [])
            lock = self.root / f".enrollment-{pin}" / "enrollment.lock"
            with lock.open("r+b") as busy:
                flock(busy, LOCK_EX)
                with self.assertRaisesRegex(VerifyAnythingError, "publication is in progress"):
                    intake(self.root, **latest, participant="fixture", source=source)
            self.assertFalse((self.root / "intake/fixture").exists())
            imported = intake(self.root, **latest, participant="fixture", source=source)
            self.assertEqual(imported["run_id"], original["run_id"])
            self.assertEqual(intake(self.root, **latest, participant="fixture"), imported)
            next_plan = {}

            def capture_and_enroll(*args):
                observations = _capture_draft(*args)
                updated = extend_plan(self.root, **latest, additions="third.json", out="third-plan.json")
                next_plan.update(plan="third-plan.json", plan_sha=updated)
                return observations

            with patch("benchmarks.onboarding_study._capture_draft", side_effect=capture_and_enroll):
                with self.assertRaisesRegex(VerifyAnythingError, "rolling enrollment plan is stale"):
                    capture_observations(self.root, **latest, draft="observer-log.json", out="stale.json")
            self.assertFalse((self.root / "stale.json").exists())
            report_sha = capture_observations(self.root, **next_plan, draft="observer-log.json", out="current.json")
            self.assertEqual(report_sha, sha256((self.root / "current.json").read_bytes()))
            self.assertEqual(read_json((self.root / "current.json").read_bytes())[0]["run_id"], imported["run_id"])
            newest_plan = {}

            def score_and_enroll(*args, **kwargs):
                report = _evaluate_loaded(*args, **kwargs)
                updated = extend_plan(self.root, **next_plan, additions="fourth.json", out="fourth-plan.json")
                newest_plan.update(plan="fourth-plan.json", plan_sha=updated)
                return report

            inputs = {"observations": "current.json", "observations_sha": report_sha}
            with patch("benchmarks.onboarding_study._evaluate_loaded", side_effect=score_and_enroll):
                with self.assertRaisesRegex(VerifyAnythingError, "rolling enrollment plan is stale"):
                    score(self.root, **next_plan, **inputs, out="stale-score.json")
            self.assertFalse((self.root / "stale-score.json").exists())
            score(self.root, **newest_plan, **inputs, out="current-score.json")
            report = read_json((self.root / "current-score.json").read_bytes())
            self.assertEqual(report["platforms"][self.platform]["attempts_preregistered"], 4)

    def test_rolling_enrollment_preserves_attempt_windows_and_checks_parent_history(self):
        draft = {
            "schema_version": 5, "study_id": "rolling-control", "classification": "observer-recorded",
            "delivery_route": "supplied-wheel", "wheel": {"path": "test.whl", "sha256": self.wheel_sha},
            "enrollment_targets": {"Linux": 30, "macOS": 30}, "roster": [],
        }
        write_document(self.root / "draft.json", draft)
        (self.root / "protocol.md").write_bytes(b"Frozen rolling study instructions")

        def enroll(parent, pin, names, out):
            path = f"{out}-additions.json"
            write_document(self.root / path, [
                {"participant": name, "platform": self.platform, "architecture": self.architecture}
                for name in names
            ])
            return extend_plan(self.root, plan=parent, plan_sha=pin, additions=path, out=out)

        with patch("benchmarks.onboarding_study.verify_installed_wheel"):
            initial = freeze_plan(self.root, draft="draft.json", protocol="protocol.md", out="plan-0.json")
            first = enroll("plan-0.json", initial, ["early"], "plan-1.json")
            before_second_enrollment = []
            for name in ("early", "too-early"):
                row = self.replay_output(self.attempt(name))
                before_second_enrollment.append(row | {"install_report_sha256": self.installation(name)})
            latest = enroll("plan-1.json", first, ["too-early", "missing"], "plan-2.json")
            intake_options = {"plan": "plan-2.json", "plan_sha": latest}
            for name in ("early", "too-early"):
                handoff = self.root / f"{name}-handoff"
                handoff.mkdir()
                handoff_files = {
                    self.root / f"install-reports/{name}.json": handoff / "install.json",
                    self.root / f"replay-outputs/{name}.json": handoff / "replay.json",
                    self.root / f"evidence/{name}": handoff / "demo-evidence",
                }
                for original, supplied in handoff_files.items():
                    original.rename(supplied)
                if name == "early":
                    imported = intake(self.root, **intake_options, participant=name, source=handoff)
                    self.assertEqual(imported["run_id"], before_second_enrollment[0]["run_id"])
                else:
                    with self.assertRaisesRegex(VerifyAnythingError, "started before enrollment"):
                        intake(self.root, **intake_options, participant=name, source=handoff)
                    self.assertFalse((self.root / "intake" / name).exists())
                    for original, supplied in handoff_files.items():
                        supplied.rename(original)
            with self.assertRaisesRegex(VerifyAnythingError, "repeats a participant ID"):
                enroll("plan-2.json", latest, ["EARLY"], "duplicate.json")
            observations = write_document(self.root / "observations.json", before_second_enrollment)
            score(self.root, plan="plan-2.json", plan_sha=latest, observations="observations.json",
                  observations_sha=observations, out="report.json")
            report = read_json((self.root / "report.json").read_bytes())
            self.assertEqual(report["participant_outcomes"], {
                "early": "success", "too-early": "receipt_time_unverified", "missing": "missing",
            })
            self.assertFalse(report["eligible_for_targets"])
            self.assertFalse(report["enrollment_complete"])
            self.assertEqual(report["platforms"][self.platform]["attempts_preregistered"], 3)
            last = read_json((self.root / "plan-2.json").read_bytes())
            for label, modified, message in (
                ("removed", last | {"roster": last["roster"][1:]}, "append to the previous roster"),
                ("changed-target", last | {"enrollment_targets": {"Linux": 31, "macOS": 30}},
                 "changed the frozen study policy"),
            ):
                with self.subTest(edit=label):
                    path = f"{label}.json"
                    pin = write_document(self.root / path, modified)
                    with self.assertRaisesRegex(VerifyAnythingError, message):
                        score(self.root, plan=path, plan_sha=pin, observations="observations.json",
                              observations_sha=observations, out="invalid.json")
            self.assertFalse((self.root / "invalid.json").exists())

    def test_rolling_enrollment_refuses_stale_parents_and_recovers_an_unpublished_plan(self):
        write_document(self.root / "draft.json", {
            "schema_version": 5, "study_id": "enrollment-recovery", "classification": "synthetic-validation",
            "delivery_route": "supplied-wheel", "wheel": {"path": "test.whl", "sha256": self.wheel_sha},
            "enrollment_targets": {"Linux": 30, "macOS": 30}, "roster": [],
        })
        (self.root / "protocol.md").write_bytes(b"Enrollment recovery test instructions")
        for name in ("first", "second"):
            write_document(self.root / f"{name}.json", [
                {"participant": name, "platform": self.platform, "architecture": self.architecture},
            ])
        with patch("benchmarks.onboarding_study.verify_installed_wheel"):
            initial = freeze_plan(self.root, draft="draft.json", protocol="protocol.md", out="plan-0.json")
            options = dict(plan="plan-0.json", plan_sha=initial, additions="first.json", out="plan-1.json")
            state = self.root / f".enrollment-{initial}"
            empty = inspect_plan(self.root, plan="plan-0.json", plan_sha=initial)
            self.assertIsNone(empty["published_head"])
            self.assertEqual(empty["enrollment"][self.platform]["remaining"], 30)
            self.assertFalse(state.exists())
            with self.assertRaisesRegex(VerifyAnythingError, "outside enrollment state directories"):
                extend_plan(self.root, **(options | {"out": f"{state.name}/head.json"}))
            self.assertFalse(state.exists())
            with patch("benchmarks.onboarding_study.replace_document", side_effect=OSError("interrupted publish")):
                with self.assertRaisesRegex(OSError, "interrupted publish"):
                    extend_plan(self.root, **options)
            original = (self.root / "plan-1.json").read_bytes()
            pin = extend_plan(self.root, **options)
            self.assertEqual(pin, sha256(original))
            self.assertEqual(extend_plan(self.root, **options), pin)
            with self.assertRaisesRegex(VerifyAnythingError, "parent is stale"):
                extend_plan(self.root, **(options | {"additions": "second.json", "out": "fork.json"}))
            self.assertFalse((self.root / "fork.json").exists())
            observations_pin = write_document(self.root / "observations.json", [])
            score_inputs = {"plan": "plan-1.json", "plan_sha": pin, "observations": "observations.json",
                            "observations_sha": observations_pin}
            historical = score(self.root, **score_inputs, out="historical.json")
            final = extend_plan(self.root, plan="plan-1.json", plan_sha=pin, additions="second.json", out="plan-2.json")
            head = read_json((state / "head.json").read_bytes())
            self.assertEqual(head, {"path": "plan-2.json", "sha256": final})
            stale = inspect_plan(self.root, plan="plan-1.json", plan_sha=pin)
            self.assertFalse(stale["matches_published_head"])
            self.assertEqual(stale["published_head"], head)
            with self.assertRaisesRegex(VerifyAnythingError, "rolling enrollment plan is stale"):
                inspect_progress(self.root, plan="plan-1.json", plan_sha=pin)
            current = inspect_plan(self.root, plan="plan-2.json", plan_sha=final)
            self.assertTrue(current["matches_published_head"])
            self.assertEqual(current["enrollment"][self.platform]["by_architecture"][self.architecture], 2)
            self.assertEqual(current["enrollment"][self.platform]["remaining"], 28)
            self.assertNotIn("roster", current)
            self.assertEqual([row["participant"] for row in read_json((self.root / "plan-2.json").read_bytes())["roster"]],
                             ["first", "second"])
            with self.assertRaisesRegex(VerifyAnythingError, "rolling enrollment plan is stale"):
                score(self.root, **score_inputs, out="stale.json")
            self.assertFalse((self.root / "stale.json").exists())
            score(self.root, **(score_inputs | {"plan": "plan-2.json", "plan_sha": final}), out="latest.json")
            latest = read_json((self.root / "latest.json").read_bytes())
            self.assertEqual(latest["platforms"][self.platform]["attempts_preregistered"], 2)

            declaration = {"schema_version": 1, "report_sha256": historical["report_sha256"],
                           "reviewer": "reviewer", "observer": "observer", "decision": "DEFER",
                           "decided_at": datetime.now(timezone.utc).isoformat(), "checks": dict.fromkeys(CHECKS, True)}
            review_inputs = {"plan": "plan-1.json", "observations": "observations.json", "report_path": "historical.json",
                             "report_sha": historical["report_sha256"]}
            defer = write_document(self.root / "defer.json", declaration)
            _, accepted = record(self.root, **review_inputs, review_path="defer.json", review_sha=defer,
                                 output="deferred.json")
            self.assertFalse(accepted)
            accept = write_document(self.root / "accept.json", declaration | {"decision": "ACCEPT"})
            with self.assertRaisesRegex(VerifyAnythingError, "rolling enrollment plan is stale"):
                record(self.root, **review_inputs, review_path="accept.json", review_sha=accept, output="accepted.json")
            self.assertFalse((self.root / "accepted.json").exists())

    def test_complete_synthetic_cohort_cannot_set_observed_targets_met(self):
        roster = [
            {"participant": f"{system.lower()}-{index:02}", "platform": label}
            for label, system in (("Linux", "Linux"), ("macOS", "Darwin"))
            for index in range(30)
        ]
        pin = write_document(self.root / "plan.json", {
            "schema_version": 2, "study_id": "synthetic-rehearsal", "classification": "synthetic-validation",
            "delivery_route": "supplied-wheel", "wheel": {"path": "test.whl", "sha256": self.wheel_sha},
            "roster": roster,
        })
        rows = []
        for member in roster:
            system = "Linux" if member["platform"] == "Linux" else "Darwin"
            with patch("verify_anything.engine.platform.system", return_value=system):
                rows.append(self.attempt(member["participant"]))
        report = self.report([row["participant"] for row in rows], rows, plan_sha=pin)
        self.assertTrue(report["numeric_targets_met"])
        self.assertFalse(report["eligible_for_targets"])
        self.assertFalse(report["targets_met"])
        for row in report["platforms"].values():
            self.assertEqual(row["unassisted_on_time"], 30)
            self.assertTrue(row["numeric_target_met"])
            self.assertFalse(row["target_met"])

    def test_rolling_enrollment_waits_for_fixed_targets_even_when_numerical_minimum_is_met(self):
        roster = [
            {"participant": f"{label.lower()}-{index:02}", "platform": label, "architecture": self.architecture}
            for label in ("Linux", "macOS") for index in range(30)
        ]
        write_document(self.root / "draft.json", {
            "schema_version": 5, "study_id": "fixed-target-control", "classification": "observer-recorded",
            "delivery_route": "supplied-wheel", "wheel": {"path": "test.whl", "sha256": self.wheel_sha},
            "enrollment_targets": {"Linux": 31, "macOS": 31}, "roster": roster,
        })
        (self.root / "protocol.md").write_bytes(b"Fixed enrollment target test")
        remaining = [roster[0] | {"participant": "linux-final"}, roster[-1] | {"participant": "macos-final"}]
        write_document(self.root / "additions.json", remaining)
        observations = write_document(self.root / "observations.json", [])
        with (patch("benchmarks.onboarding_study.verify_installed_wheel"),
              patch("benchmarks.onboarding_study._outcome", return_value=("success", None, None))):
            first = freeze_plan(self.root, draft="draft.json", protocol="protocol.md", out="plan-0.json")
            result = score(self.root, plan="plan-0.json", plan_sha=first, observations="observations.json",
                           observations_sha=observations, out="interim.json")
            self.assertFalse(result["targets_met"])
            interim = read_json((self.root / "interim.json").read_bytes())
            self.assertTrue(interim["numeric_targets_met"])
            self.assertFalse(interim["eligible_for_targets"])
            final = extend_plan(self.root, plan="plan-0.json", plan_sha=first, additions="additions.json", out="plan-1.json")
            write_document(self.root / "surplus-additions.json", [roster[0] | {"participant": "linux-surplus"}])
            with self.assertRaisesRegex(VerifyAnythingError, "exceeds the frozen operating-system targets"):
                extend_plan(self.root, plan="plan-1.json", plan_sha=final, additions="surplus-additions.json",
                            out="surplus.json")
            result = score(self.root, plan="plan-1.json", plan_sha=final, observations="observations.json",
                           observations_sha=observations, out="final.json")
            self.assertTrue(result["targets_met"])

    def test_review_checks_the_pinned_score_and_leaves_independence_unverified(self):
        result = self.report(["fixture"], [self.attempt("fixture")])
        report_sha = sha256((self.root / "report.json").read_bytes())
        declaration = {
            "schema_version": 1, "report_sha256": report_sha, "reviewer": "test-reviewer", "observer": "test-observer",
            "decision": "DEFER", "decided_at": datetime.now(timezone.utc).isoformat(),
            "checks": {key: False for key in CHECKS},
        }
        options = dict(report_path="report.json", report_sha=report_sha, plan="plan.json", observations="observations.json")
        pin = write_document(self.root / "review.json", declaration)
        with patch("benchmarks.onboarding_study.verify_installed_wheel"):
            address, accepted = record(self.root, **options, review_path="review.json", review_sha=pin, output="record.json")
            proof = (self.root / "record.json").read_bytes()
            self.assertEqual(address, sha256(proof))
            self.assertFalse(accepted)
            self.assertFalse(read_json(proof)["independence_verified"])
            with TemporaryDirectory() as temporary:
                release = Path(temporary)
                copytree(self.root, release / "onboarding")
                request = {
                    "schema_version": 1, "wheel_sha256": self.wheel_sha,
                    "onboarding": {"root": "onboarding", "record": "record.json", "record_sha256": address,
                                   "plan": "plan.json", "observations": "observations.json",
                                   "report": "report.json", "review": "review.json"},
                }
                request_pin = write_document(release / "request.json", request)
                _, ready = write_status(release, request_path="request.json", request_sha=request_pin, output="status.json")
                status = read_json((release / "status.json").read_bytes())
                self.assertFalse(ready)
                self.assertEqual(status["studies"]["onboarding"]["decision"], "DEFER")
                self.assertEqual(status["studies"]["protected"]["decision"], "MISSING")
                scoped = request | {"schema_version": 2, "protected_acceptance_profile": "research-v1"}
                scoped_pin = write_document(release / "scoped.json", scoped)
                _, ready = write_status(release, request_path="scoped.json", request_sha=scoped_pin,
                                        output="scoped-status.json")
                status = read_json((release / "scoped-status.json").read_bytes())
                self.assertFalse(ready)
                self.assertFalse(status["protected_profile_matches"])
                self.assertEqual(status["studies"]["onboarding"]["decision"], "DEFER")
                self.assertEqual(status["studies"]["protected"]["decision"], "MISSING")
                wrong_wheel = write_document(release / "wrong.json", request | {"wheel_sha256": "b" * 64})
                with self.assertRaisesRegex(VerifyAnythingError, "onboarding decision refers to a different wheel"):
                    write_status(release, request_path="wrong.json", request_sha=wrong_wheel, output="invalid.json")
                (release / "onboarding/observations.json").write_bytes(b"[]")
                with self.assertRaisesRegex(VerifyAnythingError, "study input SHA-256 differs"):
                    write_status(release, request_path="request.json", request_sha=request_pin, output="invalid.json")
                self.assertFalse((release / "invalid.json").exists())
            accepted_pin = write_document(self.root / "accept.json", declaration | {
                "decision": "ACCEPT", "checks": {key: True for key in CHECKS},
            })
            with self.assertRaisesRegex(VerifyAnythingError, "requires met targets"):
                record(self.root, **options, review_path="accept.json", review_sha=accepted_pin, output="invalid.json")
            edited = write_document(self.root / "edited-score.json", result | {"targets_met": True})
            revised = write_document(self.root / "edited-review.json", declaration | {"report_sha256": edited})
            with self.assertRaisesRegex(VerifyAnythingError, "differs from replayed study records"):
                record(self.root, **(options | {"report_path": "edited-score.json", "report_sha": edited}),
                       review_path="edited-review.json", review_sha=revised, output="invalid.json")

    def test_observed_completions_require_pinned_installation_reports(self):
        valid = self.installation("observed")
        wrong_host = self.installation("wrong-host", {
            "python_full_version": platform.python_version(),
            "platform_system": "Darwin" if platform.system() == "Linux" else "Linux",
        })
        remote = self.installation("remote-in-local", url="https://github.com/example/test.whl")
        self.installation("changed")
        rows = [
            self.attempt("observed", install_report_sha256=valid),
            self.attempt("missing-install"),
            self.attempt("wrong-host", install_report_sha256=wrong_host),
            self.attempt("remote-in-local", install_report_sha256=remote),
            self.attempt("changed", install_report_sha256="0" * 64),
        ]
        report = self.report([row["participant"] for row in rows], rows, classification="observer-recorded")
        self.assertEqual(report["participant_outcomes"], {
            "observed": "success", "missing-install": "install_unverified",
            "wrong-host": "install_unverified", "changed": "install_unverified",
            "remote-in-local": "install_unverified",
        })

    def test_freeze_pins_protocol_and_excludes_pre_registration_receipts(self):
        roster = ["early", "on-time"]
        self.write_plan("draft.json", roster, "observer-recorded")
        protocol = self.root / "quick-start.md"
        protocol.write_text("Install the approved wheel and replay the accepted demo.\n")
        early = self.attempt("early", install_report_sha256=self.installation("early"))
        with patch("benchmarks.onboarding_study.verify_installed_wheel"):
            pin = freeze_plan(self.root, draft="draft.json", protocol=protocol.name, out="plan.json")
            with self.assertRaises(FileExistsError):
                freeze_plan(self.root, draft="draft.json", protocol=protocol.name, out="plan.json")
        on_time = self.replay_output(self.attempt("on-time", install_report_sha256=self.installation("on-time")))
        report = self.report(roster, [early, on_time], plan_sha=pin)
        frozen = read_json((self.root / "plan.json").read_bytes())
        self.assertEqual(report["plan_frozen_at"], frozen["frozen_at"])
        self.assertEqual(report["protocol_sha256"], frozen["protocol"]["sha256"])
        self.assertEqual(report["participant_outcomes"], {"early": "receipt_time_unverified", "on-time": "success"})

        protocol.write_text("Changed instructions.\n")
        with self.assertRaisesRegex(VerifyAnythingError, "SHA-256 differs"):
            score(self.root, plan="plan.json", plan_sha=pin, observations="observations.json",
                  observations_sha="0" * 64, out="changed-report.json")
        self.assertFalse((self.root / "changed-report.json").exists())

    def test_public_frozen_study_distinguishes_delivery_routes_for_identical_bytes(self):
        roster = ["matched", "local", "mirror", "index"]
        url = "https://github.com/example/verify-anything/releases/download/v0.1.0a8/test.whl"
        self.write_plan("draft.json", roster, "observer-recorded", source={"url": url, "is_direct": True})
        (self.root / "protocol.md").write_text("Install from the documented URL.\n")
        with patch("benchmarks.onboarding_study.verify_installed_wheel"):
            pin = freeze_plan(self.root, draft="draft.json", protocol="protocol.md", out="plan.json")
        rows = [
            self.replay_output(self.attempt(name, install_report_sha256=self.installation(name, url=origin, direct=direct)))
            for name, origin, direct in zip(roster, (url, "file:///tmp/test.whl", "https://example.com/test.whl", url),
                                            (True, True, True, False))
        ]
        report = self.report(roster, rows, plan_sha=pin)
        self.assertTrue(report["delivery_route_binding_required"])
        self.assertEqual(report["participant_outcomes"], {
            "matched": "success", "local": "install_unverified", "mirror": "install_unverified",
            "index": "install_unverified",
        })

    def test_legacy_study_can_be_scored_but_cannot_be_preregistered_again(self):
        pin = self.write_plan("plan.json", ["legacy"], "observer-recorded", version=1)
        row = self.attempt("legacy", install_report_sha256=self.installation("legacy"))
        report = self.report(["legacy"], [row], plan_sha=pin)
        self.assertEqual(report["participant_outcomes"], {"legacy": "success"})
        self.assertFalse(report["eligible_for_targets"])
        self.assertFalse(report["delivery_route_binding_required"])
        with self.assertRaisesRegex(VerifyAnythingError, "schema version 4"):
            freeze_plan(self.root, draft="plan.json", protocol="protocol.md", out="frozen.json")

    def test_architecture_is_bound_to_install_demo_and_replay_and_reported_by_cohort(self):
        roster = ["matched", "install-mismatch", "demo-mismatch", "replay-mismatch", "no-platform-run"]
        other = "x86_64" if self.architecture == "arm64" else "arm64"
        self.write_plan("invalid.json", roster, "observer-recorded", architectures={"matched": "unknown"})
        self.write_plan("draft.json", roster, "observer-recorded", architectures={roster[-1]: other})
        (self.root / "protocol.md").write_text("Record the participant interpreter architecture.\n")
        with patch("benchmarks.onboarding_study.verify_installed_wheel"):
            with self.assertRaisesRegex(VerifyAnythingError, "invalid study architecture"):
                freeze_plan(self.root, draft="invalid.json", protocol="protocol.md", out="invalid-plan.json")
            pin = freeze_plan(self.root, draft="draft.json", protocol="protocol.md", out="plan.json")
        environment = {
            "python_full_version": platform.python_version(), "platform_system": platform.system(),
            "platform_machine": "aarch64" if self.architecture == "arm64" else "AMD64",
        }
        rows = []
        for name in roster[:-1]:
            selected = environment | ({"platform_machine": other} if name == "install-mismatch" else {})
            install = self.installation(name, selected)
            if name == "demo-mismatch":
                with patch("verify_anything.engine.platform.machine", return_value=other):
                    row = self.attempt(name, install_report_sha256=install)
            else:
                row = self.attempt(name, install_report_sha256=install)
            if name == "replay-mismatch":
                replay = EvidenceStore(self.root / "evidence" / name).replay(row["run_id"]).to_dict()
                row = self.replay_output(row, environment=replay["environment"] | {"machine": other})
            else:
                row = self.replay_output(row)
            rows.append(row)
        report = self.report(roster, rows, plan_sha=pin)
        self.assertTrue(report["architecture_binding_required"])
        self.assertEqual(report["participant_outcomes"], {
            "matched": "success", "install-mismatch": "install_unverified", "demo-mismatch": "replay_unverified",
            "replay-mismatch": "replay_output_unverified", "no-platform-run": "missing",
        })
        by_arch = report["platforms"][self.platform]["by_architecture"]
        self.assertEqual(by_arch[self.architecture]["success_rate"], 1 / 4)
        self.assertEqual(by_arch[other]["outcomes"], {"missing": 1})

    def test_existing_frozen_v3_plan_keeps_its_os_only_scoring(self):
        self.write_plan("draft.json", ["original"], "observer-recorded", version=3)
        protocol = b"Existing study protocol.\n"
        (self.root / "protocol.md").write_bytes(protocol)
        original = read_json((self.root / "draft.json").read_bytes())
        pin = write_document(self.root / "plan.json", original | {
            "frozen_at": datetime.now(timezone.utc).isoformat(),
            "protocol": {"path": "protocol.md", "sha256": sha256(protocol)},
        })
        environment = {"python_full_version": platform.python_version(), "platform_system": platform.system()}
        install = self.installation("original", environment)
        result = self.replay_output(self.attempt("original", install_report_sha256=install))
        report = self.report(["original"], [result], plan_sha=pin)
        self.assertTrue(report["observer_window_required"])
        self.assertTrue(report["eligible_for_targets"])
        self.assertFalse(report["architecture_binding_required"])
        self.assertEqual(report["participant_outcomes"], {"original": "success"})
        self.assertNotIn("by_architecture", report["platforms"][self.platform])

    def test_timed_study_bounds_the_demo_and_replay_and_keeps_late_attempts(self):
        roster = ["on-time", "understated", "started-late", "ended-early", "future", "absent-window", "helped"]
        self.write_plan("draft.json", roster, "observer-recorded")
        (self.root / "protocol.md").write_text("Record the start and finish on a synchronized clock.\n")
        moment = datetime.now(timezone.utc)
        with (
            patch("benchmarks.onboarding_study.verify_installed_wheel"),
            patch("benchmarks.onboarding_study.now", return_value=(moment - timedelta(minutes=10)).isoformat()),
        ):
            pin = freeze_plan(self.root, draft="draft.json", protocol="protocol.md", out="plan.json")
        rows = [
            self.replay_output(self.attempt(name, install_report_sha256=self.installation(name), elapsed_seconds=1))
            for name in roster
        ]
        rows[1]["started_at"] = (moment - timedelta(seconds=301)).isoformat()
        rows[2]["started_at"] = rows[2]["finished_at"]
        rows[3]["finished_at"] = rows[3]["started_at"]
        rows[4]["finished_at"] = (moment + timedelta(hours=1)).isoformat()
        del rows[5]["finished_at"]
        rows[6]["assisted"] = True
        report = self.report(roster, rows, plan_sha=pin)
        self.assertTrue(report["observer_window_required"])
        self.assertEqual(report["participant_outcomes"], {
            "on-time": "success", "understated": "late", "started-late": "timing_unverified",
            "ended-early": "timing_unverified", "future": "timing_unverified", "absent-window": "timing_unverified",
            "helped": "assisted",
        })
        platform_result = report["platforms"][self.platform]
        self.assertEqual(platform_result["attempts_preregistered"], 7)
        timings = platform_result["verified_timing_by_outcome"]
        self.assertEqual({name: row["samples"] for name, row in timings.items()}, {"success": 1, "late": 1, "assisted": 1})
        late_phases = timings["late"]["phases_seconds"]
        self.assertGreaterEqual(late_phases["quick_start_to_demo"]["p50"], 301)
        self.assertAlmostEqual(late_phases["total"]["p50"],
                               sum(row["p50"] for name, row in late_phases.items() if name != "total"))
        self.assertEqual(platform_result["by_architecture"][self.architecture]["verified_timing_by_outcome"], timings)

    def test_capture_pins_original_files_and_keeps_attempts_with_missing_evidence(self):
        roster = ["complete", "bad-pip", "no-replay", "abandoned", "unobserved"]
        self.write_plan("draft.json", roster, "observer-recorded")
        (self.root / "protocol.md").write_text("Capture original installation and replay evidence.\n")
        with patch("benchmarks.onboarding_study.verify_installed_wheel"):
            plan = freeze_plan(self.root, draft="draft.json", protocol="protocol.md", out="plan.json")
        draft = []
        for name in roster[:3]:
            self.installation(name)
            observed = self.replay_output(self.attempt(name, elapsed_seconds=1))
            draft.append({key: observed[key] for key in
                          ("participant", "status", "elapsed_seconds", "assisted", "started_at", "finished_at")})
        (self.root / "replay-outputs/no-replay.json").unlink()
        malformed = self.root / "install-reports/bad-pip.json"
        malformed.write_bytes(b"not a JSON report")
        draft.append({"participant": "abandoned", "status": "abandoned", "elapsed_seconds": 20,
                      "assisted": False, "failure_stage": "install"})
        write_document(self.root / "observer-log.json", draft)
        with patch("benchmarks.onboarding_study.verify_installed_wheel"):
            pin = capture_observations(self.root, plan="plan.json", plan_sha=plan, draft="observer-log.json",
                                       out="captured.json")
            with self.assertRaises(FileExistsError):
                capture_observations(self.root, plan="plan.json", plan_sha=plan, draft="observer-log.json",
                                     out="captured.json")
            score(self.root, plan="plan.json", plan_sha=plan, observations="captured.json",
                  observations_sha=pin, out="results.json")
        captured = read_json((self.root / "captured.json").read_bytes())
        self.assertEqual(captured[0]["wheel_sha256"], self.wheel_sha)
        self.assertEqual(captured[1]["install_report_sha256"], sha256(malformed.read_bytes()))
        self.assertEqual(captured[1]["capture_issue"], "install_unverified")
        self.assertEqual(captured[2]["capture_issue"], "replay_output_unverified")
        report = read_json((self.root / "results.json").read_bytes())
        self.assertEqual(report["participant_outcomes"], {
            "complete": "success", "bad-pip": "install_unverified", "no-replay": "replay_output_unverified",
            "abandoned": "abandoned", "unobserved": "missing",
        })

    def test_replay_output_must_match_recomputed_result_and_appear_in_frozen_study(self):
        roster = ["matched", "changed-checks", "absent"]
        self.write_plan("draft.json", roster, "observer-recorded")
        (self.root / "protocol.md").write_text("Record the replay output.\n")
        with patch("benchmarks.onboarding_study.verify_installed_wheel"):
            pin = freeze_plan(self.root, draft="draft.json", protocol="protocol.md", out="plan.json")
        rows = [self.attempt(name, install_report_sha256=self.installation(name)) for name in roster]
        rows[0] = self.replay_output(rows[0])
        rows[1] = self.replay_output(rows[1], checks=[])
        report = self.report(roster, rows, plan_sha=pin)
        self.assertEqual(report["participant_outcomes"], {
            "matched": "success", "changed-checks": "replay_output_unverified", "absent": "replay_output_unverified",
        })

    def test_withdrawal_during_later_replay_prevents_score_publication(self):
        first = self.attempt("first")
        second = self.attempt("second")
        replay = EvidenceStore.replay

        def withdraw_while_replaying(store, run_id):
            result = replay(store, run_id)
            if run_id == second["run_id"]:
                EvidenceStore(self.root / "evidence/first").revoke(first["run_id"], "synthetic late withdrawal")
            return result

        rows = [first, second]
        with patch.object(EvidenceStore, "replay", withdraw_while_replaying):
            with self.assertRaisesRegex(VerifyAnythingError, "onboarding receipt was withdrawn during evaluation"):
                self.report(["first", "second"], rows)
        self.assertFalse((self.root / "report.json").exists())

        with patch("benchmarks.onboarding_study.verify_installed_wheel"):
            plan_sha = sha256((self.root / "plan.json").read_bytes())
            observations_sha = sha256((self.root / "observations.json").read_bytes())
            score(self.root, plan="plan.json", plan_sha=plan_sha, observations="observations.json",
                  observations_sha=observations_sha, out="report.json")
        current = read_json((self.root / "report.json").read_bytes())
        self.assertEqual(current["participant_outcomes"], {"first": "replay_unverified", "second": "success"})
        self.assertEqual(current["platforms"][self.platform]["attempts_preregistered"], 2)
        self.assertEqual(current["platforms"][self.platform]["unassisted_on_time"], 1)

    def test_reused_evidence_is_rejected(self):
        first = self.attempt("p1")
        with self.assertRaisesRegex(VerifyAnythingError, "reused study evidence"):
            self.report(["p1", "p2"], [first, first | {"participant": "p2"}])
        self.assertFalse((self.root / "report.json").exists())

    def test_distinct_bundles_with_same_execution_are_ineligible_for_success(self):
        with patch("verify_anything.engine.uuid4", return_value=UUID(int=1)):
            first = self.attempt("p1")
            second = self.attempt("p2", assisted=True)
        self.assertNotEqual(first["run_id"], second["run_id"])
        unique = self.attempt("p3")

        report = self.report(["p1", "p2", "p3"], [first, second, unique])

        result = report["platforms"][self.platform]
        self.assertEqual(result["attempts_preregistered"], 3)
        self.assertEqual(result["unassisted_on_time"], 1)
        self.assertEqual(result["outcomes"], {"evidence_reused": 2, "success": 1})
        self.assertEqual(report["participant_outcomes"], {
            "p1": "evidence_reused", "p2": "evidence_reused", "p3": "success",
        })
