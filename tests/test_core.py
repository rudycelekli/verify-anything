import copy
import csv
from dataclasses import replace
from decimal import InvalidOperation, localcontext
from errno import EACCES, ENOSPC
from importlib.resources import files
from itertools import product
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from concurrent.futures import ThreadPoolExecutor

from verify_anything import (
    Checker, CheckOutcome, CheckStatus, Contract, EvidenceStore, Verdict, VerificationSession,
    VerifyAnythingError, verify,
)
from verify_anything.engine import CheckResult, _verdict
from verify_anything.common import canonical_json, sha256
from verify_anything.snapshot import ObservationError, capture


def declaration(check_type, params, *, identifier="check", mandatory=True):
    return {"id": identifier, "type": check_type, "mandatory": mandatory, "params": params}


def document(*checks, allowed=("out",), evidence=()):
    return {
        "schema_version": 1, "id": "test", "version": "1.0.0", "family": "filesystem",
        "risk": "medium", "allowed_changes": list(allowed), "checks": list(checks),
        "evidence": {"required_paths": list(evidence)},
    }


class ContractTests(unittest.TestCase):
    def test_editor_schema_is_packaged(self):
        schema = json.loads(files("verify_anything").joinpath("contract.schema.json").read_text())
        self.assertEqual(schema["$id"], "urn:verify-anything:contract:1")
        self.assertEqual(schema["properties"]["schema_version"]["const"], 1)

    def test_schema_invalid_fixtures(self):
        good = document(declaration("exists", {"path": "out"}))
        invalid = [
            (("schema_version",), value) for value in (0, 2, True, "1")
        ] + [
            (("id",), value) for value in ("", "a/b", "a" * 97, 7)
        ] + [
            (("family",), "unsupported"), (("risk",), None), (("checks",), []),
            (("allowed_changes",), ["out", "out"]), (("extra",), True),
            (("checks", 0, "mandatory"), 1), (("checks", 0, "mandatory"), False),
            (("checks", 0, "type"), "unknown"), (("checks", 0, "params"), []),
            (("checks", 0, "params", "present"), "true"),
            (("checks", 0, "params", "extra"), True),
            (("evidence", "required_paths"), "out"),
            (("limits",), {"max_files": 0}), (("limits",), {"typo": 10}),
        ] + [
            (("checks", 0, "params", "path"), path)
            for path in ("", "/abs", ".", "..", "child/../out", "a//b", "a\\b", "a\x00", "a\u0301")
        ]
        for path, value in invalid:
            with self.subTest(path=path, value=value):
                data = copy.deepcopy(good)
                target = data
                for segment in path[:-1]:
                    target = target[segment]
                target[path[-1]] = value
                with self.assertRaises(VerifyAnythingError):
                    Contract.from_dict(data).validate()

    def test_duplicate_ids_and_canonical_freeze(self):
        check = declaration("exists", {"path": "out"})
        with self.assertRaises(VerifyAnythingError):
            Contract.from_dict(document(check, check))
        data = document(check)
        contract = Contract.from_dict(data)
        data["checks"][0]["params"]["path"] = "changed"
        self.assertEqual(contract.sha256, Contract.from_dict(contract.to_dict()).sha256)
        self.assertEqual(contract.to_dict()["checks"][0]["params"]["path"], "out")

    def test_duplicate_json_keys_and_nonfinite_numbers(self):
        with TemporaryDirectory() as temporary:
            path = Path(temporary) / "contract.json"
            for value in ('{"schema_version":1,"schema_version":1}', '{"x":Infinity}', '{"x":1e999}',
                          '{"x":0.1234567890123456789}'):
                path.write_text(value)
                with self.subTest(value=value), self.assertRaises(VerifyAnythingError):
                    Contract.load(path)

    def test_cli_rejects_a_contract_number_outside_the_decimal_range(self):
        contract = document(declaration("json_equal", {"path": "out", "expected": "VALUE"}))
        with TemporaryDirectory() as temporary:
            path = Path(temporary) / "contract.json"
            path.write_text(json.dumps(contract).replace('"VALUE"', "1e-9999999999999999999999999"))
            for trap_enabled in (True, False):
                with self.subTest(trap_enabled=trap_enabled), localcontext() as context:
                    context.traps[InvalidOperation] = trap_enabled
                    with self.assertRaisesRegex(VerifyAnythingError, "numeric range"):
                        Contract.load(path)
            result = subprocess.run(
                [sys.executable, "-m", "verify_anything", "validate", str(path)],
                capture_output=True, check=False, timeout=10,
            )
            self.assertEqual(result.returncode, 3, result.stderr)
            self.assertEqual(json.loads(result.stdout)["error"]["code"], "INVALID_CONTRACT")
            self.assertEqual(result.stderr, b"")

    def test_json_pointer_syntax_is_validated_before_observation(self):
        for pointer in (None, [], "key", "#/key", "/~", "/~2", "/nested\n/~3"):
            with self.subTest(pointer=pointer), self.assertRaisesRegex(VerifyAnythingError, "valid JSON Pointer"):
                Contract.from_dict(document(declaration("json_pointer_equal", {
                    "path": "out", "pointer": pointer, "expected": None,
                }))).validate()

    def test_verdict_truth_table(self):
        for first, second, optional in product(CheckStatus, repeat=3):
            with self.subTest(first=first, second=second, optional=optional):
                checks = tuple(CheckResult(str(index), "type", "1", index < 2, value, "case")
                               for index, value in enumerate((first, second, optional)))
                if first is CheckStatus.FAIL or second is CheckStatus.FAIL:
                    expected = Verdict.REJECTED
                elif first is second is CheckStatus.PASS:
                    expected = Verdict.ACCEPTED
                else:
                    expected = Verdict.INCONCLUSIVE
                self.assertIs(_verdict(checks), expected)


class VerificationTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.before = self.root / "before"
        self.after = self.root / "after"
        self.before.mkdir()
        self.after.mkdir()

    def evaluate(self, *checks, checkers=None, **kwargs):
        contract = Contract.from_dict(document(*checks, **kwargs))
        return verify(contract, before=self.before, after=self.after, checkers=checkers)

    def test_observation_proves_checks_independently(self):
        (self.before / "out").write_text("stale")
        (self.after / "out").write_text("stale")
        changed = declaration("changed", {"path": "out"})
        self.assertIs(self.evaluate(changed).verdict, Verdict.REJECTED)
        (self.after / "out").write_text("fresh")
        self.assertIs(self.evaluate(changed).verdict, Verdict.ACCEPTED)
        (self.after / "wrong-destination").touch()
        result = self.evaluate(changed)
        self.assertIs(result.verdict, Verdict.REJECTED)
        self.assertEqual(result.changed_paths, ("out", "wrong-destination"))

    def test_missing_required_paths(self):
        (self.after / "out").write_text("complete")
        required = declaration("exists", {"path": "out"})
        result = self.evaluate(required, evidence=("receipt",))
        self.assertIs(result.verdict, Verdict.INCONCLUSIVE)
        self.assertEqual(result.unavailable_paths, ("receipt",))
        (self.after / "out").unlink()
        self.assertIs(self.evaluate(required, evidence=("receipt",)).verdict, Verdict.REJECTED)

    def test_snapshot_digests_match_canonical_receipts_through_storage_and_replay(self):
        (self.after / "out").write_bytes(b"")
        (self.after / "directory").mkdir()
        declaration_hash = sha256(b"")
        result = self.evaluate(
            declaration("sha256", {"path": "out", "digest": declaration_hash}),
            declaration("sha256", {"path": "directory", "digest": declaration_hash},
                        identifier="directory", mandatory=False),
            allowed=("out", "directory"),
        )
        self.assertIs(result.verdict, Verdict.ACCEPTED)
        self.assertIs(result.checks[-1].status, CheckStatus.FAIL)
        store = EvidenceStore(self.root / "store")
        run_id = store.write(result)
        record = store.read(run_id)
        expected = {
            name: sha256(canonical_json(manifest)) for name, manifest in record["snapshots"].items()
        }
        self.assertEqual(record["snapshots"]["after"]["out"]["sha256"], declaration_hash)
        self.assertEqual(record["result"]["snapshots"], expected)
        self.assertEqual(result.to_dict()["snapshots"], expected)
        result.after.manifest()["out"]["sha256"] = "0" * 64
        replay = store.replay(run_id)
        self.assertEqual(replay.to_dict()["snapshots"], expected)
        self.assertEqual(replay.checks, result.checks)

    def test_missing_reference_and_optional_failure(self):
        (self.after / "out").write_text("example")
        unavailable = declaration("file_equals", {"path": "out", "reference": "reference"})
        self.assertIs(self.evaluate(unavailable).verdict, Verdict.INCONCLUSIVE)
        (self.before / "reference").write_text("example")
        (self.after / "reference").write_text("example")
        optional = declaration("exists", {"path": "absent"}, identifier="optional", mandatory=False)
        result = self.evaluate(unavailable, optional)
        self.assertIs(result.verdict, Verdict.ACCEPTED)
        self.assertIs(result.checks[-1].status, CheckStatus.FAIL)

    def test_json_semantic_and_numeric_checks(self):
        path = self.after / "out"
        exact = declaration("json_equal", {"path": "out", "expected": {"flag": True, "value": 9007199254740992}})
        approximate = declaration("json_equal", {
            "path": "out", "expected": {"value": 0.1}, "absolute_tolerance": 0.01,
        })
        for raw, check, expected in (
            ('{"value":9007199254740992.0,"flag":true}', exact, Verdict.ACCEPTED),
            ('{"flag":true,"value":9007199254740992.1}', exact, Verdict.REJECTED),
            ('{"flag":1,"value":9007199254740992}', exact, Verdict.REJECTED),
            ('{"flag":false,"flag":true,"value":9007199254740992}', exact, Verdict.REJECTED),
            ('{"value":0.11}', approximate, Verdict.ACCEPTED),
            ('{"value":0.110000000000000000001}', approximate, Verdict.REJECTED),
        ):
            with self.subTest(raw=raw):
                path.write_text(raw)
                self.assertIs(self.evaluate(check).verdict, expected)

    def test_out_of_range_observed_json_remains_inconclusive_on_replay(self):
        (self.after / "out").write_text('{"value":1e-9999999999999999999999999}')
        check = declaration("json_equal", {"path": "out", "expected": {"value": 0}})
        verdict = self.evaluate(check)
        self.assertIs(verdict.verdict, Verdict.INCONCLUSIVE)
        self.assertEqual(verdict.checks[-1].code, "numeric_work_limit")
        store = EvidenceStore(self.root / "evidence")
        self.assertEqual(store.replay(store.write(verdict)).checks, verdict.checks)

    def test_json_checks_and_replay_ignore_caller_decimal_traps(self):
        (self.after / "out").write_text('{"value":1e-9999999999999999999999999,"status":"ready"}')
        checks = (
            declaration("json_equal", {"path": "out", "expected": {"value": 0, "status": "ready"}}),
            declaration("json_pointer_equal", {"path": "out", "pointer": "/status", "expected": "ready"}),
        )
        store = EvidenceStore(self.root / "evidence")
        for check in checks:
            with self.subTest(check=check["type"]):
                original = self.evaluate(check)
                run_id = store.write(original)
                with localcontext() as context:
                    context.traps[InvalidOperation] = False
                    context.clear_flags()
                    outcome = self.evaluate(check)
                    self.assertIs(outcome.verdict, Verdict.INCONCLUSIVE)
                    self.assertEqual(outcome.checks[-1].code, "numeric_work_limit")
                    self.assertEqual(store.replay(run_id).checks, original.checks)
                    self.assertFalse(context.flags[InvalidOperation])

    def test_observed_json_integer_digit_limit_is_independent_of_python_settings(self):
        contract = self.root / "integer-digits.json"
        contract.write_text(json.dumps(document(
            declaration("json_pointer_equal", {"path": "out", "pointer": "/status", "expected": "ready"}),
            declaration("json_pointer_equal", {"path": "out", "pointer": "/value", "expected": 0},
                        identifier="numeric", mandatory=False),
        )))
        evidence = self.root / "evidence"

        def cli(limit, *args):
            result = subprocess.run(
                [sys.executable, "-m", "verify_anything", *map(str, args), "--evidence-dir", str(evidence)],
                env=os.environ | {"PYTHONINTMAXSTRDIGITS": str(limit)}, capture_output=True, check=False, timeout=10,
            )
            self.assertEqual(result.stderr, b"")
            return result.returncode, json.loads(result.stdout)

        invocation = ("verify", contract, "--before", self.before, "--after", self.after)
        for digits, expected_exit, expected_codes in ((4_300, 0, ["matched", "mismatch"]),
                                                      (4_301, 1, ["invalid_json", "invalid_json"])):
            with self.subTest(digits=digits):
                (self.after / "out").write_text('{"value":-' + "9" * digits + ',"status":"ready"}')
                observed = []
                for limit in (640, 4_300, 0):
                    code, result = cli(limit, *invocation)
                    self.assertEqual(code, expected_exit)
                    self.assertEqual([row["code"] for row in result["checks"][-2:]], expected_codes)
                    observed.append(result)
                replay_code, replay = cli(640, "replay", observed[-1]["run_id"])
                self.assertEqual(replay_code, expected_exit)
                self.assertEqual(replay["checks"], observed[-1]["checks"])

    def test_large_contract_integers_keep_the_same_receipt_across_python_settings(self):
        contract = self.root / "large-integer.json"
        declaration_json = json.dumps(document(declaration("json_equal", {
            "path": "out", "expected": {"value": "INTEGER", "label": "é", "active": True},
        })))
        literal = "-" + "9" * 700
        contract.write_text(declaration_json.replace('"INTEGER"', literal))
        (self.after / "out").write_text('{"value":' + literal + ',"label":"é","active":true}', encoding="utf-8")
        evidence = self.root / "evidence"

        def cli(limit, *args):
            return subprocess.run([sys.executable, "-m", "verify_anything", *map(str, args)],
                                  env=os.environ | {"PYTHONINTMAXSTRDIGITS": str(limit)},
                                  capture_output=True, check=False, timeout=10)

        invocation = ("verify", contract, "--before", self.before, "--after", self.after, "--evidence-dir", evidence)
        result = cli(640, *invocation)
        self.assertEqual(result.returncode, 0, (result.stdout, result.stderr))
        run_id = json.loads(result.stdout)["run_id"]
        blob = (evidence / run_id / "manifest.json").read_bytes()
        self.assertEqual(sha256(blob), run_id)
        self.assertEqual(blob, canonical_json(json.loads(blob)))
        args = (run_id, "--evidence-dir", evidence)
        strict = cli(640, "inspect", *args)
        permissive = cli(0, "inspect", *args)
        self.assertEqual((strict.returncode, permissive.returncode), (0, 0))
        self.assertEqual(strict.stdout, permissive.stdout)
        self.assertEqual(json.loads(strict.stdout)["manifest"], json.loads(blob))
        self.assertEqual(cli(0, "replay", *args).returncode, 0)

        contract.write_text(declaration_json.replace('"INTEGER"', "9" * 4_301))
        oversized = cli(0, "validate", contract)
        self.assertEqual(oversized.returncode, 3)
        self.assertIn("integer exceeds 4300 digits", json.loads(oversized.stdout)["error"]["message"])

    def test_json_pointer_resolves_exact_values_and_distinguishes_missing_from_null(self):
        path = self.after / "out"
        observed = '{"items":[{"a/b":{"~1":0.11},"ok":true}],"":null,"01":2,"é":3,"noise":"ignored"}'
        path.write_text(observed, encoding="utf-8")
        for pointer, value, code in (
            ("/items/0/a~1b/~01", 0.1, "matched"),
            ("/items/0/a~1b/~01", 0.099, "mismatch"),
            ("/", None, "matched"),
            ("/missing", None, "json_pointer_unresolved"),
            ("/01", 2, "matched"),
            ("/items/01", None, "json_pointer_unresolved"),
            ("/items/-", None, "json_pointer_unresolved"),
            ("/items/١", None, "json_pointer_unresolved"),
            ("/items/1", None, "json_pointer_unresolved"),
            ("/items/" + "9" * 5_000, None, "json_pointer_unresolved"),
            ("/items/0/ok/child", None, "json_pointer_unresolved"),
            ("/items/0/ok", 1, "mismatch"),
            ("/é", 3, "matched"),
            ("/e\u0301", 3, "json_pointer_unresolved"),
            ("", json.loads(observed), "matched"),
        ):
            with self.subTest(pointer=pointer[:80], expected=value):
                check = declaration("json_pointer_equal", {
                    "path": "out", "pointer": pointer, "expected": value, "absolute_tolerance": 0.01,
                })
                result = self.evaluate(check)
                self.assertEqual(result.checks[-1].code, code)
                self.assertIs(result.verdict, Verdict.ACCEPTED if code == "matched" else Verdict.REJECTED)

    def test_json_pointer_cli_validates_budgets_and_replays(self):
        artifact = self.after / "out"
        contract_path = self.root / "contract.json"
        evidence_dir = self.root / "evidence"
        contract = document(declaration("json_pointer_equal", {
            "path": "out", "pointer": "/status", "expected": "ready",
        }))
        contract_path.write_text(json.dumps(contract), encoding="utf-8")

        def cli(*args):
            result = subprocess.run([sys.executable, "-m", "verify_anything", *map(str, args)],
                                    capture_output=True, check=False, timeout=10)
            return result.returncode, json.loads(result.stdout)

        self.assertEqual(cli("validate", contract_path)[0], 0)
        invocation = ("verify", contract_path, "--before", self.before, "--after", self.after,
                      "--evidence-dir", evidence_dir)
        artifact.write_bytes(b'{"status":"ready","status":"ready"}')
        exit_code, result = cli(*invocation)
        self.assertEqual(exit_code, 1)
        self.assertEqual(result["checks"][-1]["code"], "invalid_json")

        artifact.write_bytes(b'{"status":"ready","build":"variable"}')
        exit_code, result = cli(*invocation)
        self.assertEqual(exit_code, 0)
        replay_code, replay = cli("replay", result["run_id"], "--evidence-dir", evidence_dir)
        self.assertEqual(replay_code, 0)
        self.assertEqual(result["checks"], replay["checks"])

        contract["limits"] = {"max_evaluation_bytes": artifact.stat().st_size - 1}
        contract_path.write_text(json.dumps(contract), encoding="utf-8")
        exit_code, result = cli(*invocation)
        self.assertEqual(exit_code, 2)
        self.assertEqual(result["checks"][-1]["code"], "evaluation_byte_budget_exhausted")

    def test_csv_reordering_with_exact_keys(self):
        check = declaration("csv_records", {
            "path": "out", "key": "id", "expected": [{"id": "1", "x": "a"}, {"id": "2", "x": "b"}],
        })
        for raw, expected in (
            ("x,id\nb,2\na,1\n", Verdict.ACCEPTED),
            ("id,x\n1,a\n1,a\n2,b\n", Verdict.REJECTED),
            ("id,id,x\n1,1,a\n2,2,b\n", Verdict.REJECTED),
            ("id,x\n1,a\n", Verdict.REJECTED),
        ):
            with self.subTest(raw=raw):
                (self.after / "out").write_text(raw)
                self.assertIs(self.evaluate(check).verdict, expected)

    def test_csv_quotes_and_large_cells_ignore_ambient_csv_limits(self):
        cell = 'x' * 150_000 + ',\r\n"quoted"'
        check = declaration("csv_records", {
            "path": "out", "key": "id", "expected": [{"id": "1", "value": cell}],
        })
        (self.after / "out").write_bytes(
            ('id,value\r\n1,"' + cell.replace('"', '""') + '"\r\n').encode()
        )
        previous = csv.field_size_limit(16)
        try:
            self.assertIs(self.evaluate(check).verdict, Verdict.ACCEPTED)
            (self.after / "out").write_text('id,value\n1,"no closing quote\n')
            self.assertIs(self.evaluate(check).verdict, Verdict.REJECTED)
        finally:
            csv.field_size_limit(previous)

    def test_optional_byte_checks_cannot_deplete_mandatory_budget(self):
        (self.after / "out").write_text("fresh")
        params = {"path": "out", "text": "fresh"}
        raw = document(
            declaration("text_contains", params, identifier="optional", mandatory=False),
            declaration("text_contains", params),
        )
        raw["limits"] = {"max_evaluation_bytes": 5}
        result = verify(Contract.from_dict(raw), before=self.before, after=self.after)
        self.assertIs(result.verdict, Verdict.ACCEPTED)
        self.assertEqual(result.checks[-2].code, "evaluation_byte_budget_exhausted")
        raw["limits"]["max_evaluation_bytes"] = 4
        result = verify(Contract.from_dict(raw), before=self.before, after=self.after)
        self.assertIs(result.verdict, Verdict.INCONCLUSIVE)

    def test_capture_detects_edit_after_a_file_read(self):
        path = self.after / "out"
        path.write_text("first")
        original = os.scandir
        scans = 0

        def scan(descriptor):
            nonlocal scans
            scans += 1
            if scans == 2:
                path.write_text("changed")
            return original(descriptor)

        limits = {"max_files": 10, "max_file_bytes": 20, "max_total_bytes": 20}
        with patch("verify_anything.snapshot.os.scandir", side_effect=scan):
            with self.assertRaises(ObservationError):
                capture(self.after, limits)

    def test_session_spans_operation_once_and_replays(self):
        target = self.after / "out"
        target.write_text("old")
        contract = Contract.from_dict(document(declaration("changed", {"path": "out"})))
        session = VerificationSession(contract, directory=self.after)
        self.assertTrue(session.ready)
        target.write_text("new")
        result = session.finish()
        self.assertIs(result.verdict, Verdict.ACCEPTED)
        self.assertEqual(result.before.read("out"), b"old")
        self.assertEqual(result.after.read("out"), b"new")
        provenance = result.to_dict()["provenance"]
        self.assertEqual(provenance["observer"], "local-directory-session/v1")
        self.assertLessEqual(
            provenance["before_observation_finished_at"], provenance["after_observation_started_at"],
        )
        store = EvidenceStore(self.root / "evidence")
        run_id = store.write(result)
        replay = store.replay(run_id)
        self.assertEqual(replay.to_dict()["provenance"]["source_run_id"], run_id)
        with self.assertRaisesRegex(VerifyAnythingError, "original observation"):
            store.write(replay)
        with self.assertRaisesRegex(VerifyAnythingError, "already finished"):
            session.finish()

    def test_session_refuses_replacement_root(self):
        contract = Contract.from_dict(document(declaration("exists", {"path": "out"})))
        session = VerificationSession(contract, directory=self.after)
        self.after.rename(self.root / "old-root")
        self.after.mkdir()
        (self.after / "out").touch()
        result = session.finish()
        self.assertIs(result.verdict, Verdict.INCONCLUSIVE)
        self.assertIn("after_observation_incomplete", result.issues)

    def test_context_manager_closes_abandoned_session(self):
        contract = Contract.from_dict(document(declaration("exists", {"path": "out"})))
        with VerificationSession(contract, directory=self.after) as session:
            self.assertTrue(session.ready)
        session.close()
        with self.assertRaisesRegex(VerifyAnythingError, "already finished"):
            session.finish()

    def test_no_follow_and_bounded_observation(self):
        external = self.root / "outside"
        external.write_text("example")
        expected = declaration("exists", {"path": "out"})
        path = self.after / "out"
        path.symlink_to(external)
        self.assertIs(self.evaluate(expected).verdict, Verdict.INCONCLUSIVE)
        path.unlink()
        os.link(external, path)
        self.assertIs(self.evaluate(expected).verdict, Verdict.INCONCLUSIVE)
        path.unlink()
        os.mkfifo(path)
        self.assertIs(self.evaluate(expected).verdict, Verdict.INCONCLUSIVE)
        path.unlink()
        path.write_text("example")
        raw = document(expected)
        raw["limits"] = {"max_file_bytes": 6}
        result = verify(Contract.from_dict(raw), before=self.before, after=self.after)
        self.assertIs(result.verdict, Verdict.INCONCLUSIVE)
        self.assertIsNone(result.after)

    def test_directory_and_mode_side_effects(self):
        for directory in (self.before, self.after):
            (directory / "out").write_text("same")
        check = declaration("exists", {"path": "out"})
        (self.after / "out").chmod(0o700)
        (self.after / "empty").mkdir()
        result = self.evaluate(check, allowed=())
        self.assertIs(result.verdict, Verdict.REJECTED)
        self.assertEqual(result.changed_paths, ("empty", "out"))

    def test_semantic_adapter_errors_abstain(self):
        def validation(params):
            self.assertEqual(params, {})
            params["ignored"] = True

        def broken(context, params):
            raise RuntimeError("private information that should never appear")

        declaration_ = declaration("external", {})
        for evaluate in (broken, lambda context, params: CheckOutcome("PASS", "not_an_enum")):
            adapter = Checker("1", validation, evaluate)
            result = self.evaluate(declaration_, checkers={"external": adapter})
            self.assertIs(result.verdict, Verdict.INCONCLUSIVE)
            self.assertNotIn("private information", json.dumps(result.to_dict()))
        adapter = Checker("1", validation, lambda context, params: CheckOutcome(
            CheckStatus.PASS if not params else CheckStatus.FAIL, "observed",
        ))
        self.assertIs(self.evaluate(declaration_, checkers={"external": adapter}).verdict, Verdict.ACCEPTED)


class EvidenceTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.before = self.root / "before"
        self.after = self.root / "after"
        self.before.mkdir()
        self.after.mkdir()
        (self.after / "out").write_text("observed")
        self.contract = Contract.from_dict(document(declaration("exists", {"path": "out"})))
        self.result = verify(self.contract, before=self.before, after=self.after)
        self.store = EvidenceStore(self.root / "evidence")

    def test_compare_contract_reuses_saved_snapshots_and_preserves_original_receipt(self):
        run_id = self.store.write(self.result)
        proposed = self.contract.to_dict()
        proposed["version"] = "2.0.0"
        proposed["checks"][0]["params"]["present"] = False
        proposed["checks"].append(declaration("exists", {"path": "out"}, identifier="added", mandatory=False))
        path = self.root / "proposal.json"
        path.write_text(json.dumps(proposed))
        manifest = self.store.path / run_id / "manifest.json"
        original = manifest.read_bytes()
        self.before.rename(self.root / "before-removed")
        self.after.rename(self.root / "after-removed")
        expected = self.store.compare_contract(run_id, Contract.load(path))
        self.assertEqual(expected["original"]["verdict"], "ACCEPTED")
        self.assertEqual(expected["proposed"]["verdict"], "REJECTED")
        self.assertEqual(expected["snapshots"], self.result.to_dict()["snapshots"])
        self.assertEqual(expected["changed_contract_fields"], ["checks", "version"])
        self.assertEqual([row["id"] for row in expected["check_changes"]], ["added", "check"])
        self.assertIsNone(expected["check_changes"][0]["original"])
        self.assertEqual(expected["check_changes"][1]["proposed"]["status"], "FAIL")
        cli = subprocess.run([sys.executable, "-m", "verify_anything", "compare-contract", run_id,
                              "--contract", str(path), "--evidence-dir", str(self.store.path)],
                             capture_output=True, check=False, timeout=10)
        self.assertEqual(cli.returncode, 1, cli.stderr)
        self.assertEqual(json.loads(cli.stdout), expected)
        self.assertEqual(manifest.read_bytes(), original)
        self.assertEqual([item.name for item in self.store.path.iterdir()], [run_id])

        changed_limit = Contract.from_dict(proposed | {"limits": {"max_files": 1}})
        with self.assertRaisesRegex(VerifyAnythingError, "same observation limits"):
            self.store.compare_contract(run_id, changed_limit)
        self.store.revoke(run_id, "withdrew the source observation")
        with self.assertRaisesRegex(VerifyAnythingError, "revoked"):
            self.store.compare_contract(run_id, Contract.load(path))

    def test_compare_contract_requires_complete_source_snapshots(self):
        result = verify(self.contract, before=self.root / "missing", after=self.after)
        run_id = self.store.write(result)
        with self.assertRaisesRegex(VerifyAnythingError, "requires both saved snapshots"):
            self.store.compare_contract(run_id, self.contract)

    def test_batch_contract_comparison_preserves_every_requested_run(self):
        first = self.store.write(self.result)
        (self.after / "out").write_text("new marker")
        second = self.store.write(verify(self.contract, before=self.before, after=self.after))
        proposal = document(declaration("text_contains", {"path": "out", "text": "new marker"}))
        candidate = Contract.from_dict(proposal)
        missing = "1" * 64
        manifest_paths = [self.store.path / run / "manifest.json" for run in (first, second)]
        saved = [path.read_bytes() for path in manifest_paths]
        ids = [second, missing, first]
        expected = self.store.compare_contracts(ids, candidate)
        self.assertEqual(expected["runs_requested"], 3)
        self.assertEqual(expected["runs_compared"], 2)
        self.assertEqual(expected["runs_unavailable"], 1)
        self.assertEqual(expected["transitions"]["ACCEPTED"], {"ACCEPTED": 1, "INCONCLUSIVE": 0, "REJECTED": 1})
        self.assertEqual([row["source_run_id"] for row in expected["comparisons"]], ids)
        self.assertIn("not found", expected["comparisons"][1]["error"]["message"])
        self.assertEqual(expected["verdict"], "REJECTED")
        self.assertEqual(self.store.compare_contracts([second, missing], candidate)["verdict"], "INCONCLUSIVE")
        with self.assertRaisesRegex(VerifyAnythingError, "distinct evidence run IDs"):
            self.store.compare_contracts([first, first], candidate)
        contract = self.root / "proposal.json"
        contract.write_text(json.dumps(proposal))
        invocation = [sys.executable, "-m", "verify_anything", "compare-contract", "--contract", str(contract),
                      "--evidence-dir", str(self.store.path)]
        actual = subprocess.run([*invocation, *ids], capture_output=True, check=False, timeout=10)
        self.assertEqual(actual.returncode, 1, actual.stderr)
        self.assertEqual(json.loads(actual.stdout), expected)
        duplicated = subprocess.run([*invocation, first, first], capture_output=True, check=False, timeout=10)
        self.assertEqual(duplicated.returncode, 3, duplicated.stderr)
        self.assertEqual([path.read_bytes() for path in manifest_paths], saved)

        original_compare = self.store._compare_contract_from

        def revoke_during_batch(root, run_id, proposed, checkers):
            row = original_compare(root, run_id, proposed, checkers)
            if run_id == second:
                self.store.revoke(first, "withdrew during the batch")
            return row

        with patch.object(self.store, "_compare_contract_from", side_effect=revoke_during_batch):
            withdrawn = self.store.compare_contracts([first, second], candidate)
        self.assertEqual(withdrawn["verdict"], "INCONCLUSIVE")
        self.assertEqual(withdrawn["runs_compared"], 1)
        self.assertIn("revoked", withdrawn["comparisons"][0]["error"]["message"])

    def test_compare_contract_verdict_gate_is_independent_of_proposal_acceptance(self):
        accepted = self.store.write(self.result)
        (self.after / "out").unlink()
        rejected = self.store.write(verify(self.contract, before=self.before, after=self.after))
        missing = "1" * 64
        contract = self.root / "proposal.json"
        contract.write_text(json.dumps(self.contract.to_dict()))
        invocation = [sys.executable, "-m", "verify_anything", "compare-contract", "--contract", str(contract),
                      "--evidence-dir", str(self.store.path), "--preserve-verdicts"]

        for ids, exit_code, status, changed in (
            ([accepted, rejected], 0, "PASS", 0),
            ([rejected], 0, "PASS", 0),
            ([rejected, missing], 2, "INCONCLUSIVE", 0),
        ):
            with self.subTest(ids=ids):
                process = subprocess.run([*invocation, *ids], capture_output=True, check=False, timeout=10)
                self.assertEqual(process.returncode, exit_code, process.stderr)
                report = json.loads(process.stdout)
                self.assertEqual(report, self.store.compare_contracts(ids, self.contract, preserve_verdicts=True))
                self.assertEqual(report["gate"], {
                    "policy": "preserve-verdicts", "status": status, "verdicts_changed": changed,
                })
                self.assertEqual(report["verdict"], "REJECTED")

        proposal = document(declaration("text_contains", {"path": "out", "text": "new marker"}))
        contract.write_text(json.dumps(proposal))
        process = subprocess.run([*invocation, accepted, missing], capture_output=True, check=False, timeout=10)
        self.assertEqual(process.returncode, 1, process.stderr)
        report = json.loads(process.stdout)
        self.assertEqual(report["gate"], {"policy": "preserve-verdicts", "status": "FAIL", "verdicts_changed": 1})
        self.assertEqual(report["runs_unavailable"], 1)
        self.assertEqual(report["transitions"]["ACCEPTED"]["REJECTED"], 1)

    def test_compare_contract_gates_intentional_changes_on_exact_receipt_cohort(self):
        changed = self.store.write(self.result)
        (self.after / "out").write_text("new marker")
        unchanged = self.store.write(verify(self.contract, before=self.before, after=self.after))
        missing = "1" * 64
        proposed = Contract.from_dict(document(declaration("text_contains", {"path": "out", "text": "new marker"})))
        contract_path, policy_path = self.root / "proposal.json", self.root / "policy.json"
        contract_path.write_text(json.dumps(proposed.to_dict()))
        invocation = [sys.executable, "-m", "verify_anything", "compare-contract", "--contract", str(contract_path),
                      "--evidence-dir", str(self.store.path), "--expect-transitions", str(policy_path)]
        wanted = {"original": "ACCEPTED", "proposed": "REJECTED"}
        original_policy = {"schema_version": 1, "proposed_contract_sha256": proposed.sha256,
                           "run_ids": [changed, unchanged], "transitions": {changed: wanted}}

        for ids, declared, status, code, mismatches in (
            ([unchanged, changed], {changed: wanted}, "PASS", 0, []),
            ([changed, unchanged], {}, "FAIL", 1, [changed]),
            ([changed, unchanged], {unchanged: wanted}, "FAIL", 1, [changed, unchanged]),
            ([changed, missing], {changed: wanted, missing: wanted}, "INCONCLUSIVE", 2, []),
            ([changed, missing], {}, "FAIL", 1, [changed]),
        ):
            with self.subTest(ids=ids, declared=declared):
                policy = original_policy | {"run_ids": list(reversed(ids)), "transitions": declared}
                policy_path.write_text(json.dumps(policy))
                process = subprocess.run([*invocation, *ids], capture_output=True, check=False, timeout=10)
                self.assertEqual(process.returncode, code, process.stderr)
                report = json.loads(process.stdout)
                self.assertEqual(report, self.store.compare_contracts(ids, proposed, expected_transitions=policy))
                self.assertEqual(report["gate"]["status"], status)
                self.assertEqual([row["source_run_id"] for row in report["gate"]["mismatches"]], mismatches)
                self.assertEqual(report["gate"]["transitions_declared"], len(declared))
                self.assertEqual(report["runs_unavailable"], int(missing in ids))

        policy_path.write_text(json.dumps(original_policy))
        explicit = subprocess.run([*invocation, changed, unchanged], capture_output=True, check=False, timeout=10)
        implicit = subprocess.run(invocation, capture_output=True, check=False, timeout=10)
        self.assertEqual((explicit.returncode, implicit.returncode), (0, 0), implicit.stderr)
        self.assertEqual(implicit.stdout, explicit.stdout)

        for cohort in ([], [changed, changed], [1], ["not-a-run-id"]):
            with self.subTest(cohort=cohort):
                policy_path.write_text(json.dumps(original_policy | {"run_ids": cohort}))
                process = subprocess.run(invocation, capture_output=True, check=False, timeout=10)
                self.assertEqual(process.returncode, 3, process.stderr)
                self.assertEqual(json.loads(process.stdout)["error"]["code"], "INVALID_TRANSITION_POLICY")

        no_cohort = subprocess.run(invocation[:-2], capture_output=True, check=False, timeout=10)
        self.assertEqual(no_cohort.returncode, 3, no_cohort.stderr)

        for policy, ids, message in (
            (original_policy, [changed], "exactly the requested run IDs"),
            (original_policy | {"proposed_contract_sha256": "0" * 64}, [changed, unchanged], "proposed contract"),
            (original_policy | {"transitions": {missing: wanted}}, [changed, unchanged], "requested run ID"),
            (original_policy | {"transitions": {changed: {"original": [], "proposed": "REJECTED"}}},
             [changed, unchanged], "two distinct verdicts"),
        ):
            with self.subTest(message=message):
                policy_path.write_text(json.dumps(policy))
                process = subprocess.run([*invocation, *ids], capture_output=True, check=False, timeout=10)
                self.assertEqual(process.returncode, 3, process.stderr)
                error = json.loads(process.stdout)["error"]
                self.assertEqual(error["code"], "INVALID_TRANSITION_POLICY")
                self.assertIn(message, error["message"])
        with self.assertRaisesRegex(VerifyAnythingError, "value is not JSON data"):
            self.store.compare_contracts([changed, unchanged], proposed,
                                         expected_transitions=original_policy | {0: True, "extra": True})

    def test_complete_replay_and_version_mismatch(self):
        run_id = self.store.write(self.result)
        original = self.store.read(run_id)["result"]
        self.assertEqual(original, self.result.to_dict())
        self.assertEqual(self.store.replay(run_id).checks, self.result.checks)
        self.assertNotEqual(self.store.replay(run_id).execution_id, self.result.execution_id)
        self.assertEqual(self.store.write(self.result), run_id)

        raw = document(declaration("external", {}))
        registry = {"external": Checker("old", lambda params: None, lambda *_: CheckOutcome(CheckStatus.PASS, "ok"))}
        observed = verify(Contract.from_dict(raw), before=self.before, after=self.after, checkers=registry)
        run_id = self.store.write(observed)
        registry["external"] = Checker("new", lambda params: None, lambda *_: CheckOutcome(CheckStatus.PASS, "ok"))
        with self.assertRaisesRegex(VerifyAnythingError, "checks"):
            self.store.replay(run_id, checkers=registry)

    def test_tampered_artifact_and_manifest_fail_closed(self):
        run_id = self.store.write(self.result)
        bundle = self.store.path / run_id
        blob = next((bundle / "blobs").iterdir())
        blob.write_bytes(b"modified")
        with self.assertRaisesRegex(VerifyAnythingError, "digest mismatch"):
            self.store.read(run_id)
        blob.write_bytes(b"observed")
        manifest = bundle / "manifest.json"
        manifest.write_bytes(manifest.read_bytes() + b" ")
        with self.assertRaisesRegex(VerifyAnythingError, "manifest digest mismatch"):
            self.store.replay(run_id)

    def test_revocation_preserves_original_record(self):
        run_id = self.store.write(self.result)
        original = self.store.read(run_id)
        revoked = self.store.revoke(run_id, "corrected oracle")
        self.assertEqual(revoked, self.store.revocation(run_id))
        self.assertEqual(original, self.store.read(run_id))
        with self.assertRaisesRegex(VerifyAnythingError, "revoked"):
            self.store.replay(run_id)
        with self.assertRaises(VerifyAnythingError):
            self.store.revoke(run_id, "duplicate")

    def test_replay_checks_policy_on_the_root_opened_for_that_run(self):
        from verify_anything.evidence import _replay

        run_id = self.store.write(self.result)
        moved = self.root / "original-store"

        def observe(*args, **kwargs):
            result = _replay(*args, **kwargs)
            self.store.path.rename(moved)
            self.store.path.mkdir()
            EvidenceStore(moved).revoke(run_id, "policy update in original store")
            return result

        with patch("verify_anything.evidence._replay", side_effect=observe):
            with self.assertRaisesRegex(VerifyAnythingError, "revoked"):
                self.store.replay(run_id)

    def test_root_directory_is_synced_before_first_revocation(self):
        run_id = self.store.write(self.result)
        original = os.fsync
        root_identity = self.store.path.stat().st_ino
        syncs = []

        def sync(descriptor):
            syncs.append(os.fstat(descriptor).st_ino)
            if syncs[-1] == root_identity:
                raise OSError("root sync fault")
            return original(descriptor)

        with patch("verify_anything.evidence.os.fsync", side_effect=sync):
            with self.assertRaisesRegex(VerifyAnythingError, "could not be stored"):
                self.store.revoke(run_id, "corrected oracle")
        self.assertEqual(syncs, [root_identity])
        self.assertIsNone(self.store.revocation(run_id))
        self.assertIs(self.store.replay(run_id).verdict, Verdict.ACCEPTED)

    def test_inconsistent_result_is_never_promoted_to_evidence(self):
        checks = self.result.checks
        for inconsistent, reason in (
            (replace(self.result, verdict=Verdict.REJECTED), "verdict disagrees"),
            (replace(self.result, checks=(replace(checks[0], mandatory=1), *checks[1:])),
             "policy checks mismatch"),
            (replace(self.result, observer="local-directory-session/v1"), "observation timestamp"),
        ):
            with self.subTest(reason=reason), self.assertRaisesRegex(VerifyAnythingError, reason):
                self.store.write(inconsistent)
        self.assertFalse(self.store.path.exists())

    def test_atomic_fault_and_concurrent_retry(self):
        for error, diagnostic in (
            (OSError("fault injection"), "could not be stored"),
            (OSError(ENOSPC, "private mount path"), "no space"),
            (OSError(EACCES, "private mount path"), "permission denied"),
        ):
            with self.subTest(diagnostic=diagnostic):
                with patch("verify_anything.evidence._write_file", side_effect=error):
                    with self.assertRaisesRegex(VerifyAnythingError, diagnostic) as failure:
                        self.store.write(self.result)
                self.assertNotIn("private mount path", str(failure.exception))
                self.assertEqual(list(self.store.path.iterdir()), [])
        with ThreadPoolExecutor(max_workers=4) as pool:
            addresses = list(pool.map(self.store.write, (self.result,) * 8))
        self.assertEqual(len(set(addresses)), 1)
        self.assertEqual(len(list(self.store.path.iterdir())), 1)
        self.assertIs(self.store.replay(addresses[0]).verdict, Verdict.ACCEPTED)

    def test_process_exit_at_publication_boundary(self):
        definition = self.root / "contract.json"
        definition.write_text(json.dumps(self.contract.to_dict()))
        script = """
import os
from pathlib import Path
import sys
from unittest.mock import patch
from verify_anything import Contract, EvidenceStore, verify
from verify_anything import evidence

root = Path(sys.argv[1])
stage = sys.argv[2]
store = EvidenceStore(root / stage)
result = verify(Contract.load(root / "contract.json"), before=root / "before", after=root / "after")

if stage == "before-rename":
    write_file = evidence._write_file
    def write_then_exit(directory, name, data):
        write_file(directory, name, data)
        if name == "manifest.json":
            os._exit(74)
    with patch.object(evidence, "_write_file", write_then_exit):
        store.write(result)
else:
    rename = evidence.os.rename
    def rename_then_exit(*args, **kwargs):
        rename(*args, **kwargs)
        os._exit(74)
    with patch.object(evidence.os, "rename", rename_then_exit):
        store.write(result)
"""
        for phase in ("before-rename", "after-rename"):
            with self.subTest(phase=phase):
                child = subprocess.run(
                    [sys.executable, "-c", script, str(self.root), phase], timeout=10, check=False,
                )
                self.assertEqual(child.returncode, 74)
                store = EvidenceStore(self.root / phase)
                entries = list(store.path.iterdir())
                self.assertEqual(len(entries), 1)
                entry = entries[0]
                if phase == "before-rename":
                    self.assertTrue(entry.name.startswith(".staging-"))
                    staged_address = sha256((entry / "manifest.json").read_bytes())
                    with self.assertRaises(VerifyAnythingError):
                        store.read(staged_address)
                else:
                    self.assertIs(store.replay(entry.name).verdict, Verdict.ACCEPTED)
                self.assertIs(store.replay(store.write(self.result)).verdict, Verdict.ACCEPTED)

    def test_unavailable_evidence_read_is_nonmutating(self):
        with self.assertRaisesRegex(VerifyAnythingError, "evidence store does not exist"):
            self.store.read("1" * 64)
        self.assertFalse(self.store.path.exists())
        run_id = self.store.write(self.result)
        alias = self.root / "alias"
        alias.symlink_to(self.store.path)
        with self.assertRaises(VerifyAnythingError):
            EvidenceStore(alias).read(run_id)
        with self.assertRaises(VerifyAnythingError):
            self.store.read("../unrelated")

    def test_cli_distinguishes_missing_store_run_and_bundle_members(self):
        def check(command, run_id, message):
            result = subprocess.run(
                [sys.executable, "-m", "verify_anything", command, run_id, "--evidence-dir", str(self.store.path)],
                capture_output=True, check=False, timeout=10,
            )
            self.assertEqual(result.returncode, 2, result.stderr)
            document = json.loads(result.stdout)
            self.assertEqual(document["verdict"], "INCONCLUSIVE")
            self.assertEqual(document["error"]["code"], "EVIDENCE_UNAVAILABLE")
            self.assertIn(message, document["error"]["message"])

        check("replay", "1" * 64, "evidence store does not exist")
        self.assertFalse(self.store.path.exists())
        run_id = self.store.write(self.result)
        check("inspect", "1" * 64, "run ID was not found in the selected evidence store")
        bundle = self.store.path / run_id
        for member in (bundle / "manifest.json", next((bundle / "blobs").iterdir()), bundle / "blobs"):
            with self.subTest(member=member.name):
                moved = member.with_name("moved-" + member.name)
                member.rename(moved)
                check("replay", run_id, "evidence bundle is incomplete")
                moved.rename(member)
        self.assertEqual(self.store.replay(run_id).verdict, self.result.verdict)


if __name__ == "__main__":
    unittest.main()
