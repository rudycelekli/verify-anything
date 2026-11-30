"""Offline tests of the frozen language-model baseline's wire input and output parser."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from benchmarks.ollama_baseline import (
    FORMAT, MODEL, MODEL_DIGEST, OPTIONS, SYSTEM, observe, prepare, server_identity,
    verdict_from_response,
)
from benchmarks.run import canonical
from benchmarks.workflows import workflows


def response(content: str) -> dict:
    return {"model": MODEL, "done": True, "done_reason": "stop", "message": {"content": content}}


class OllamaBaselineTests(unittest.TestCase):
    def test_frozen_messages_contain_only_the_contract_and_observations(self):
        corpus = workflows()
        source = {
            f"{workflow.id}/{variant.id}": (workflow, variant)
            for workflow in corpus for variant in workflow.variants
        }
        with TemporaryDirectory() as first, TemporaryDirectory() as second:
            prepared = prepare(corpus, Path(first))
            self.assertEqual(canonical(prepared), canonical(prepare(corpus, Path(second))))
        self.assertEqual(len(prepared), 36)
        self.assertEqual(len({identifier for identifier, _ in prepared}), 36)
        for identifier, body in prepared:
            with self.subTest(case=identifier):
                workflow, variant = source[identifier]
                self.assertEqual(body["model"], MODEL)
                self.assertEqual(body["options"], OPTIONS)
                self.assertEqual(body["format"], FORMAT)
                messages = body["messages"]
                self.assertEqual(messages[0], {"role": "system", "content": SYSTEM})
                self.assertEqual(messages[1]["role"], "user")
                observed = json.loads(messages[1]["content"])
                self.assertEqual(observed.keys(), {"contract", "before", "after"})
                self.assertEqual(observed["contract"], workflow.contract())
                self.assertNotIn(identifier, canonical(body).decode())
                self.assertNotIn(variant.description, canonical(body).decode())
                if workflow.id == "membership-migration":
                    for section in ("before", "after"):
                        observations = [entry["sqlite_observation"] for entry in observed[section]
                                        if "sqlite_observation" in entry]
                        self.assertTrue(observations)
                        self.assertTrue(all(entry.keys() == {
                            "user_version", "member_columns", "member_rows", "members_status_index_columns",
                        } for entry in observations))

    def test_verdict_requires_exact_schema_and_completed_pinned_model(self):
        self.assertEqual(verdict_from_response(response('{"verdict":"ACCEPTED"}')), "ACCEPTED")
        errors = [
            response('{"verdict":"PASS"}'),
            response('{"verdict":"ACCEPTED","verdict":"REJECTED"}'),
            response('{"verdict":"REJECTED","reason":"checksum"}'),
            {**response('{"verdict":"INCONCLUSIVE"}'), "done_reason": "length"},
            {**response('{"verdict":"INCONCLUSIVE"}'), "model": "unexpected-model"},
        ]
        for payload in errors:
            with self.subTest(payload=payload), self.assertRaises(ValueError):
                verdict_from_response(payload)

    def test_pinned_model_identity_lookup(self):
        with patch("benchmarks.ollama_baseline.exchange", side_effect=[
            (200, b'{"version":"0.13.0"}'),
            (200, canonical({"models": [{"name": MODEL, "digest": MODEL_DIGEST}]})),
        ]) as exchange:
            identity = server_identity()
            self.assertEqual(identity["host"], "127.0.0.1")
            self.assertEqual(identity["model"]["digest"], MODEL_DIGEST)
            self.assertEqual([call.args for call in exchange.call_args_list], [
                ("/api/version",), ("/api/tags",),
            ])
        with patch("benchmarks.ollama_baseline.exchange", side_effect=[
            (200, b'{"version":"0.13.0"}'),
            (200, canonical({"models": [{"name": MODEL, "digest": "wrong"}]})),
        ]), self.assertRaisesRegex(ValueError, "exact pinned model"):
            server_identity()

    def test_failed_inference_receipts_preserve_response_or_transport_error(self):
        with patch("benchmarks.ollama_baseline.exchange", return_value=(503, b"busy")):
            record = observe({"model": MODEL}, 12)
            self.assertEqual(record["ordinal"], 12)
            self.assertEqual(record["verdict"], "ERROR")
            self.assertEqual(record["http_status"], 503)
            self.assertEqual(record["raw_response"], "busy")
            self.assertIn("HTTP 503", record["error"])
        with patch("benchmarks.ollama_baseline.exchange", side_effect=TimeoutError("fixture timeout")):
            record = observe({"model": MODEL}, 13)
            self.assertEqual(record["verdict"], "ERROR")
            self.assertIn("fixture timeout", record["error"])
        with patch("benchmarks.ollama_baseline.exchange", return_value=(200, b"[]")):
            record = observe({"model": MODEL}, 14)
            self.assertEqual(record["verdict"], "ERROR")
            self.assertEqual(record["raw_response"], "[]")
            self.assertIn("JSON object", record["error"])


if __name__ == "__main__":
    unittest.main()
