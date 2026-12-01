"""Synthetic validation of private manifest binding, evidence scoring and release limits."""

from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from zipfile import ZipFile

from verify_anything import Contract, EvidenceStore, VerifyAnythingError, __version__, verify
from verify_anything.common import read_json, sha256

from benchmarks.corpus import generate_cases
from benchmarks.evaluator_audit import interventions
from benchmarks.json_pointer_relations import fixture_files, fixtures as pointer_fixtures
from benchmarks.operator_packet import run_method, seal_report, stage_packet, verify_method, verify_packet
from benchmarks.protected_comparison import BASELINES, compare, prepare_plan
from benchmarks.reviewer import run_cases, score
from benchmarks.reviewer_cost import cost_statistics, score_cost
from benchmarks.reviewer_decision import CHECKS as REVIEW_CHECKS, _check_protected_roles, record as record_review
from benchmarks.reviewer_handoff_cases import handoff_panels
from benchmarks.reviewer_labels import audit as audit_labels
from benchmarks.reviewer_labels import build_audit as build_label_audit
from benchmarks.reviewer_lineage import audit
from benchmarks.reviewer_manifest import freeze, load_frozen, now, private_root, write_document
from benchmarks.reviewer_packet import assemble, replay_packet
from benchmarks.reviewer_repeatability import repeat
from benchmarks.reviewer_reproduction import compare as compare_reproduction, inspect_run
from benchmarks.run import canonical, write_tree


def thresholds(*, upper=None) -> dict:
    return {
        "maximum_false_acceptance": 0.02, "maximum_false_rejection": 0.10,
        "minimum_conclusive_coverage": 0.85, "minimum_valid_acceptance_recall": 0.85,
        "minimum_unverifiable_abstention": 0.95,
        "minimum_known_invalid": 1, "minimum_known_valid": 1,
        "minimum_unverifiable": 1, "minimum_critical_invalid": 1,
        "maximum_false_acceptance_upper95": upper,
    }


def make_case(root: Path, name: str, expected: str, final: bytes, *, proof=True, family="software",
              risk="critical", declaration=None, before=None, after=None, directories=(),
              marker="required marker") -> dict:
    folder = root / "inputs" / name
    folder.mkdir(parents=True)
    if declaration is None:
        declaration = {
            "schema_version": 1, "id": f"synthetic-review-{name}", "version": "1.0.0",
            "family": family, "risk": risk, "allowed_changes": ["result.txt", "proof.txt"],
            "evidence": {"required_paths": ["proof.txt"]},
            "checks": [{
                "id": "marker", "type": "text_contains", "mandatory": True,
                "params": {"path": "result.txt", "text": marker},
            }],
        }
    write_document(folder / "contract.json", declaration)
    prior = {"result.txt": b"initial fixture"} if before is None else before
    candidate = {"result.txt": final} if after is None else after
    if after is None and proof:
        candidate["proof.txt"] = b"local synthetic evidence"
    write_tree(folder / "before", prior, directories)
    write_tree(folder / "after", candidate, directories)
    return {
        "id": name, "group": f"synthetic-family-{name}", "family": family, "risk": risk,
        "expected": expected,
        "contract": f"inputs/{name}/contract.json",
        "before": f"inputs/{name}/before",
        "after": f"inputs/{name}/after",
    }


def make_draft(root: Path, cases: list, *, classification="synthetic-validation",
               independence="clustered", design=None, wheel=None) -> None:
    write_document(root / "draft.json", {
        "schema_version": 1, "suite_id": "synthetic-example", "suite_version": "1",
        "reviewer": "synthetic-test", "classification": classification,
        "independence": independence, "thresholds": design or thresholds(), "cases": cases,
        **({"wheel": wheel} if wheel is not None else {}),
    })


def stage_example(root: Path, *, false_accept=False, classification="synthetic-validation",
                  independence="clustered", design=None, namespace=None) -> list:
    prefix = f"{namespace}-" if namespace else ""
    marker = f"required {namespace} marker" if namespace else "required marker"
    valid = f"value with {marker}".encode()
    cases = [
        make_case(root, prefix + "positive", "ACCEPTED", valid, family="software", risk="low", marker=marker),
        make_case(root, prefix + "negative", "REJECTED", marker.encode() if false_accept else b"incorrect value",
                  family="filesystem", risk="critical", marker=marker,
                  before={"result.txt": marker.encode()} if namespace else None),
        make_case(root, prefix + "unknown", "INCONCLUSIVE", valid, proof=False, family="data",
                  risk="medium", marker=marker),
    ]
    make_draft(root, cases, classification=classification, independence=independence, design=design)
    return cases


def run_example(root: Path) -> tuple[str, str]:
    frozen = freeze(root, "draft.json", "manifest.json")
    index = run_cases(root, "manifest.json", frozen, "evidence", "receipts.json")
    return frozen, index


class ReviewerKitTests(unittest.TestCase):
    def test_operator_preflight_checks_exact_method_bytes_without_executing_them(self):
        with TemporaryDirectory() as temporary:
            root = private_root(temporary)
            stage_example(root)
            manifest_sha = freeze(root, "draft.json", "manifest.json")
            manifest = load_frozen(root, "manifest.json", manifest_sha)
            work = root / "operator"
            work.mkdir(mode=0o700)
            implementation = work / "baseline.py"
            protocol = work / "protocol.json"
            protocol_pin = write_document(protocol, {"schema_version": 1, "timeout_seconds": 15})
            options = {"method": "task_tests", "implementation": implementation.name, "protocol": protocol.name}

            def stage(source, name):
                implementation.write_bytes(source)
                pins = {"implementation_sha256": sha256(source), "protocol_sha256": protocol_pin}
                write_document(root / f"{name}-methods.json", {method: pins for method in BASELINES})
                plan_path = f"{name}-plan.json"
                plan_sha = prepare_plan(root, manifest, manifest_sha, f"{name}-methods.json", plan_path)
                stage_packet(root, manifest, manifest_sha, plan_path, plan_sha, name)
                return plan_sha

            pin = stage(b'raise RuntimeError("must not execute during preflight")\n', "valid")
            report = verify_method(root / "valid", work, plan_sha=pin, local_python=True, **options)
            self.assertEqual((report["verified_cases"], report["timeout_seconds"]), (3, 15))
            implementation.write_bytes(b"changed")
            with self.assertRaisesRegex(VerifyAnythingError, "baseline implementation differs"):
                verify_method(root / "valid", work, plan_sha=pin, **options)
            invalid_pin = stage(b"def invalid syntax", "invalid")
            with self.assertRaisesRegex(ValueError, "syntax error on line 1"):
                verify_method(root / "invalid", work, plan_sha=invalid_pin, local_python=True, **options)
            self.assertEqual({path.name for path in work.iterdir()}, {"baseline.py", "protocol.json"})

    def test_preregistered_baseline_coverage_detects_missing_invalid_case_verdicts(self):
        with TemporaryDirectory() as temporary:
            root = private_root(temporary)
            stage_example(root, namespace="coverage-floor")
            draft = read_json((root / "draft.json").read_bytes()) | {
                "classification": "reviewer-held", "wheel": {"path": "example.whl", "sha256": "a" * 64},
            }
            write_document(root / "held.json", draft)
            with patch("benchmarks.reviewer_manifest.verify_installed_wheel"):
                manifest_sha = freeze(root, "held.json", "manifest.json")
                manifest = load_frozen(root, "manifest.json", manifest_sha)
                index_sha = run_cases(root, "manifest.json", manifest_sha, "evidence", "receipts.json")
                candidate = score(root, "manifest.json", manifest_sha, "evidence", "receipts.json", index_sha, "score.json")
                pins = {"implementation_sha256": "1" * 64, "protocol_sha256": "2" * 64}
                write_document(root / "methods.json", {name: pins for name in BASELINES})
                write_document(root / "coverage.json", {"model_judge": {"overall": 66, "REJECTED": 100}})
                plan_sha = prepare_plan(root, manifest, manifest_sha, "methods.json", "plan.json", coverage="coverage.json")
                plan = read_json((root / "plan.json").read_bytes())
                from benchmarks.reviewer_preflight import build_preflight

                preflight = build_preflight(root, manifest_path="manifest.json", manifest_sha=manifest_sha,
                                             refs={"comparison": ("plan.json", plan_sha)})
                self.assertEqual(preflight["baseline_coverage_requirements"]["model_judge"], {
                    "overall": {"minimum_percent": 66, "cases": 3, "minimum_verdicts": 2},
                    "REJECTED": {"minimum_percent": 100, "cases": 1, "minimum_verdicts": 1},
                })
                labels = {case["contract"]["sha256"]: case["expected"] for case in manifest["cases"]}
                baselines = []
                for name in BASELINES:
                    observations = []
                    for row in plan["cases"]:
                        label = labels[row["input"]["contract"]]
                        verdict = "ERROR" if name == "model_judge" and label == "REJECTED" else label
                        observations.append({"id": row["id"], "input_sha256": row["input_sha256"],
                                             "verdict": verdict, "elapsed_ns": 1})
                    path = f"{name}.json"
                    pin = write_document(root / path, {"schema_version": 1, "plan_sha256": plan_sha,
                                                       "method": name, **pins, "observations": observations})
                    baselines.append((path, pin))
                compare_sha = compare(root, manifest=manifest, manifest_sha=manifest_sha,
                                      plan_path="plan.json", plan_sha=plan_sha, candidate_path="score.json",
                                      candidate_sha=candidate["report_sha256"], baselines=baselines, output="comparison.json")
                report = read_json((root / "comparison.json").read_bytes())
                gates = report["baseline_coverage"]["model_judge"]
                self.assertEqual(gates["overall"]["status"], "PASS")
                self.assertEqual(gates["REJECTED"], {"minimum_percent": 100, "verdicts_returned": 0,
                                                     "cases": 1, "status": "FAIL"})
                packet_args = dict(manifest_path="manifest.json", manifest_sha=manifest_sha,
                                   plans=[("comparison", "plan.json", plan_sha)], baselines=baselines,
                                   candidate_run=("receipts.json", index_sha, "evidence"))
                candidate_ref = ("candidate", "score.json", candidate["report_sha256"])
                packet_sha, _ = assemble(root, **packet_args, output="packet.json",
                                         reports=[candidate_ref, ("comparison", "comparison.json", compare_sha)])
                packet, _ = replay_packet(root, manifest_path="manifest.json", packet_path="packet.json", packet_sha=packet_sha)
                self.assertEqual(packet["unresolved_reports"]["comparison"], "FAIL")
                gates["REJECTED"]["status"] = "PASS"
                fabricated = write_document(root / "altered.json", report)
                with self.assertRaisesRegex(VerifyAnythingError, "comparison report differs"):
                    assemble(root, **packet_args, output="invalid.json",
                             reports=[candidate_ref, ("comparison", "altered.json", fabricated)])
                self.assertFalse((root / "invalid.json").exists())

    def test_protected_role_check_rejects_declared_panel_adjudicator_conflicts(self):
        with TemporaryDirectory() as temporary:
            root = private_root(temporary)
            excluded = {"producer", "owner"}
            score = {"mutations": {"adjudicator": "outside"}, "equivalence": {"adjudicator": "outside"}}
            _check_protected_roles(root, {}, score, excluded)
            for key, role, conflict in (("mutations", "mutation", "PRODUCER"), ("equivalence", "equivalence", "OWNER")):
                with self.subTest(role=role), self.assertRaisesRegex(VerifyAnythingError, f"{role} adjudicator conflicts"):
                    _check_protected_roles(root, {}, score | {key: {"adjudicator": conflict}}, excluded)

    def test_preflight_surfaces_unattainable_upper_bound_before_execution(self):
        from benchmarks.reviewer_preflight import build_preflight

        with TemporaryDirectory() as temporary:
            root = private_root(temporary)
            stage_example(root, design=thresholds() | {"maximum_false_acceptance_upper95": 0.02})
            frozen = freeze(root, "draft.json", "manifest.json")
            report = build_preflight(root, manifest_path="manifest.json", manifest_sha=frozen, refs={})
            self.assertFalse(report["preflight_passed"])
            self.assertAlmostEqual(report["best_case_false_acceptance_upper95_if_independent"], 0.95)
            self.assertIn("false_acceptance_bound_requires_independent_invalid_cases", report["blockers"])
            self.assertIn("false_acceptance_bound_unreachable_with_frozen_sample", report["blockers"])
            self.assertEqual(sorted(item.name for item in root.iterdir()), ["draft.json", "inputs", "manifest.json"])

    def test_frozen_kit_drift_blocks_execution_and_legacy_remains_replayable(self):
        with TemporaryDirectory() as temporary:
            root = private_root(temporary)
            stage_example(root)
            frozen = freeze(root, "draft.json", "manifest.json")
            manifest = load_frozen(root, "manifest.json", frozen)
            kit = manifest.pop("reviewer_kit_sha256")
            changed = "a" * 64 if kit != "a" * 64 else "b" * 64
            with patch("benchmarks.reviewer_manifest.reviewer_kit_sha256", return_value=changed):
                with self.assertRaisesRegex(VerifyAnythingError, "kit sources differ"):
                    run_cases(root, "manifest.json", frozen, "evidence", "receipts.json")
                self.assertFalse((root / "evidence").exists())
                self.assertFalse((root / "receipts.json").exists())
                legacy = write_document(root / "legacy.json", manifest)
                self.assertEqual(load_frozen(root, "legacy.json", legacy), manifest)

    def test_blinded_reference_labels_keep_unresolved_and_conflicting_cases(self):
        with TemporaryDirectory() as temporary:
            root = private_root(temporary)
            stage_example(root)
            frozen = freeze(root, "draft.json", "manifest.json")
            manifest = load_frozen(root, "manifest.json", frozen)
            pins = {"implementation_sha256": "1" * 64, "protocol_sha256": "2" * 64}
            write_document(root / "methods.json", {method: pins for method in BASELINES})
            plan_sha = prepare_plan(root, manifest, frozen, "methods.json", "plan.json")
            plan = read_json((root / "plan.json").read_bytes())
            labels = {case["contract"]["sha256"]: case["expected"] for case in manifest["cases"]}

            def ledger(name, reviewer, replace):
                decisions = []
                for case in plan["cases"]:
                    label = labels[case["input"]["contract"]]
                    decisions.append({"id": case["id"], "label": replace.get(label, label)})
                ref = write_document(root / name, {
                    "schema_version": 1, "reviewer": reviewer, "plan_sha256": plan_sha,
                    "labels": decisions,
                })
                return name, ref

            first = ledger("first.json", "first", {"REJECTED": "ACCEPTED"})
            second = ledger("second.json", "second", {"REJECTED": "ACCEPTED", "INCONCLUSIVE": "UNRESOLVED"})
            options = dict(manifest=manifest, manifest_sha=frozen, plan_path="plan.json", plan_sha=plan_sha)
            report_pin, passed = audit_labels(root, **options, ledgers=[first, second], out="labels.json")
            self.assertFalse(passed)
            report = read_json((root / "labels.json").read_bytes())
            self.assertEqual(report["dispositions"], {"match": 1, "frozen_label_conflict": 1, "unresolved": 1})
            self.assertEqual(len(report["critical_cases_needing_review"]), 1)
            self.assertFalse(report["reviewer_independence_verified"])
            with self.assertRaisesRegex(VerifyAnythingError, "repeated reference reviewer"):
                audit_labels(root, **options, ledgers=[first, first], out="duplicate.json")
            with self.assertRaisesRegex(VerifyAnythingError, "at least two distinct"):
                audit_labels(root, **options, ledgers=[first], out="single.json")
            wrong = write_document(root / "comparison.json", {
                "schema_version": 1, "classification": manifest["classification"], "manifest_sha256": frozen,
                "reviewer_report_sha256": "3" * 64, "case_count": 3, "plan_sha256": "4" * 64, "paired": {},
            })
            with self.assertRaisesRegex(VerifyAnythingError, "different blinded plans"):
                assemble(root, manifest_path="manifest.json", manifest_sha=frozen, output="misbound.json",
                         reports=[("labels", "labels.json", report_pin), ("comparison", "comparison.json", wrong)])

    def test_named_profiles_reject_looser_thresholds_and_survive_replay(self):
        with TemporaryDirectory() as temporary:
            root = private_root(temporary)
            stage_example(root)
            draft = read_json((root / "draft.json").read_bytes())
            weak = draft | {"acceptance_profile": "mvp",
                            "thresholds": thresholds() | {"minimum_conclusive_coverage": 0.84}}
            write_document(root / "weak.json", weak)
            with self.assertRaisesRegex(VerifyAnythingError, "mvp requires minimum_conclusive_coverage"):
                freeze(root, "weak.json", "invalid.json")
            research = thresholds(upper=0.02) | {
                "maximum_false_acceptance": 0.01, "minimum_known_invalid": 300, "minimum_known_valid": 300,
            }
            for name, setting in (("minimum_known_invalid", 299), ("maximum_false_acceptance_upper95", None)):
                with self.subTest(gate=name):
                    path = f"{name}.json"
                    write_document(root / path, draft | {"acceptance_profile": "research-v1",
                                                        "thresholds": research | {name: setting}})
                    with self.assertRaisesRegex(VerifyAnythingError, f"research-v1 requires {name}"):
                        freeze(root, path, "invalid.json")
            write_document(root / "research.json", draft | {"acceptance_profile": "research-v1", "thresholds": research})
            frozen = freeze(root, "research.json", "manifest.json")
            index = run_cases(root, "manifest.json", frozen, "evidence", "receipts.json")
            result = score(root, "manifest.json", frozen, "evidence", "receipts.json", index, "report.json")
            self.assertFalse(result["thresholds_met"])
            report = read_json((root / "report.json").read_bytes())
            self.assertEqual(report["acceptance_profile"], "research-v1")
            self.assertEqual(report["gates"]["minimum_known_invalid"]["status"], "FAIL")
            self.assertEqual(report["gates"]["maximum_false_acceptance_upper95"]["status"], "NOT_EVALUABLE")
            options = dict(manifest_path="manifest.json", manifest_sha=frozen)
            assemble(root, **options, output="packet.json", reports=[("candidate", "report.json", result["report_sha256"])])
            packet = read_json((root / "packet.json").read_bytes())
            self.assertEqual(packet["acceptance_profile"], "research-v1")
            relabeled = write_document(root / "relabeled.json", report | {"acceptance_profile": "mvp"})
            with self.assertRaisesRegex(VerifyAnythingError, "different acceptance profile"):
                assemble(root, **options, output="invalid.json", reports=[("candidate", "relabeled.json", relabeled)])
            report["gates"]["maximum_false_acceptance"]["threshold"] = 0.7
            drifted = write_document(root / "drifted.json", report)
            with self.assertRaisesRegex(VerifyAnythingError, "differs from the frozen thresholds"):
                assemble(root, **options, output="invalid.json", reports=[("candidate", "drifted.json", drifted)])

    def test_packet_checks_candidate_veto_presence_and_gate_arithmetic(self):
        with TemporaryDirectory() as temporary:
            root = private_root(temporary)
            stage_example(root)
            frozen, index = run_example(root)
            outcome = score(root, "manifest.json", frozen, "evidence", "receipts.json", index, "report.json")
            self.assertTrue(outcome["thresholds_met"])
            report = read_json((root / "report.json").read_bytes())
            options = dict(manifest_path="manifest.json", manifest_sha=frozen)
            candidate_run = ("receipts.json", index, "evidence")
            assemble(root, **options, output="valid.json", candidate_run=candidate_run,
                     reports=[("candidate", "report.json", outcome["report_sha256"])])
            self.assertEqual(read_json((root / "valid.json").read_bytes())["reports"]["candidate"]["status"], "PASS")
            bound = report["aggregate"]["rates"]["conclusive_coverage"]["exact_binomial_if_cases_were_independent"]
            endpoint = bound["two_sided_95"][0]
            bound["two_sided_95"][0] = endpoint + 2e-16
            roundoff_pin = write_document(root / "roundoff.json", report)
            assemble(root, **options, output="roundoff-packet.json", candidate_run=candidate_run,
                     reports=[("candidate", "roundoff.json", roundoff_pin)])
            bound["two_sided_95"][0] = endpoint
            report["observations"][0]["execution_id"] = "0" * 32
            altered_pin = write_document(root / "altered-observation.json", report)
            with self.assertRaisesRegex(VerifyAnythingError, "candidate score differs from the pinned receipt index"):
                assemble(root, **options, output="invalid.json", candidate_run=candidate_run,
                         reports=[("candidate", "altered-observation.json", altered_pin)])
            for gate in ("zero_critical_false_acceptance", "zero_unverifiable_acceptance",
                         "minimum_accepted_receipt_completeness", "minimum_known_invalid"):
                with self.subTest(missing=gate):
                    gates = {name: value for name, value in report["gates"].items() if name != gate}
                    path = f"{gate}-omitted.json"
                    edited = write_document(root / path, report | {"gates": gates})
                    packet_path = f"{gate}-packet.json"
                    assemble(root, **options, output=packet_path, reports=[("candidate", path, edited)])
                    self.assertEqual(read_json((root / packet_path).read_bytes())["unresolved_reports"],
                                     {"candidate": "NOT_EVALUABLE"})
            edits = (
                ("zero_critical_false_acceptance", {"value": 1}, "status disagrees with its value"),
                ("zero_unverifiable_acceptance", {"value": -1}, "has an invalid value"),
                ("minimum_accepted_receipt_completeness", {"threshold": 0.5}, "differs from the frozen thresholds"),
                ("minimum_known_invalid", {"value": False}, "has an invalid value"),
            )
            for gate, change, message in edits:
                with self.subTest(edited=gate):
                    gates = report["gates"] | {gate: report["gates"][gate] | change}
                    path = f"{gate}-edited.json"
                    edited = write_document(root / path, report | {"gates": gates})
                    with self.assertRaisesRegex(VerifyAnythingError, message):
                        assemble(root, **options, output="rejected.json", reports=[("candidate", path, edited)])
                    self.assertFalse((root / "rejected.json").exists())

    def test_review_packet_reports_missing_sections_and_rejects_mixed_receipt_indexes(self):
        with TemporaryDirectory() as temporary:
            root = private_root(temporary)
            stage_example(root)
            frozen, index = run_example(root)
            candidate = score(root, "manifest.json", frozen, "evidence", "receipts.json", index, "candidate.json")
            candidate_ref = ("candidate", "candidate.json", candidate["report_sha256"])
            options = dict(manifest_path="manifest.json", manifest_sha=frozen)
            address, complete = assemble(root, **options, reports=[candidate_ref], output="packet.json")
            payload = (root / "packet.json").read_bytes()
            report = read_json(payload)
            self.assertEqual(address, sha256(payload))
            self.assertFalse(complete)
            self.assertEqual(report["missing_reports"], ["lineage", "comparison", "repeatability", "cost"])
            self.assertFalse(report["release_qualified"])
            foreign = write_document(root / "cost.json", {
                "schema_version": 1, "classification": "synthetic-validation", "manifest_sha256": frozen,
                "receipt_index_sha256": "a" * 64, "routine_cost_target": "NOT_EVALUABLE",
            })
            with self.assertRaisesRegex(VerifyAnythingError, "different verified executions"):
                assemble(root, **options, reports=[candidate_ref, ("cost", "cost.json", foreign)], output="mixed.json")
            self.assertFalse((root / "mixed.json").exists())

    def test_receipt_completeness_gate_reports_missing_evidence_and_empty_denominator(self):
        with TemporaryDirectory() as temporary:
            root = private_root(temporary)
            stage_example(root)
            frozen, index = run_example(root)
            with patch("benchmarks.reviewer.complete_receipt", return_value=False):
                outcome = score(root, "manifest.json", frozen, "evidence", "receipts.json", index, "incomplete.json")
            report = read_json((root / "incomplete.json").read_bytes())
            self.assertEqual(report["accepted_receipt_completeness"],
                             {"accepted": 1, "complete": 0, "incomplete_case_ids": ["positive"]})
            self.assertEqual(report["gates"]["minimum_accepted_receipt_completeness"]["status"], "FAIL")
            self.assertFalse(outcome["thresholds_met"])
        with TemporaryDirectory() as temporary:
            root = private_root(temporary)
            make_draft(root, [make_case(root, "rejected", "REJECTED", b"incorrect result")])
            frozen, index = run_example(root)
            score(root, "manifest.json", frozen, "evidence", "receipts.json", index, "report.json")
            report = read_json((root / "report.json").read_bytes())
            gate = report["gates"]["minimum_accepted_receipt_completeness"]
            self.assertEqual((gate["status"], gate["observations"]), ("NOT_EVALUABLE", 0))

    def test_equivalence_retains_abstentions_and_rejects_double_counted_roles(self):
        with TemporaryDirectory() as temporary:
            root = private_root(temporary)
            make_draft(root, [
                make_case(root, name, "ACCEPTED", payload, proof=proof) | {"group": "paired"}
                for name, payload, proof in (
                    ("control", b"original required marker", True),
                    ("accepted", b"changed required marker", True),
                    ("abstained", b"missing proof required marker", False),
                )
            ])
            frozen, index = run_example(root)
            header = {"schema_version": 1, "manifest_sha256": frozen, "adjudicator": "test-reviewer"}
            pairs = [{"alternative": name, "control": "control", "relation": "equivalent-output"}
                     for name in ("accepted", "abstained")]
            pin = write_document(root / "equivalence.json", header | {"pairs": pairs})
            options = ("manifest.json", frozen, "evidence", "receipts.json", index)
            score(root, *options, "report.json", equivalence_plan="equivalence.json", equivalence_plan_sha=pin)
            report = read_json((root / "report.json").read_bytes())
            self.assertEqual(report["equivalence"]["total"], 2)
            self.assertEqual(report["equivalence"]["demonstrated"], 1)
            self.assertEqual(report["equivalence"]["pairs"][1]["alternative_verdict"], "INCONCLUSIVE")
            self.assertEqual(report["gates"]["minimum_equivalence_families"]["value"], 1)
            self.assertFalse(report["thresholds_met"])
            cycle = pairs + [{"alternative": "control", "control": "accepted", "relation": "cycle"}]
            invalid = write_document(root / "cycle.json", header | {"pairs": cycle})
            with self.assertRaisesRegex(VerifyAnythingError, "controls must be separate"):
                score(root, *options, "unscored.json", equivalence_plan="cycle.json", equivalence_plan_sha=invalid)

    def test_lineage_audit_binds_the_protected_roster_and_detects_cross_split_origin(self):
        with TemporaryDirectory() as temporary:
            root = private_root(temporary)
            cases = stage_example(root)
            manifest_sha = freeze(root, "draft.json", "manifest.json")

            def member(name, split):
                return {"id": name, "split": split, "repository": f"{name}-repo",
                        "template": f"{name}-template", "rule": f"{name}-rule"}

            development = member("dev", "development")
            regression = member("reg", "regression")
            protected = [member(case["id"], "protected") for case in cases]

            def score_ledger(name, rows):
                path = f"{name}-ledger.json"
                pin = write_document(root / path, {
                    "schema_version": 1, "manifest_sha256": manifest_sha, "cases": rows,
                })
                address, passed = audit(root, manifest_path="manifest.json", manifest_sha=manifest_sha,
                                        lineage_path=path, lineage_sha=pin, output=f"{name}.json")
                payload = (root / f"{name}.json").read_bytes()
                self.assertEqual(address, sha256(payload))
                return passed, read_json(payload)

            passed, clean = score_ledger("clean", [development, regression, *protected])
            self.assertTrue(passed)
            self.assertFalse(clean["independent_origin_verified"])
            cross_split = protected[0] | {"repository": development["repository"].upper(),
                                         "template": regression["template"]}
            repeated_rule = protected[1] | {"rule": protected[2]["rule"]}
            passed, shared = score_ledger("shared", [development, regression, cross_split, repeated_rule, protected[2]])
            self.assertFalse(passed)
            self.assertEqual([entry["dimension"] for entry in shared["cross_split_overlaps"]],
                             ["repository", "template"])
            self.assertEqual([entry["dimension"] for entry in shared["protected_group_conflicts"]], ["rule"])
            forged = shared | {"cross_split_overlaps": [], "protected_group_conflicts": [],
                               "declared_separation_checks_passed": True}
            forged_pin = write_document(root / "edited-audit.json", forged)
            with self.assertRaisesRegex(VerifyAnythingError, "lineage report differs from the original ledger"):
                assemble(root, manifest_path="manifest.json", manifest_sha=manifest_sha, output="invalid.json",
                         reports=[("lineage", "edited-audit.json", forged_pin)],
                         lineage_ledger=("shared-ledger.json", shared["lineage_sha256"]))
            self.assertFalse((root / "invalid.json").exists())
            with self.assertRaisesRegex(VerifyAnythingError, "omits frozen protected cases"):
                score_ledger("omitted", [development, regression, *protected[:-1]])
            self.assertFalse((root / "omitted.json").exists())

    def test_routine_cost_target_requires_complete_receipt_bound_measurements(self):
        with TemporaryDirectory() as temporary:
            root = private_root(temporary)
            stage_example(root)
            manifest_sha, index_sha = run_example(root)
            index = read_json((root / "receipts.json").read_bytes())["cases"]
            basis = b"Synthetic cost accounting and end-to-end timer."
            (root / "basis.md").write_bytes(basis)
            plan_sha = write_document(root / "cost-plan.json", {
                "schema_version": 1, "currency": "USD", "accounting_basis_sha256": sha256(basis),
                "manifest_sha256": manifest_sha, "case_ids": ["positive", "negative"],
            })
            full = {"schema_version": 1, "plan_sha256": plan_sha,
                    "observations": [row | {"task_cost_micros": 500, "verification_cost_micros": 100,
                                            "verification_elapsed_ns": 1_000_000_000} for row in index[:2]]}
            options = dict(manifest_path="manifest.json", manifest_sha=manifest_sha, index_path="receipts.json",
                           index_sha=index_sha, evidence_path="evidence", plan_path="cost-plan.json",
                           plan_sha=plan_sha, basis_path="basis.md")

            def assess(name, ledger):
                path = f"{name}.ledger.json"
                pin = write_document(root / path, ledger)
                output = f"{name}.json"
                return score_cost(root, ledger_path=path, ledger_sha=pin, output=output, **options)[1]

            self.assertEqual(assess("full", full), "PASS")
            self.assertEqual(assess("partial", full | {"observations": full["observations"][:1]}), "NOT_EVALUABLE")
            report = read_json((root / "partial.json").read_bytes())
            self.assertEqual((report["routine_cases"], report["metered_cases"]), (2, 1))
            self.assertEqual(report["verification_latency_p95_ns"], 1_000_000_000)
            packet_options = dict(manifest_path="manifest.json", manifest_sha=manifest_sha)
            candidate = score(root, "manifest.json", manifest_sha, "evidence", "receipts.json", index_sha, "candidate.json")
            candidate_ref = ("candidate", "candidate.json", candidate["report_sha256"])
            cost_bytes = (root / "full.json").read_bytes()
            cost_plan = [("cost", "cost-plan.json", plan_sha)]
            ledger_path = root / "full.ledger.json"
            ledger_bytes = ledger_path.read_bytes()
            replay_inputs = {"plans": cost_plan, "candidate_run": ("receipts.json", index_sha, "evidence"),
                             "cost_inputs": ("basis.md", ledger_path.name, sha256(ledger_bytes))}
            packet_pin, _ = assemble(root, **packet_options, **replay_inputs, output="packet.json",
                                     reports=[candidate_ref, ("cost", "full.json", sha256(cost_bytes))])
            packet = read_json((root / "packet.json").read_bytes())
            self.assertEqual(packet["reports"]["cost"]["status"], "PASS")
            self.assertEqual(packet["plans"]["cost"], {"path": "cost-plan.json", "sha256": plan_sha})
            cost = read_json(cost_bytes)
            review_pin = write_document(root / "review.json", {
                "schema_version": 1, "packet_sha256": packet_pin, "reviewer": "fixture-reviewer",
                "producer": "fixture-producer", "implementation_owner": "fixture-owner", "decided_at": now(),
                "checks": dict.fromkeys(REVIEW_CHECKS, False), "decision": "DEFER",
            })
            review_args = dict(manifest_path="manifest.json", packet_path="packet.json", packet_sha=packet_pin,
                               review_path="review.json", review_sha=review_pin)
            _, accepted = record_review(root, **review_args, output="decision.json")
            self.assertFalse(accepted)
            for source, payload, error in (
                (root / "basis.md", basis, "accounting basis differs"),
                (ledger_path, ledger_bytes, "cost study input SHA-256 differs"),
            ):
                with self.subTest(source=source.name):
                    source.write_bytes(payload + b"\n")
                    with self.assertRaisesRegex(VerifyAnythingError, error):
                        record_review(root, **review_args, output="invalid-review.json")
                    self.assertFalse((root / "invalid-review.json").exists())
                    source.write_bytes(payload)
            adjusted = [cost["observations"][0] | {"verification_cost_micros": 0, "cost_ratio": 0.0},
                        *cost["observations"][1:]]
            adjusted_pin = write_document(root / "adjusted-cost.json",
                                          cost | {"observations": adjusted} | cost_statistics(adjusted))
            with self.assertRaisesRegex(VerifyAnythingError, "cost report differs from the original ledger"):
                assemble(root, **packet_options, **replay_inputs, output="invalid.json",
                         reports=[candidate_ref, ("cost", "adjusted-cost.json", adjusted_pin)])
            remaining = cost["observations"][:1]
            dropped = write_document(root / "dropped.json", cost | cost_statistics(remaining) | {"observations": remaining})
            with self.assertRaisesRegex(VerifyAnythingError, "cost observations differ from the planned cases"):
                assemble(root, **packet_options, output="invalid.json",
                         reports=[candidate_ref, ("cost", "dropped.json", dropped)], plans=cost_plan)
            edits = (
                ({"paired_verification_cost_micros": 0}, "summary disagrees"),
                ({"observations": [cost["observations"][0] | {"evidence_sha256": "a" * 64}, *cost["observations"][1:]]},
                 "different candidate evidence"),
            )
            for edit, message in edits:
                with self.subTest(message=message):
                    path = f"edited-{message.split()[0]}.json"
                    pin = write_document(root / path, cost | edit)
                    with self.assertRaisesRegex(VerifyAnythingError, message):
                        assemble(root, **packet_options, output="invalid.json", reports=[candidate_ref, ("cost", path, pin)])
                    self.assertFalse((root / "invalid.json").exists())
            bad = full["observations"][0] | {"evidence_sha256": "0" * 64}
            with self.assertRaisesRegex(VerifyAnythingError, "different verifier evidence"):
                assess("bad", full | {"observations": [bad]})

    def test_mutant_panel_keeps_abstention_in_denominator_and_rejects_invalid_pairs(self):
        with TemporaryDirectory() as temporary:
            root = private_root(temporary)
            make_draft(root, [
                make_case(root, "control", "ACCEPTED", b"required marker") | {"group": "paired"},
                make_case(root, "killed", "REJECTED", b"invalid output") | {"group": "paired"},
                make_case(root, "survived", "REJECTED", b"required marker", proof=False) | {"group": "paired"},
                make_case(root, "unpaired", "ACCEPTED", b"other required marker"),
            ])
            manifest_sha = freeze(root, "draft.json", "manifest.json")
            plan = {"schema_version": 1, "manifest_sha256": manifest_sha, "adjudicator": "test-reviewer",
                    "pairs": [{"mutant": name, "control": "control", "operator": "changed-output"}
                              for name in ("killed", "survived")]}
            path = "mutations.json"
            plan_sha = write_document(root / path, plan)
            index_sha = run_cases(root, "manifest.json", manifest_sha, "evidence", "receipts.json",
                                  mutation_plan=path, mutation_plan_sha=plan_sha)
            index = read_json((root / "receipts.json").read_bytes())
            self.assertEqual(index["panel_sha256"], {"mutation": plan_sha})
            options = ("manifest.json", manifest_sha, "evidence", "receipts.json", index_sha)
            substituted = write_document(root / "substituted.json", plan | {"pairs": plan["pairs"][:1]})
            with self.assertRaisesRegex(VerifyAnythingError, "recorded before execution"):
                score(root, *options, "substituted-report.json", mutation_plan="substituted.json",
                      mutation_plan_sha=substituted)
            with self.assertRaisesRegex(VerifyAnythingError, "recorded before execution"):
                score(root, *options, "omitted-panel.json")
            wrong = write_document(root / "wrong.json", plan | {
                "pairs": [plan["pairs"][0] | {"control": "unpaired"}],
            })
            with self.assertRaisesRegex(VerifyAnythingError, "matching group"):
                score(root, *options, "unscored.json", mutation_plan="wrong.json", mutation_plan_sha=wrong)
            self.assertFalse((root / "unscored.json").exists())
            result = score(root, *options, "report.json", mutation_plan=path, mutation_plan_sha=plan_sha)
            report = read_json((root / "report.json").read_bytes())
            self.assertFalse(result["thresholds_met"])
            self.assertEqual(report["mutations"]["operators"], {"changed-output": {"killed": 1, "total": 2}})
            self.assertEqual(report["mutations"]["critical_survivors"], ["survived"])
            self.assertEqual(report["mutations"]["pairs"][1]["mutant_verdict"], "INCONCLUSIVE")
            self.assertEqual(report["gates"]["minimum_mutant_detection"]["value"], 0.5)
            self.assertEqual(report["gates"]["zero_critical_mutant_survivors"]["status"], "FAIL")
            self.assertEqual(report["gates"]["all_mutation_controls_accepted"]["status"], "PASS")

    def test_protected_reports_cannot_pass_with_both_panels_missing(self):
        with TemporaryDirectory() as temporary:
            root = private_root(temporary)
            cases = stage_example(root, namespace="missing-panel")
            draft = read_json((root / "draft.json").read_bytes())
            write_document(root / "held.json", draft | {
                "classification": "reviewer-held", "wheel": {"path": "example.whl", "sha256": "a" * 64},
                "cases": cases,
            })
            with patch("benchmarks.reviewer_manifest.verify_installed_wheel"):
                frozen = freeze(root, "held.json", "manifest.json")
                index = run_cases(root, "manifest.json", frozen, "evidence", "receipts.json")
                result = score(root, "manifest.json", frozen, "evidence", "receipts.json", index, "report.json")
                report = read_json((root / "report.json").read_bytes())
                self.assertFalse(result["thresholds_met"])
                self.assertEqual(report["gates"]["minimum_mutant_detection"]["status"], "NOT_EVALUABLE")
                self.assertEqual(report["gates"]["minimum_demonstrated_alternatives"]["status"], "NOT_EVALUABLE")
                assemble(root, manifest_path="manifest.json", manifest_sha=frozen, output="packet.json",
                         reports=[("candidate", "report.json", result["report_sha256"])])
                packet = read_json((root / "packet.json").read_bytes())
                self.assertEqual(packet["reports"]["candidate"]["status"], "NOT_EVALUABLE")

    def test_protected_packet_requires_blind_labels_and_exposes_baseline_without_verdicts(self):
        with TemporaryDirectory() as temporary:
            root = private_root(temporary)
            stage_example(root, namespace="blind-label")
            draft = read_json((root / "draft.json").read_bytes()) | {
                "classification": "reviewer-held", "wheel": {"path": "example.whl", "sha256": "a" * 64},
            }
            write_document(root / "held.json", draft)
            with patch("benchmarks.reviewer_manifest.verify_installed_wheel"):
                frozen = freeze(root, "held.json", "manifest.json")
                index = run_cases(root, "manifest.json", frozen, "evidence", "receipts.json")
                candidate = score(root, "manifest.json", frozen, "evidence", "receipts.json", index, "candidate.json")
                manifest = load_frozen(root, "manifest.json", frozen)
                method_pins = {"implementation_sha256": "1" * 64, "protocol_sha256": "2" * 64}
                write_document(root / "methods.json", {method: method_pins for method in BASELINES})
                plan_sha = prepare_plan(root, manifest, frozen, "methods.json", "plan.json")
                plan = read_json((root / "plan.json").read_bytes())
                originals = {case["contract"]["sha256"]: case["expected"] for case in manifest["cases"]}
                labels = [{"id": row["id"], "label": originals[row["input"]["contract"]]} for row in plan["cases"]]
                ledgers = [(name, write_document(root / name, {
                    "schema_version": 1, "reviewer": reviewer, "plan_sha256": plan_sha, "labels": labels,
                })) for name, reviewer in (("one.json", "one"), ("two.json", "two"))]
                label_pin, passed = audit_labels(root, manifest=manifest, manifest_sha=frozen, plan_path="plan.json",
                                                 plan_sha=plan_sha, ledgers=ledgers, out="labels.json")
                self.assertTrue(passed)
                baseline_refs = []
                for method in BASELINES:
                    observations = [{"id": row["id"], "input_sha256": row["input_sha256"], "elapsed_ns": 1,
                                     "verdict": "ERROR" if method == "model_judge" else label["label"]}
                                    for row, label in zip(plan["cases"], labels, strict=True)]
                    path = f"{method}.json"
                    pin = write_document(root / path, {
                        "schema_version": 1, "plan_sha256": plan_sha, "method": method,
                        **method_pins, "observations": observations,
                    })
                    baseline_refs.append((path, pin))
                paired = compare(root, manifest=manifest, manifest_sha=frozen, plan_path="plan.json", plan_sha=plan_sha,
                                 candidate_path="candidate.json", candidate_sha=candidate["report_sha256"],
                                 baselines=baseline_refs, output="comparison.json")
                reports = [("candidate", "candidate.json", candidate["report_sha256"]),
                           ("comparison", "comparison.json", paired)]
                options = dict(manifest_path="manifest.json", manifest_sha=frozen)
                members = [(row["id"], "protected") for row in manifest["cases"]]
                members += [("fixture-dev", "development"), ("fixture-reg", "regression")]
                lineage_pin = write_document(root / "lineage-ledger.json", {
                    "schema_version": 1, "manifest_sha256": frozen, "cases": [
                        {"id": name, "split": split, "repository": f"repo-{name}",
                         "template": f"template-{name}", "rule": f"rule-{name}"}
                        for name, split in members
                    ],
                })
                lineage_report, passed = audit(root, **options, lineage_path="lineage-ledger.json",
                                               lineage_sha=lineage_pin, output="lineage.json")
                self.assertTrue(passed)
                reports.append(("lineage", "lineage.json", lineage_report))
                header = {"schema_version": 1, "classification": "reviewer-held", "manifest_sha256": frozen,
                          "wheel_sha256": draft["wheel"]["sha256"]}
                for role, fields in {
                    "repeatability": {"repeatability_target_met": True},
                    "cost": {"routine_cost_target": "PASS", "receipt_index_sha256": index},
                }.items():
                    path = f"{role}.json"
                    reports.append((role, path, write_document(root / path, header | fields)))
                _, complete = assemble(root, **options, reports=reports, output="missing-labels.json")
                self.assertFalse(complete)
                packet = read_json((root / "missing-labels.json").read_bytes())
                self.assertEqual(packet["missing_reports"], ["labels", "reproduction"])
                other_index = run_cases(root, "manifest.json", frozen, "other-evidence", "other-index.json")
                readiness = inspect_run(root, **options, run=("secondary", "other-index.json", other_index, "other-evidence"))
                self.assertEqual(readiness["replay_disagreements"], 0)
                self.assertFalse(readiness["required_panels_verified"])
                self.assertFalse(readiness["ready_for_comparison"])
                repro_pin, status = compare_reproduction(
                    root, **options, primary=("primary", "receipts.json", index, "evidence"),
                    reproduction=("secondary", "other-index.json", other_index, "other-evidence"),
                    output="reproduction.json",
                )
                self.assertEqual(status, "NOT_EVALUABLE")
                reports += [("labels", "labels.json", label_pin), ("reproduction", "reproduction.json", repro_pin)]
                _, complete = assemble(root, **options, reports=reports, output="missing-ledgers.json")
                self.assertTrue(complete)
                missing = read_json((root / "missing-ledgers.json").read_bytes())["unresolved_reports"]
                self.assertEqual((missing["labels"], missing["lineage"]), ("NOT_EVALUABLE", "NOT_EVALUABLE"))
                label_inputs = {"plans": [("labels", "plan.json", plan_sha)], "ledgers": ledgers}
                evidence_inputs = label_inputs | {"plans": [*label_inputs["plans"], ("comparison", "plan.json", plan_sha)],
                                                 "baselines": baseline_refs,
                                                 "lineage_ledger": ("lineage-ledger.json", lineage_pin),
                                                 "candidate_run": ("receipts.json", index, "evidence"),
                                                 "reproduction_run": ("other-index.json", other_index, "other-evidence")}
                _, complete = assemble(root, **options, **evidence_inputs, reports=reports, output="complete.json")
                self.assertTrue(complete)
                packet = read_json((root / "complete.json").read_bytes())
                self.assertEqual(packet["reports"]["labels"]["status"], "PASS")
                self.assertEqual(packet["unresolved_reports"],
                                 {"candidate": "NOT_EVALUABLE", "comparison": "NOT_EVALUABLE",
                                  "reproduction": "NOT_EVALUABLE", "repeatability": "NOT_EVALUABLE",
                                  "cost": "NOT_EVALUABLE"})
                self.assertFalse(packet["release_qualified"])
                decision = {
                    "schema_version": 1, "packet_sha256": sha256((root / "complete.json").read_bytes()),
                    "reviewer": "independent-reviewer", "producer": "producer", "implementation_owner": "maintainer",
                    "decided_at": now(), "checks": dict.fromkeys(REVIEW_CHECKS, True), "decision": "DEFER",
                }
                review_pin = write_document(root / "decision.json", decision)
                arguments = dict(manifest_path="manifest.json", packet_path="complete.json",
                                 packet_sha=decision["packet_sha256"])
                record_pin, accepted = record_review(
                    root, **arguments, review_path="decision.json", review_sha=review_pin, output="decision-record.json",
                )
                record_bytes = (root / "decision-record.json").read_bytes()
                self.assertEqual(record_pin, sha256(record_bytes))
                self.assertFalse(accepted)
                record = read_json(record_bytes)
                self.assertEqual(record["unresolved_reports"], packet["unresolved_reports"])
                self.assertFalse(record["release_qualified"])
                accept_pin = write_document(root / "accept.json", decision | {"decision": "ACCEPT"})
                with self.assertRaisesRegex(VerifyAnythingError, "complete reviewer-held packet with resolved gates"):
                    record_review(root, **arguments, review_path="accept.json", review_sha=accept_pin, output="bad-review.json")
                for field, labeler in (("producer", "ONE"), ("implementation_owner", "TWO")):
                    with self.subTest(conflict=field):
                        conflict_accept = write_document(root / f"accept-{field}.json", decision | {
                            "decision": "ACCEPT", field: labeler,
                        })
                        with self.assertRaisesRegex(VerifyAnythingError, "label reviewer conflicts"):
                            record_review(root, **arguments, review_path=f"accept-{field}.json",
                                          review_sha=conflict_accept, output="bad-review.json")
                for role in ("producer", "implementation_owner"):
                    with self.subTest(reproduction_conflict=role):
                        pin = write_document(root / f"accept-reproduction-{role}.json",
                                             decision | {"decision": "ACCEPT", role: "SECONDARY"})
                        with self.assertRaisesRegex(VerifyAnythingError, "reproduction operator conflicts"):
                            record_review(root, **arguments, review_path=f"accept-reproduction-{role}.json",
                                          review_sha=pin, output="bad-review.json")
                        self.assertFalse((root / "bad-review.json").exists())
                conflict_defer = write_document(root / "defer-conflict.json", decision | {"producer": "ONE"})
                _, accepted = record_review(root, **arguments, review_path="defer-conflict.json",
                                            review_sha=conflict_defer, output="deferred-conflict.json")
                self.assertFalse(accepted)
                conflict_pin = write_document(root / "conflict.json", decision | {"reviewer": "MAINTAINER"})
                with self.assertRaisesRegex(VerifyAnythingError, "reviewer must be distinct"):
                    record_review(root, **arguments, review_path="conflict.json", review_sha=conflict_pin,
                                  output="bad-review.json")
                edited_packet = write_document(root / "edited-packet.json", packet | {"unresolved_reports": {}})
                edited_review = write_document(root / "edited-decision.json", decision | {"packet_sha256": edited_packet})
                with self.assertRaisesRegex(VerifyAnythingError, "packet differs from its pinned reports"):
                    record_review(root, manifest_path="manifest.json", packet_path="edited-packet.json",
                                  packet_sha=edited_packet, review_path="edited-decision.json",
                                  review_sha=edited_review, output="bad-review.json")
                self.assertFalse((root / "bad-review.json").exists())
                lineage_ledger = root / "lineage-ledger.json"
                lineage_bytes = lineage_ledger.read_bytes()
                lineage_ledger.write_bytes(lineage_bytes + b"\n")
                with self.assertRaisesRegex(VerifyAnythingError, "lineage ledger SHA-256 differs"):
                    record_review(root, **arguments, review_path="decision.json", review_sha=review_pin,
                                  output="bad-review.json")
                lineage_ledger.write_bytes(lineage_bytes)
                edited_comparison = read_json((root / "comparison.json").read_bytes())
                edited_comparison["methods"]["model_judge"]["execution"]["verdicts_returned"] = len(labels)
                edited_comparison_pin = write_document(root / "edited-comparison.json", edited_comparison)
                edited_reports = [reports[0], ("comparison", "edited-comparison.json", edited_comparison_pin)]
                assemble(root, **options, reports=edited_reports, output="missing-baselines.json")
                self.assertEqual(read_json((root / "missing-baselines.json").read_bytes())["unresolved_reports"]["comparison"],
                                 "NOT_EVALUABLE")
                with self.assertRaisesRegex(VerifyAnythingError, "differs from the blinded plan and original baseline results"):
                    assemble(root, **options, reports=edited_reports, plans=[("comparison", "plan.json", plan_sha)],
                             baselines=baseline_refs, output="bad.json")
                baseline = root / baseline_refs[0][0]
                original_baseline = baseline.read_bytes()
                baseline.write_bytes(original_baseline + b"\n")
                with self.assertRaisesRegex(VerifyAnythingError, "SHA-256 differs from its pin"):
                    record_review(root, **arguments, review_path="decision.json", review_sha=review_pin,
                                  output="bad-review.json")
                baseline.write_bytes(original_baseline)
                audit_report = read_json((root / "labels.json").read_bytes())
                edited_pin = write_document(root / "edited-labels.json", audit_report | {"label_review_passed": False})
                with self.assertRaisesRegex(VerifyAnythingError, "dispositions disagree"):
                    assemble(root, **options, reports=[("labels", "edited-labels.json", edited_pin)], output="bad.json")
                altered = audit_report["observations"][0]
                altered["reviewer_labels"]["one"] = "UNRESOLVED"
                changed_pin = write_document(root / "changed-vote.json", audit_report)
                with self.assertRaisesRegex(VerifyAnythingError, "differs from the blinded plan and original reviewer ledgers"):
                    assemble(root, **options, **label_inputs, reports=[("labels", "changed-vote.json", changed_pin)],
                             output="bad.json")
                ledger = root / ledgers[0][0]
                original_ledger = ledger.read_bytes()
                ledger.write_bytes(original_ledger + b"\n")
                with self.assertRaisesRegex(VerifyAnythingError, "SHA-256 differs from its pin"):
                    record_review(root, **arguments, review_path="decision.json", review_sha=review_pin,
                                  output="bad-review.json")
                ledger.write_bytes(original_ledger)
                secondary = read_json((root / "other-index.json").read_bytes())["cases"][0]["evidence_sha256"]

                def withdraw_after_reproduction(*args, **kwargs):
                    checked = build_label_audit(*args, **kwargs)
                    EvidenceStore(root / "other-evidence").revoke(secondary, "synthetic late second-run withdrawal")
                    return checked

                with (patch("benchmarks.reviewer_packet.build_audit", side_effect=withdraw_after_reproduction),
                      self.assertRaisesRegex(VerifyAnythingError, "evidence run has been revoked")):
                    record_review(root, **arguments, review_path="decision.json", review_sha=review_pin,
                                  output="revoked-reproduction-review.json")
                self.assertFalse((root / "revoked-reproduction-review.json").exists())
                receipts = read_json((root / "receipts.json").read_bytes())
                EvidenceStore(root / "evidence").revoke(receipts["cases"][0]["evidence_sha256"], "synthetic review test")
                with self.assertRaisesRegex(VerifyAnythingError, "evidence run has been revoked"):
                    record_review(root, **arguments, review_path="decision.json", review_sha=review_pin,
                                  output="bad-review.json")
                self.assertFalse((root / "bad-review.json").exists())

    def test_two_environment_reproduction_replays_fresh_receipts_and_pins_primary_run(self):
        with TemporaryDirectory() as temporary:
            root = private_root(temporary)
            stage_example(root)
            frozen, index = run_example(root)
            with patch("verify_anything.engine.platform.release", return_value="distinct-test-runtime"):
                other = run_cases(root, "manifest.json", frozen, "other-evidence", "other.json")
            options = dict(manifest_path="manifest.json", manifest_sha=frozen)
            original = ("primary", "receipts.json", index, "evidence")
            replica = ("replica", "other.json", other, "other-evidence")
            first = inspect_run(root, **options, run=original)
            second = inspect_run(root, **options, run=replica)
            self.assertTrue(first["ready_for_comparison"] and second["ready_for_comparison"])
            self.assertEqual((first["case_count"], second["replay_disagreements"]), (3, 0))
            self.assertNotEqual(first["environment_sha256"], second["environment_sha256"])
            self.assertFalse(second["operator_independence_verified"])
            with (
                patch.object(EvidenceStore, "read", side_effect=AssertionError("read began before checking the index")),
                self.assertRaisesRegex(VerifyAnythingError, "receipt index digest mismatch"),
            ):
                inspect_run(root, **options, run=("replica", "other.json", "0" * 64, "other-evidence"))
            pin, status = compare_reproduction(root, **options, primary=original, reproduction=replica,
                                             output="reproduction.json")
            self.assertEqual(status, "PASS")
            report = read_json((root / "reproduction.json").read_bytes())
            self.assertEqual(report["matching_verdicts"], 3)
            self.assertFalse(report["operator_independence_verified"])
            self.assertEqual(report["preregistered_panel_sha256"], {})
            candidate = score(root, "manifest.json", frozen, "other-evidence", "other.json", other, "candidate.json")
            with self.assertRaisesRegex(VerifyAnythingError, "different primary run"):
                assemble(root, **options, output="packet.json", reports=[
                    ("candidate", "candidate.json", candidate["report_sha256"]),
                    ("reproduction", "reproduction.json", pin),
                ])
            with self.assertRaisesRegex(VerifyAnythingError, "different receipt index"):
                compare_reproduction(root, **options, primary=original, reproduction=("replica", *original[1:]),
                                     output="duplicate.json")
            replay = EvidenceStore.replay

            def replay_with_mismatch(store, address):
                if store.path.name == "other-evidence":
                    raise VerifyAnythingError("evidence replay disagrees on checks")
                return replay(store, address)

            with patch.object(EvidenceStore, "replay", replay_with_mismatch):
                preview = inspect_run(root, **options, run=replica)
                self.assertFalse(preview["ready_for_comparison"])
                self.assertEqual(preview["replay_disagreements"], 3)
                _, mismatch = compare_reproduction(root, **options, primary=original, reproduction=replica,
                                                   output="disagreement.json")
            self.assertEqual(mismatch, "FAIL")
            failed = read_json((root / "disagreement.json").read_bytes())
            self.assertEqual(failed["matching_verdicts"], 3)
            self.assertEqual(failed["replay_disagreement_case_ids"], ["positive", "negative", "unknown"])
            scored = score(root, "manifest.json", frozen, "evidence", "receipts.json", index, "primary-score.json")
            candidate_ref = ("candidate", "primary-score.json", scored["report_sha256"])
            replay_sources = {"candidate_run": original[1:], "reproduction_run": replica[1:]}
            assemble(root, **options, output="matching-packet.json",
                     reports=[candidate_ref, ("reproduction", "reproduction.json", pin)], **replay_sources)
            matching = read_json((root / "matching-packet.json").read_bytes())
            self.assertEqual(matching["reports"]["reproduction"]["status"], "PASS")
            cases = report["observations"]
            changed_case = cases[0] | {"reproduced_evidence_sha256": "a" * 64}
            changed_report = write_document(root / "changed-secondary-report.json",
                                            report | {"observations": [changed_case, *cases[1:]]})
            with self.assertRaisesRegex(VerifyAnythingError, "reproduction report differs from the pinned receipt indexes"):
                assemble(root, **options, output="invalid-rows.json", **replay_sources,
                         reports=[candidate_ref, ("reproduction", "changed-secondary-report.json", changed_report)])
            edits = (
                (failed | {"replay_disagreement_case_ids": [], "technical_reproduction": "PASS"},
                 "agreement summary disagrees"),
                (report | {"observations": [cases[0] | {"primary_evidence_sha256": "a" * 64}, *cases[1:]]},
                 "different candidate evidence"),
                (report | {"observations": [cases[0] | {
                    "reproduced_evidence_sha256": cases[0]["primary_evidence_sha256"],
                }, *cases[1:]]}, "reused reproduction observation"),
            )
            for number, (edited_report, message) in enumerate(edits):
                with self.subTest(message=message):
                    path = f"edited-rows-{number}.json"
                    edited = write_document(root / path, edited_report)
                    with self.assertRaisesRegex(VerifyAnythingError, message):
                        assemble(root, **options, output="invalid-rows.json",
                                 reports=[candidate_ref, ("reproduction", path, edited)])
                    self.assertFalse((root / "invalid-rows.json").exists())
            changed_index = read_json((root / "other.json").read_bytes()) | {"panel_sha256": {"mutation": "a" * 64}}
            changed_pin = write_document(root / "changed-index.json", changed_index)
            preview = inspect_run(root, **options, run=("replica", "changed-index.json", changed_pin, "other-evidence"))
            self.assertFalse(preview["required_panels_verified"])
            self.assertFalse(preview["ready_for_comparison"])
            with (
                patch.object(EvidenceStore, "read", side_effect=AssertionError("replay began before panel validation")),
                self.assertRaisesRegex(VerifyAnythingError, "different preregistered panels"),
            ):
                compare_reproduction(root, **options, primary=original,
                                     reproduction=("replica", "changed-index.json", changed_pin, "other-evidence"),
                                     output="different-panels.json")

            def replay_replica_and_withdraw_primary(store, address):
                outcome = replay(store, address)
                if address == cases[0]["reproduced_evidence_sha256"]:
                    EvidenceStore(root / "evidence").revoke(cases[0]["primary_evidence_sha256"],
                                                           "synthetic withdrawal during secondary replay")
                return outcome

            with (patch.object(EvidenceStore, "replay", replay_replica_and_withdraw_primary),
                  self.assertRaisesRegex(VerifyAnythingError, "evidence run has been revoked")):
                compare_reproduction(root, **options, primary=original, reproduction=replica,
                                     output="late-withdrawal.json")
            self.assertFalse((root / "late-withdrawal.json").exists())
            with self.assertRaisesRegex(VerifyAnythingError, "evidence run has been revoked"):
                inspect_run(root, **options, run=original)
            with self.assertRaisesRegex(VerifyAnythingError, "environment summary disagrees"):
                edited = write_document(root / "edited-reproduction.json", report | {"distinct_environments": False})
                assemble(root, **options, output="invalid-environments.json",
                         reports=[("reproduction", "edited-reproduction.json", edited)])

    def test_repeatability_keeps_stable_wrong_verdict_separate_from_label_agreement(self):
        with TemporaryDirectory() as temporary:
            root = private_root(temporary)
            stage_example(root, false_accept=True)
            manifest_sha = freeze(root, "draft.json", "manifest.json")
            panel_sha = write_document(root / "panel.json", {
                "schema_version": 1, "manifest_sha256": manifest_sha, "case_ids": ["negative", "unknown"],
            })
            options = dict(manifest_path="manifest.json", manifest_sha=manifest_sha, panel_path="panel.json",
                           evidence_path="repeat-evidence", output="repeat.json")
            with self.assertRaisesRegex(VerifyAnythingError, "panel SHA-256 differs"):
                repeat(root, panel_sha="0" * 64, **options)
            self.assertFalse((root / "repeat-evidence").exists())
            outcome = repeat(root, panel_sha=panel_sha, **options)
            payload = (root / "repeat.json").read_bytes()
            report = read_json(payload)
            self.assertEqual(outcome["report_sha256"], sha256(payload))
            self.assertEqual(report["verified_executions"], 20)
            self.assertEqual(report["stable_cases"], 2)
            self.assertEqual(report["cases_matching_label_on_every_repetition"], 1)
            self.assertFalse(outcome["repeatability_target_met"])
            observations = [row for case in report["cases"] for row in case["observations"]]
            self.assertEqual(len({row["evidence_sha256"] for row in observations}), 20)
            evidence = EvidenceStore(root / "repeat-evidence")
            self.assertEqual(evidence.replay(observations[0]["evidence_sha256"]).verdict.value, "ACCEPTED")
            packet_options = dict(manifest_path="manifest.json", manifest_sha=manifest_sha)
            reference = ("repeatability", "repeat.json", outcome["report_sha256"])
            plan_ref = [("repeatability", "panel.json", panel_sha)]
            replay_sources = {"plans": plan_ref, "repeatability_evidence": "repeat-evidence"}
            assemble(root, **packet_options, output="packet.json", reports=[reference], **replay_sources)
            self.assertEqual(read_json((root / "packet.json").read_bytes())["reports"]["repeatability"]["status"], "FAIL")
            altered = report["cases"][0]["observations"][0]
            altered["elapsed_ns"] += 1
            updated = write_document(root / "updated-latency.json", report)
            with self.assertRaisesRegex(VerifyAnythingError, "repeatability report differs from the original replayed receipts"):
                assemble(root, **packet_options, output="invalid.json", **replay_sources,
                         reports=[("repeatability", "updated-latency.json", updated)])
            altered["elapsed_ns"] -= 1
            evidence.revoke(altered["evidence_sha256"], "synthetic repeatability replay test")
            with self.assertRaisesRegex(VerifyAnythingError, "evidence run has been revoked"):
                assemble(root, **packet_options, output="invalid.json", reports=[reference], **replay_sources)
            self.assertFalse((root / "invalid.json").exists())
            other_panel = write_document(root / "other-panel.json", {
                "schema_version": 1, "manifest_sha256": manifest_sha, "case_ids": ["positive", "unknown"],
            })
            repeat(root, manifest_path="manifest.json", manifest_sha=manifest_sha, panel_path="other-panel.json",
                   panel_sha=other_panel, evidence_path="other-evidence", output="other-repeat.json")
            other_report = read_json((root / "other-repeat.json").read_bytes())
            substitution = write_document(root / "substitution.json", other_report | {"panel_sha256": panel_sha})
            with self.assertRaisesRegex(VerifyAnythingError, "repeatability observations differ from the planned cases"):
                assemble(root, **packet_options, output="invalid.json",
                         reports=[("repeatability", "substitution.json", substitution)], plans=plan_ref)
            for path, edit, message in (
                ("inflated.json", report | {"repeatability_target_met": True}, "summary disagrees"),
                ("duplicate.json", report | {"cases": [report["cases"][0] | {
                    "observations": [observations[0], observations[0], *observations[2:10]],
                }, report["cases"][1]]}, "repeated repeatability observation"),
            ):
                with self.subTest(path=path):
                    pin = write_document(root / path, edit)
                    with self.assertRaisesRegex(VerifyAnythingError, message):
                        assemble(root, **packet_options, output="invalid.json", reports=[("repeatability", path, pin)])
                    self.assertFalse((root / "invalid.json").exists())

    def test_operator_packet_copies_only_pinned_inputs_without_private_case_paths(self):
        with TemporaryDirectory() as temporary:
            root = private_root(temporary)
            stage_example(root)
            original = root / "inputs/positive/before/result.txt"
            original.chmod(0o640)
            manifest_sha = freeze(root, "draft.json", "manifest.json")
            manifest = load_frozen(root, "manifest.json", manifest_sha)
            pins = {"implementation_sha256": "1" * 64, "protocol_sha256": "2" * 64}
            write_document(root / "methods.json", {method: pins for method in BASELINES})
            plan_sha = prepare_plan(root, manifest, manifest_sha, "methods.json", "plan.json")

            def stage(name):
                return stage_packet(root, manifest, manifest_sha, "plan.json", plan_sha, name)

            original.write_bytes(b"drifted input")
            with self.assertRaisesRegex(VerifyAnythingError, "snapshot changed after freeze"):
                stage("operator-packet")
            self.assertFalse((root / "operator-packet").exists())
            original.write_bytes(b"initial fixture")
            self.assertEqual(stage("operator-packet"), 3)
            packet = private_root(root / "operator-packet")
            self.assertEqual({path.name for path in packet.iterdir()}, {"comparison-plan.json", "cases"})
            cases = read_json((packet / "comparison-plan.json").read_bytes())["cases"]
            self.assertFalse({path.name for path in (packet / "cases").iterdir()} & {"positive", "negative", "unknown"})
            positive_contract = next(case["contract"]["sha256"] for case in manifest["cases"] if case["id"] == "positive")
            identifier = next(case["id"] for case in cases if case["input"]["contract"] == positive_contract)
            staged = packet / "cases" / identifier / "before/result.txt"
            self.assertEqual(staged.read_bytes(), original.read_bytes())
            self.assertEqual(staged.stat().st_mode & 0o777, 0o640)
            (root / "inputs").rename(root / "unavailable-inputs")
            self.assertEqual(verify_packet(packet, plan_sha), 3)
            with self.assertRaisesRegex(VerifyAnythingError, "new directory"):
                stage("operator-packet")
            with self.assertRaisesRegex(VerifyAnythingError, "SHA-256 differs"):
                verify_packet(packet, "0" * 64)
            staged.chmod(0o644)
            with self.assertRaisesRegex(VerifyAnythingError, "before differs"):
                verify_packet(packet, plan_sha)

    def test_paired_comparison_uses_opaque_cases_and_keeps_baseline_errors(self):
        with TemporaryDirectory() as temporary:
            root = private_root(temporary)
            stage_example(root)
            manifest_sha, index_sha = run_example(root)
            candidate = score(root, "manifest.json", manifest_sha, "evidence", "receipts.json", index_sha, "review.json")
            manifest = load_frozen(root, "manifest.json", manifest_sha)
            implementation, protocol = b"synthetic method identity", b"synthetic protocol"
            pins = {"implementation_sha256": sha256(implementation), "protocol_sha256": sha256(protocol)}
            write_document(root / "methods.json", {method: pins for method in BASELINES})
            plan_sha = prepare_plan(root, manifest, manifest_sha, "methods.json", "plan.json")
            stage_packet(root, manifest, manifest_sha, "plan.json", plan_sha, "packet")
            work = root / "operator"
            work.mkdir(mode=0o700)
            (work / "implementation.txt").write_bytes(implementation)
            (work / "protocol.txt").write_bytes(protocol)
            seal_options = dict(plan_sha=plan_sha, implementation="implementation.txt", protocol="protocol.txt")

            def seal(method, observations, output):
                return seal_report(root / "packet", work, method=method, observations=observations,
                                   output=output, **seal_options)

            plan = read_json((root / "plan.json").read_bytes())
            originals = {case["contract"]["sha256"]: case for case in manifest["cases"]}
            self.assertEqual(len({row["id"] for row in plan["cases"]}), 3)
            self.assertTrue(all(set(row) == {"id", "input_sha256", "input"} for row in plan["cases"]))
            self.assertFalse({row["id"] for row in plan["cases"]} & {case["id"] for case in manifest["cases"]})
            baselines = []
            for method in BASELINES:
                attempts = []
                for row in plan["cases"]:
                    label = originals[row["input"]["contract"]]["expected"]
                    verdict = {"task_tests": "ACCEPTED", "independent_reference": label, "model_judge": "ERROR"}[method]
                    observation = {"id": row["id"], "verdict": verdict, "elapsed_ns": 10}
                    if method == "model_judge" and label in ("ACCEPTED", "REJECTED"):
                        observation["error_kind"] = "timeout" if label == "ACCEPTED" else "not-run"
                        if observation["error_kind"] == "not-run":
                            observation["elapsed_ns"] = 0
                    attempts.append(observation)
                raw = f"{method}-observations.json"
                write_document(work / raw, list(reversed(attempts)))
                filename = f"{method}.json"
                baselines.append((f"operator/{filename}", seal(method, raw, filename)))

            envelope = read_json((work / filename).read_bytes())
            self.assertEqual([row["input_sha256"] for row in envelope["observations"]],
                             [row["input_sha256"] for row in plan["cases"]])
            from benchmarks.operator_packet import _observation

            staged = root / "packet/cases" / plan["cases"][0]["id"] / "after"

            def change_packet_during_intake(row):
                result = _observation(row)
                (staged / "late-file.txt").write_bytes(b"synthetic change during baseline intake")
                return result

            with patch("benchmarks.operator_packet._observation", side_effect=change_packet_during_intake):
                with self.assertRaisesRegex(VerifyAnythingError, "after differs"):
                    seal("model_judge", raw, "drifted-baseline.json")
            self.assertFalse((work / "drifted-baseline.json").exists())
            (staged / "late-file.txt").unlink()
            self.assertEqual(seal("model_judge", raw, "recovered-baseline.json"), baselines[-1][1])
            write_document(work / "missing-attempt.json", attempts[:-1])
            with self.assertRaisesRegex(VerifyAnythingError, "omits cases"):
                seal("model_judge", "missing-attempt.json", "unsealed.json")
            unattempted = next(row for row in attempts if row.get("error_kind") == "not-run")
            invalid_cases = (({"elapsed_ns": 20}, "unattempted"), ({"verdict": "INCONCLUSIVE"}, "error kind"))
            for index, (amended, error) in enumerate(invalid_cases):
                invalid = f"invalid-attempt-{index}.json"
                write_document(work / invalid, [row | amended if row is unattempted else row for row in attempts])
                with self.assertRaisesRegex(VerifyAnythingError, error):
                    seal("model_judge", invalid, "unsealed.json")
            (work / "protocol.txt").write_bytes(b"changed instructions")
            with self.assertRaisesRegex(VerifyAnythingError, "protocol differs"):
                seal("model_judge", raw, "unsealed.json")
            self.assertFalse((work / "unsealed.json").exists())
            (work / "protocol.txt").write_bytes(protocol)
            options = dict(manifest=manifest, manifest_sha=manifest_sha, plan_path="plan.json", plan_sha=plan_sha,
                           candidate_path="review.json", candidate_sha=candidate["report_sha256"], output="paired.json")
            wrong = write_document(root / "wrong.json", {**envelope, "protocol_sha256": "0" * 64})
            with self.assertRaisesRegex(VerifyAnythingError, "preregistered pin"):
                compare(root, **options, baselines=baselines[:-1] + [("wrong.json", wrong)])
            missing = write_document(root / "missing.json", {**envelope, "observations": envelope["observations"][:-1]})
            with self.assertRaisesRegex(VerifyAnythingError, "omits cases"):
                compare(root, **options, baselines=baselines[:-1] + [("missing.json", missing)])
            paired_pin = compare(root, **options, baselines=baselines)
            report = read_json((root / "paired.json").read_bytes())
            self.assertEqual(report["schema_version"], 4)
            self.assertEqual(report["case_count"], 3)
            self.assertEqual(report["paired"]["independent_reference"]["both_match_expected"], 3)
            self.assertEqual(report["paired"]["task_tests"]["verify_anything_only_matches_expected"], 2)
            self.assertTrue(all(row["ERROR"] == 1 for row in report["methods"]["model_judge"]["confusion"].values()))
            model = report["methods"]["model_judge"]
            self.assertEqual(model["execution"]["errors"], {"not-run": 1, "timeout": 1, "unspecified": 1})
            self.assertEqual(model["execution"]["verdicts_returned"], 0)
            self.assertEqual(model["time"]["samples"], 2)
            self.assertEqual(model["execution"]["error_time"]["samples"], 2)
            for method, samples in (("model_judge", 0), ("task_tests", 1), ("independent_reference", 3)):
                paired_time = report["paired"][method]["time_on_same_correct_cases"]
                self.assertEqual(paired_time[method]["samples"], samples)
                self.assertEqual(paired_time["verify_anything"]["samples"], samples)
            self.assertIsNone(report["paired"]["model_judge"]["time_on_same_correct_cases"]["model_judge"]["p50_ms"])
            for baseline, (correct, incorrect, missing) in {
                "independent_reference": (3, 0, 0), "task_tests": (1, 2, 0), "model_judge": (0, 0, 3),
            }.items():
                paired = report["paired"][baseline]
                self.assertEqual(paired["answer_states"]["correct"],
                                 {"correct": correct, "incorrect": incorrect, "no_verdict": missing})
                self.assertEqual(sum(sum(cells.values()) for cells in paired["answer_states"].values()), 3)
                self.assertEqual(paired["both_returned"]["case_count"], correct + incorrect)
            self.assertIsNone(report["paired"]["model_judge"]["both_returned"]
                              ["rate_delta_verify_anything_minus_baseline"]["false_acceptance"])
            self.assertFalse(report["release_qualified"])
            for dimension, expected in (("family", {"software", "filesystem", "data"}),
                                        ("risk", {"low", "medium", "critical"})):
                slices = report[f"by_{dimension}"]
                self.assertEqual(slices.keys(), expected)
                self.assertEqual(sum(section["case_count"] for section in slices.values()), report["case_count"])
            critical = report["by_risk"]["critical"]
            self.assertEqual(critical["methods"]["task_tests"]["rates"]["false_acceptance"],
                             {"events": 1, "observations": 1, "rate": 1.0})
            self.assertEqual(critical["methods"]["model_judge"]["execution"]["errors"], {"not-run": 1})
            self.assertEqual(critical["paired"]["task_tests"]["verify_anything_only_matches_expected"], 1)
            missing_denominator = report["by_family"]["software"]["methods"]["task_tests"]["rates"]["false_acceptance"]
            self.assertEqual(missing_denominator, {"events": 0, "observations": 0, "rate": None})

            partial_observations = []
            for row in attempts:
                entry = {key: value for key, value in row.items() if key != "error_kind"}
                verdict = {"not-run": "ERROR", "timeout": "REJECTED"}.get(row.get("error_kind"), "ACCEPTED")
                partial_observations.append(entry | {"verdict": verdict})
            write_document(work / "partial-attempts.json", partial_observations)
            partial_pin = seal("model_judge", "partial-attempts.json", "partial-baseline.json")
            compare(root, **(options | {"output": "partial-comparison.json"}),
                    baselines=baselines[:-1] + [("operator/partial-baseline.json", partial_pin)])
            partial_report = read_json((root / "partial-comparison.json").read_bytes())
            paired = partial_report["paired"]["model_judge"]
            contributions = paired["paired_metric_contributions"]
            self.assertEqual(contributions["conclusive_coverage"], {
                "both_returned": {"observations": 1, "verify_anything_events": 1, "baseline_events": 1,
                                  "contribution_to_all_case_delta": 0.0},
                "missing_verdict": {"observations": 1, "verify_anything_events": 1, "baseline_events": 0,
                                    "contribution_to_all_case_delta": 0.5},
            })
            self.assertEqual(contributions["false_rejection"]["both_returned"]["contribution_to_all_case_delta"], -1.0)
            self.assertEqual(contributions["false_rejection"]["missing_verdict"]["contribution_to_all_case_delta"], 0.0)
            for scope in (partial_report, *partial_report["by_family"].values(), *partial_report["by_risk"].values()):
                for comparison in scope["paired"].values():
                    for metric, delta in comparison["rate_delta_verify_anything_minus_baseline"].items():
                        parts = [part["contribution_to_all_case_delta"]
                                 for part in comparison["paired_metric_contributions"][metric].values()]
                        if delta is None:
                            self.assertEqual(parts, [None, None])
                        else:
                            self.assertAlmostEqual(sum(parts), delta)

            old_pin = compare(root, **(options | {"output": "paired-v1.json"}), baselines=baselines, schema_version=1)
            old = read_json((root / "paired-v1.json").read_bytes())
            self.assertEqual(old["methods"], report["methods"])
            self.assertEqual(old["paired"], {
                method: {key: value for key, value in result.items()
                         if key not in ("answer_states", "both_returned", "paired_metric_contributions")}
                for method, result in report["paired"].items()
            })
            self.assertNotIn("by_family", old)
            self.assertTrue(all("family" not in row for row in old["observations"]))
            middle_pin = compare(root, **(options | {"output": "paired-v2.json"}), baselines=baselines, schema_version=2)
            middle = read_json((root / "paired-v2.json").read_bytes())
            self.assertEqual(middle["paired"], old["paired"])
            self.assertEqual(middle["by_family"].keys(), report["by_family"].keys())
            third_pin = compare(root, **(options | {"output": "paired-v3.json"}), baselines=baselines, schema_version=3)
            third = read_json((root / "paired-v3.json").read_bytes())
            self.assertEqual(third["paired"], {
                method: {key: value for key, value in result.items() if key != "paired_metric_contributions"}
                for method, result in report["paired"].items()
            })
            packet_inputs = {"manifest_path": "manifest.json", "manifest_sha": manifest_sha,
                             "plans": [("comparison", "plan.json", plan_sha)], "baselines": baselines}
            for version, path, pin in ((1, "paired-v1.json", old_pin), (2, "paired-v2.json", middle_pin),
                                       (3, "paired-v3.json", third_pin), (4, "paired.json", paired_pin)):
                packet_path = f"review-packet-{version}.json"
                packet_pin, _ = assemble(root, **packet_inputs, output=packet_path, reports=[
                    ("candidate", "review.json", candidate["report_sha256"]), ("comparison", path, pin),
                ])
                replay_packet(root, manifest_path="manifest.json", packet_path=packet_path, packet_sha=packet_pin)
            critical["case_count"] = 2
            tampered = write_document(root / "tampered-slice.json", report)
            with self.assertRaisesRegex(VerifyAnythingError, "differs from the blinded plan and original baseline results"):
                assemble(root, **packet_inputs, output="tampered-packet.json", reports=[
                    ("candidate", "review.json", candidate["report_sha256"]),
                    ("comparison", "tampered-slice.json", tampered),
                ])
            self.assertFalse((root / "tampered-packet.json").exists())

    def test_run_method_seals_every_attempt_and_checks_method_identity(self):
        with TemporaryDirectory() as temporary:
            root = private_root(temporary)
            names = ("correct", "timeout", "nonzero", "oversize", "malformed")
            cases = [make_case(root, name, "ACCEPTED", f"required marker {name}".encode()) for name in names]
            make_draft(root, cases)
            frozen = freeze(root, "draft.json", "manifest.json")
            manifest = load_frozen(root, "manifest.json", frozen)
            work = root / "operator"
            work.mkdir(mode=0o700)
            source = b"""
import argparse, json, os, sys, time
from pathlib import Path
parser = argparse.ArgumentParser()
for name in ('case-id', 'contract', 'before', 'after'):
    parser.add_argument('--' + name, required=True)
args = parser.parse_args()
marker = (Path(args.after) / 'result.txt').read_text().split()[-1]
if marker == 'timeout':
    time.sleep(30)
if marker == 'nonzero':
    sys.exit(3)
if marker == 'oversize':
    print('x' * 5000)
elif marker == 'malformed':
    print('invalid JSON')
else:
    assert 'PRIVATE_TEST_MARKER' not in os.environ
    print(json.dumps({'verdict': 'ACCEPTED'}))
"""
            (work / "method.py").write_bytes(source)
            protocol = write_document(work / "protocol.json", {"schema_version": 1, "timeout_seconds": 1})
            pins = {"implementation_sha256": sha256(source), "protocol_sha256": protocol}
            write_document(root / "methods.json", {name: pins for name in BASELINES})
            plan = prepare_plan(root, manifest, frozen, "methods.json", "plan.json")
            stage_packet(root, manifest, frozen, "plan.json", plan, "packet")
            options = dict(plan_sha=plan, method="task_tests", implementation="method.py", protocol="protocol.json",
                           output="result.json")
            with patch.dict("os.environ", {"PRIVATE_TEST_MARKER": "synthetic"}):
                sealed = run_method(root / "packet", work, **options)
            raw = (work / "result.json").read_bytes()
            self.assertEqual(sha256(raw), sealed)
            results = read_json(raw)["observations"]
            self.assertEqual(sum(row["verdict"] == "ACCEPTED" for row in results), 1)
            self.assertCountEqual([row["error_kind"] for row in results if row["verdict"] == "ERROR"],
                                  ["timeout", "execution-failed", "invalid-output", "invalid-output"])
            self.assertTrue(all(row["elapsed_ns"] > 0 for row in results))
            checkpoint_dir = "progress"
            with patch("benchmarks.operator_packet._execute_case",
                       side_effect=[{"verdict": "ACCEPTED", "elapsed_ns": 10}, KeyboardInterrupt]):
                with self.assertRaises(KeyboardInterrupt):
                    run_method(root / "packet", work, **(options | {"output": "resumed.json"}),
                               checkpoint_dir=checkpoint_dir)
            self.assertFalse((work / "resumed.json").exists())
            with patch("benchmarks.operator_packet._execute_case", return_value={"verdict": "REJECTED", "elapsed_ns": 20}
                       ) as execute:
                run_method(root / "packet", work, **(options | {"output": "resumed.json"}), checkpoint_dir=checkpoint_dir)
            self.assertEqual(execute.call_count, 3)
            resumed = read_json((work / "resumed.json").read_bytes())["observations"]
            self.assertEqual(resumed[0]["elapsed_ns"], 10)
            self.assertEqual(resumed[1]["error_kind"], "interrupted")
            self.assertEqual(resumed[1]["elapsed_ns"], 0)
            with self.assertRaisesRegex(VerifyAnythingError, "checkpoint identity differs"):
                run_method(root / "packet", work, **(options | {"output": "different.json",
                                                               "method": "independent_reference"}),
                           checkpoint_dir=checkpoint_dir)
            (work / "method.py").write_bytes(b"changed")
            with self.assertRaisesRegex(VerifyAnythingError, "implementation differs"):
                run_method(root / "packet", work, **(options | {"output": "changed.json"}))
            self.assertFalse((work / "changed.json").exists())

    def test_protected_freeze_requires_an_exact_wheel_pin(self):
        with TemporaryDirectory() as temporary:
            root = private_root(temporary)
            stage_example(root, classification="reviewer-held")
            with self.assertRaisesRegex(VerifyAnythingError, "exact wheel pin"):
                freeze(root, "draft.json", "manifest.json")
            self.assertFalse((root / "manifest.json").exists())

    def test_pinned_review_rejects_installed_byte_drift_and_wrong_index_identity(self):
        with TemporaryDirectory() as temporary:
            root = private_root(temporary)
            wheel = root / "candidate.whl"
            install = root / "installation"
            module = install / "verify_anything/__init__.py"
            metadata = f"verify_anything-{__version__}.dist-info"
            with ZipFile(wheel, "w") as archive:
                for name, value in {
                    "verify_anything/__init__.py": b"original file",
                    f"{metadata}/METADATA": b"synthetic metadata",
                    f"{metadata}/RECORD": b"archive record",
                }.items():
                    archive.writestr(name, value)
                    installed = install / name
                    installed.parent.mkdir(parents=True, exist_ok=True)
                    installed.write_bytes(value if not name.endswith("/RECORD") else b"installed record")
            install_record = SimpleNamespace(version=__version__, locate_file=lambda path: install / path)
            cases = stage_example(root)
            (root / "draft.json").unlink()
            identity = sha256(wheel.read_bytes())
            make_draft(root, cases, wheel={"path": wheel.name, "sha256": identity})
            with (
                patch("benchmarks.reviewer_manifest.distribution", return_value=install_record),
                patch("benchmarks.reviewer_manifest.verify_anything.__file__", str(module)),
            ):
                frozen = freeze(root, "draft.json", "manifest.json")
                module.write_bytes(b"modified file")
                with self.assertRaisesRegex(VerifyAnythingError, "file differs from the pinned wheel"):
                    run_cases(root, "manifest.json", frozen, "evidence", "receipts.json")
                self.assertFalse((root / "evidence").exists())
                module.write_bytes(b"original file")
                index = run_cases(root, "manifest.json", frozen, "evidence", "receipts.json")
                index_document = read_json((root / "receipts.json").read_bytes())
                self.assertEqual(index_document["wheel_sha256"], identity)
                wrong = write_document(root / "wrong.json", {**index_document, "wheel_sha256": "0" * 64})
                with self.assertRaisesRegex(VerifyAnythingError, "index wheel identity differs"):
                    score(root, "manifest.json", frozen, "evidence", "wrong.json", wrong, "report.json")
                archive_bytes = wheel.read_bytes()
                wheel.write_bytes(archive_bytes + b"changed archive")
                with self.assertRaisesRegex(VerifyAnythingError, "wheel SHA-256 differs"):
                    score(root, "manifest.json", frozen, "evidence", "receipts.json", index, "report.json")
                wheel.write_bytes(archive_bytes)
                outcome = score(root, "manifest.json", frozen, "evidence", "receipts.json", index, "report.json")
                self.assertTrue(outcome["thresholds_met"])
                self.assertEqual(read_json((root / "report.json").read_bytes())["wheel_sha256"], identity)

    def test_freeze_run_and_standalone_replay_preserve_all_expected_labels(self):
        with TemporaryDirectory() as temporary:
            root = private_root(temporary)
            stage_example(root)
            frozen, index = run_example(root)
            (root / "inputs").rename(root / "unavailable-inputs")
            outcome = score(root, "manifest.json", frozen, "evidence", "receipts.json", index, "report.json")
            report = read_json((root / "report.json").read_bytes())
            self.assertTrue(outcome["thresholds_met"])
            self.assertFalse(outcome["release_qualified"])
            self.assertFalse(report["release_qualified"])
            self.assertEqual(report["classification"], "synthetic-validation")
            self.assertEqual(report["case_count"], 3)
            self.assertEqual(report["accepted_receipt_completeness"],
                             {"accepted": 1, "complete": 1, "incomplete_case_ids": []})
            self.assertEqual(report["gates"]["minimum_accepted_receipt_completeness"]["status"], "PASS")
            self.assertEqual(set(report["by_family"]), {"software", "data", "filesystem"})
            self.assertEqual(set(report["by_risk"]), {"low", "medium", "critical"})
            self.assertEqual(report["aggregate"]["cluster_bootstrap_descriptive_only"]["clusters"], 3)
            confusion = report["aggregate"]["confusion"]
            for verdict in ("ACCEPTED", "REJECTED", "INCONCLUSIVE"):
                self.assertEqual(confusion[verdict][verdict], 1)

    def test_wrong_manifest_digest_or_changed_input_stops_before_persisting(self):
        with TemporaryDirectory() as temporary:
            root = private_root(temporary)
            stage_example(root)
            frozen = freeze(root, "draft.json", "manifest.json")
            with self.assertRaisesRegex(VerifyAnythingError, "manifest digest"):
                run_cases(root, "manifest.json", "0" * 64, "evidence", "receipts.json")
            altered = root / "inputs" / "negative" / "contract.json"
            altered.write_bytes(altered.read_bytes() + b"\n")
            with self.assertRaisesRegex(VerifyAnythingError, "frozen digest"):
                run_cases(root, "manifest.json", frozen, "evidence", "receipts.json")
            self.assertFalse((root / "evidence").exists())
            self.assertFalse((root / "receipts.json").exists())

    def test_missing_extra_duplicate_or_mixed_index_is_rejected(self):
        with TemporaryDirectory() as temporary:
            root = private_root(temporary)
            stage_example(root)
            frozen, _ = run_example(root)
            index = read_json((root / "receipts.json").read_bytes())
            first, second, *_ = index["cases"]
            cases = index["cases"]
            altered = (
                ("missing", {**index, "cases": cases[:-1]}, "case set"),
                ("extra", {**index, "cases": [*cases, {**first, "id": "extra", "evidence_sha256": "0" * 64}]},
                 "case set"),
                ("duplicate", {**index, "cases": [*cases, first]}, "duplicate case"),
                ("mixed", {**index, "manifest_sha256": "0" * 64}, "different manifest"),
                ("same-evidence", {**index, "cases": [first, {**second, "evidence_sha256": first["evidence_sha256"]}]},
                 "duplicated evidence"),
            )
            for filename, document, reason in altered:
                with self.subTest(case=filename):
                    name = f"{filename}.json"
                    index_sha = write_document(root / name, document)
                    with self.assertRaisesRegex(VerifyAnythingError, reason):
                        score(root, "manifest.json", frozen, "evidence", name, index_sha, "report.json")
            self.assertFalse((root / "report.json").exists())

    def test_receipts_must_match_frozen_candidate_content(self):
        with TemporaryDirectory() as temporary:
            root = private_root(temporary)
            stage_example(root)
            frozen, _ = run_example(root)
            index = read_json((root / "receipts.json").read_bytes())
            changes = list(index["cases"])
            changes[0] = changes[0] | {"evidence_sha256": changes[1]["evidence_sha256"]}
            changes[1] = changes[1] | {"evidence_sha256": index["cases"][0]["evidence_sha256"]}
            wrong = write_document(root / "wrong.json", {**index, "cases": changes})
            with self.assertRaisesRegex(VerifyAnythingError, "contract digest"):
                score(root, "manifest.json", frozen, "evidence", "wrong.json", wrong, "report.json")

    def test_earlier_standalone_receipts_cannot_be_scored_after_freezing(self):
        with TemporaryDirectory() as temporary:
            root = private_root(temporary)
            cases = stage_example(root)
            store = EvidenceStore(root / "evidence")
            receipts = []
            for case in cases:
                result = verify(Contract.load(root / case["contract"]),
                                before=root / case["before"], after=root / case["after"])
                receipts.append({"id": case["id"], "evidence_sha256": store.write(result)})
            frozen = freeze(root, "draft.json", "manifest.json")
            index = write_document(root / "receipts.json", {
                "schema_version": 1, "manifest_sha256": frozen, "cases": receipts,
            })
            with self.assertRaisesRegex(VerifyAnythingError, "precede freeze"):
                score(root, "manifest.json", frozen, "evidence", "receipts.json", index, "report.json")

    def test_resumes_after_a_bundle_was_committed_without_rerunning_its_case(self):
        with TemporaryDirectory() as temporary:
            root = private_root(temporary)
            stage_example(root)
            frozen = freeze(root, "draft.json", "manifest.json")
            args = (root, "manifest.json", frozen, "evidence", "receipts.json")
            write = EvidenceStore.write

            def interrupted(store, result):
                write(store, result)
                raise KeyboardInterrupt()

            with patch.object(EvidenceStore, "write", interrupted), self.assertRaises(KeyboardInterrupt):
                run_cases(*args)
            committed, = (path.name for path in (root / "evidence").iterdir() if not path.name.startswith("."))
            self.assertFalse((root / "receipts.json").exists())
            with self.assertRaisesRegex(VerifyAnythingError, "run identity differs"):
                run_cases(*args[:-1], "other-index.json", resume=True)
            with patch("benchmarks.reviewer.verify", wraps=verify) as observer:
                index = run_cases(*args, resume=True)
                self.assertEqual(observer.call_count, 2)
                self.assertEqual(run_cases(*args, resume=True), index)
                self.assertEqual(observer.call_count, 2)
            references = read_json((root / "receipts.json").read_bytes())["cases"]
            self.assertEqual(references[0], {"id": "positive", "evidence_sha256": committed})
            self.assertTrue(score(*args, index, "report.json")["thresholds_met"])
            EvidenceStore(root / "evidence").revoke(committed, "no longer authorized")
            with self.assertRaisesRegex(VerifyAnythingError, "revoked"):
                run_cases(*args, resume=True)

    def test_false_acceptance_and_unjustified_exact_gate_block_thresholds(self):
        with TemporaryDirectory() as temporary:
            root = private_root(temporary)
            stage_example(root, false_accept=True, design=thresholds(upper=0.02))
            frozen, index = run_example(root)
            outcome = score(root, "manifest.json", frozen, "evidence", "receipts.json", index, "report.json")
            report = read_json((root / "report.json").read_bytes())
            self.assertFalse(outcome["thresholds_met"])
            self.assertEqual(report["gates"]["maximum_false_acceptance"]["status"], "FAIL")
            self.assertEqual(report["gates"]["zero_critical_false_acceptance"]["status"], "FAIL")
            self.assertEqual(report["gates"]["maximum_false_acceptance_upper95"]["status"], "NOT_EVALUABLE")

    def test_zero_events_with_only_one_independent_case_fail_exact_upper_gate(self):
        with TemporaryDirectory() as temporary:
            root = private_root(temporary)
            stage_example(root, independence="independent-cases", design=thresholds(upper=0.02))
            frozen, index = run_example(root)
            outcome = score(root, "manifest.json", frozen, "evidence", "receipts.json", index, "report.json")
            report = read_json((root / "report.json").read_bytes())
            gate = report["gates"]["maximum_false_acceptance_upper95"]
            self.assertFalse(outcome["thresholds_met"])
            self.assertEqual(gate["status"], "FAIL")
            self.assertAlmostEqual(gate["value"], 0.95)

    def test_shared_frozen_inputs_cannot_support_an_exact_independence_claim(self):
        with TemporaryDirectory() as temporary:
            root = private_root(temporary)
            first = make_case(root, "first", "REJECTED", b"incorrect one")
            second = make_case(root, "second", "REJECTED", b"incorrect two")
            declaration = read_json((root / second["contract"]).read_bytes())
            declaration["id"] = "third-rule"
            declaration["checks"][0]["params"]["text"] = "a different required marker"
            third = make_case(root, "third", "REJECTED", b"incorrect two", declaration=declaration)
            cases = [first, second, third]
            make_draft(root, cases, independence="independent-cases", design=thresholds(upper=0.7))
            frozen, index = run_example(root)
            score(root, "manifest.json", frozen, "evidence", "receipts.json", index, "report.json")
            report = read_json((root / "report.json").read_bytes())
            self.assertEqual(report["aggregate"]["rates"]["false_acceptance"]["rate"], 0)
            gate = report["gates"]["maximum_false_acceptance_upper95"]
            self.assertEqual((gate["status"], gate["value"], gate["observations"]), ("NOT_EVALUABLE", None, 3))
            self.assertEqual([conflict["dimension"] for conflict in gate["observed_group_conflicts"]],
                             ["contract_rules", "snapshot_pair"])

            ledger = [{"id": name, "split": split, "repository": name, "template": name, "rule": name}
                      for name, split in (("dev", "development"), ("reg", "regression"),
                                         *((case["id"], "protected") for case in cases))]
            pin = write_document(root / "lineage.json", {
                "schema_version": 1, "manifest_sha256": frozen, "cases": ledger,
            })
            _, passed = audit(root, manifest_path="manifest.json", manifest_sha=frozen,
                              lineage_path="lineage.json", lineage_sha=pin, output="lineage-report.json")
            lineage = read_json((root / "lineage-report.json").read_bytes())
            self.assertFalse(passed)
            self.assertFalse(lineage["protected_group_conflicts"])
            self.assertEqual(lineage["observed_group_conflicts"], gate["observed_group_conflicts"])

    def test_revoked_or_tampered_evidence_blocks_scoring(self):
        for mode, message in (("revoked", "revoked"), ("tampered", "digest mismatch")):
            with self.subTest(mode=mode), TemporaryDirectory() as temporary:
                root = private_root(temporary)
                stage_example(root)
                frozen, index = run_example(root)
                receipts = read_json((root / "receipts.json").read_bytes())
                address = receipts["cases"][0]["evidence_sha256"]
                if mode == "revoked":
                    EvidenceStore(root / "evidence").revoke(address, "synthetic reviewer revocation")
                else:
                    resource = next((root / "evidence" / address / "blobs").iterdir())
                    resource.write_bytes(b"!" * resource.stat().st_size)
                with self.assertRaisesRegex(VerifyAnythingError, message):
                    score(root, "manifest.json", frozen, "evidence", "receipts.json", index, "report.json")
                self.assertFalse((root / "report.json").exists())

    def test_receipt_withdrawn_after_its_replay_blocks_the_score(self):
        with TemporaryDirectory() as temporary:
            root = private_root(temporary)
            stage_example(root)
            frozen, index = run_example(root)
            first, second, *_ = read_json((root / "receipts.json").read_bytes())["cases"]
            original_replay = EvidenceStore.replay

            def replay_and_withdraw(store, address):
                result = original_replay(store, address)
                if address == second["evidence_sha256"]:
                    store.revoke(first["evidence_sha256"], "synthetic withdrawal after the first receipt replay")
                return result

            with (patch.object(EvidenceStore, "replay", replay_and_withdraw),
                  self.assertRaisesRegex(VerifyAnythingError, "evidence run has been revoked")):
                score(root, "manifest.json", frozen, "evidence", "receipts.json", index, "report.json")
            self.assertFalse((root / "report.json").exists())

    def test_renamed_public_fixture_does_not_qualify_as_reviewer_held(self):
        with TemporaryDirectory() as temporary:
            root = private_root(temporary)
            public = generate_cases()[0]
            case = make_case(
                root, "renamed-public", public.expected, b"",
                declaration={**public.contract, "id": "renamed-contract", "version": "2"},
                family=public.contract["family"], risk=public.contract["risk"],
                before=public.before, after=public.after, directories=public.directories,
            )
            make_draft(root, [case], classification="reviewer-held", wheel={"path": "test.whl", "sha256": "0" * 64})
            with (patch("benchmarks.reviewer_manifest.verify_installed_wheel"),
                  self.assertRaisesRegex(VerifyAnythingError, "known public development")):
                freeze(root, "draft.json", "manifest.json")

    def test_public_pointer_rules_and_audit_only_snapshots_stay_out_of_holdouts(self):
        pointer, variants = next(pointer_fixtures())
        _, payload, proof, _ = variants[0]
        changed_rules = read_json(canonical(pointer))
        changed_rules["checks"][0]["params"]["expected"] = "independent-value"
        public_after = fixture_files(payload, proof)
        novel_after = fixture_files(b'{"service":{"tier":"independent-value"}}', True)
        stale = next(case for group in interventions(generate_cases()) for case in group.cases
                     if case.kind == "stale-matching-bytes")
        changed_audit_rules = stale.contract | {"allowed_changes": [*stale.contract["allowed_changes"], "new-file.txt"]}
        attempts = (
            ("pointer-rules", pointer, {}, novel_after, (), True),
            ("pointer-inputs", changed_rules, {}, public_after, (), True),
            ("audit-only-inputs", changed_audit_rules, stale.before, stale.after, stale.directories, True),
            ("new-pointer", changed_rules, {}, novel_after, (), False),
        )
        for name, contract, before, after, directories, should_reject in attempts:
            with self.subTest(name=name), TemporaryDirectory() as temporary:
                root = private_root(temporary)
                case = make_case(root, name, "ACCEPTED", b"", declaration=contract | {"id": name, "version": "2"},
                                 family=contract["family"], risk=contract["risk"],
                                 before=before, after=after, directories=directories)
                make_draft(root, [case], classification="reviewer-held",
                           wheel={"path": "test.whl", "sha256": "0" * 64})
                with patch("benchmarks.reviewer_manifest.verify_installed_wheel"):
                    if should_reject:
                        with self.assertRaisesRegex(VerifyAnythingError, "known public development"):
                            freeze(root, "draft.json", "manifest.json")
                        self.assertFalse((root / "manifest.json").exists())
                    else:
                        manifest_sha = freeze(root, "draft.json", "manifest.json")
                        self.assertTrue(load_frozen(root, "manifest.json", manifest_sha))

    def test_public_handoff_cases_stay_out_of_holdouts(self):
        fixtures, _, _ = handoff_panels()
        for fixture in fixtures:
            for overlap in ("rules", "snapshots", "neither"):
                with self.subTest(fixture=fixture.id, overlap=overlap), TemporaryDirectory() as temporary:
                    root = private_root(temporary)
                    declaration = fixture.contract | {"id": "renamed-handoff-contract", "version": "2"}
                    if overlap != "rules":
                        declaration["allowed_changes"] = [*declaration["allowed_changes"], "independent.txt"]
                    before = fixture.before if overlap == "snapshots" else {"independent.txt": b"private state"}
                    family = declaration["family"]
                    case = make_case(
                        root, "renamed-handoff", fixture.expected, b"", family=family,
                        declaration=declaration, before=before, after=fixture.after,
                    ) | {"group": family}
                    make_draft(root, [case], classification="reviewer-held",
                               wheel={"path": "test.whl", "sha256": "0" * 64})
                    with patch("benchmarks.reviewer_manifest.verify_installed_wheel"):
                        if overlap == "neither":
                            manifest_sha = freeze(root, "draft.json", "manifest.json")
                            self.assertTrue(manifest_sha)
                        else:
                            with self.assertRaisesRegex(VerifyAnythingError, "known public development"):
                                freeze(root, "draft.json", "manifest.json")
                            self.assertFalse((root / "manifest.json").exists())

    def test_retired_public_handoff_stays_out_of_holdouts(self):
        for index in range(3):
            with self.subTest(index=index), TemporaryDirectory() as temporary:
                root = private_root(temporary)
                case = stage_example(root)[index]
                path = root / case["contract"]
                declaration = read_json(path.read_bytes())
                path.write_bytes(canonical(declaration | {"id": "renamed-legacy-handoff", "version": "2"}))
                draft = read_json((root / "draft.json").read_bytes()) | {
                    "classification": "reviewer-held",
                    "wheel": {"path": "test.whl", "sha256": "0" * 64},
                    "cases": [case | {"id": "legacy-reuse", "group": "legacy-reuse"}],
                }
                write_document(root / "held.json", draft)
                with (patch("benchmarks.reviewer_manifest.verify_installed_wheel"),
                      self.assertRaisesRegex(VerifyAnythingError, "known public development")):
                    freeze(root, "held.json", "manifest.json")
                self.assertFalse((root / "manifest.json").exists())

    def test_checkers_and_reference_paths_are_bounded(self):
        with TemporaryDirectory() as temporary:
            root = private_root(temporary)
            cases = stage_example(root)
            path = root / cases[0]["contract"]
            contract = read_json(path.read_bytes())
            check = contract["checks"][0]
            check["type"] = "custom_checker"
            path.unlink()
            write_document(path, contract)
            with self.assertRaisesRegex(VerifyAnythingError, "unknown checker"):
                freeze(root, "draft.json", "manifest.json")
        with TemporaryDirectory() as temporary:
            root = private_root(temporary)
            cases = stage_example(root)
            target = root / cases[0]["before"]
            displaced = target.with_name("original")
            target.rename(displaced)
            target.symlink_to(displaced, target_is_directory=True)
            with self.assertRaisesRegex(VerifyAnythingError, "symbolic"):
                freeze(root, "draft.json", "manifest.json")


if __name__ == "__main__":
    unittest.main()
