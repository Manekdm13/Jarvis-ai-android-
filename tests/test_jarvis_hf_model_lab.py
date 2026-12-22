import json
import unittest
from urllib.parse import urlparse, parse_qs

from scripts.jarvis_hf_model_lab import (
    ModelLabError,
    discover_models,
    screen_model_record,
)


class FakeResponse:
    def __init__(self, payload):
        self.payload = json.dumps(payload).encode("utf-8")

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def read(self, _limit):
        return self.payload


class HuggingFaceModelLabTests(unittest.TestCase):
    def test_public_licensed_model_is_only_a_candidate_not_adopted(self):
        record = {
            "modelId": "org/model",
            "private": False,
            "gated": False,
            "pipeline_tag": "text-generation",
            "cardData": {"license": "apache-2.0"},
            "downloads": 100,
            "likes": 5,
            "tags": ["license:apache-2.0"],
        }
        result = screen_model_record(record, expected_pipeline="text-generation")
        self.assertEqual(result["status"], "candidate_for_sandbox_evaluation")
        self.assertFalse(result["auto_adopted"])

    def test_unknown_visibility_or_gating_fails_closed(self):
        base = {
            "modelId": "org/model",
            "private": False,
            "gated": False,
            "pipeline_tag": "text-generation",
            "cardData": {"license": "apache-2.0"},
        }
        for changes in ({"private": True}, {"gated": "auto"}, {"gated": None}):
            with self.subTest(changes=changes):
                result = screen_model_record({**base, **changes}, expected_pipeline="text-generation")
                self.assertEqual(result["status"], "rejected")

    def test_missing_license_requires_manual_review(self):
        result = screen_model_record({
            "modelId": "org/model", "private": False, "gated": False,
            "pipeline_tag": "text-generation",
        }, expected_pipeline="text-generation")
        self.assertEqual(result["status"], "manual_license_review")

    def test_pipeline_mismatch_is_rejected(self):
        result = screen_model_record({
            "modelId": "org/model", "private": False, "gated": False,
            "pipeline_tag": "text-classification", "tags": ["license:mit"],
        }, expected_pipeline="text-generation")
        self.assertEqual(result["status"], "rejected")

    def test_discovery_uses_public_api_and_expected_task_without_auth(self):
        seen = {}

        def opener(request, timeout):
            seen["url"] = request.full_url
            seen["headers"] = dict(request.header_items())
            seen["timeout"] = timeout
            return FakeResponse([{
                "modelId": "org/model", "private": False, "gated": False,
                "pipeline_tag": "text-generation", "cardData": {"license": "mit"},
            }])

        models = discover_models("small instruct", "reasoning", limit=3, opener=opener)
        parsed = urlparse(seen["url"])
        query = parse_qs(parsed.query)
        self.assertEqual(parsed.netloc, "huggingface.co")
        self.assertEqual(query["pipeline_tag"], ["text-generation"])
        self.assertEqual(query["limit"], ["3"])
        self.assertEqual(seen["timeout"], 12)
        self.assertEqual(models[0]["status"], "candidate_for_sandbox_evaluation")

    def test_bad_capability_and_limit_are_rejected_before_network(self):
        def should_not_run(*_args, **_kwargs):
            raise AssertionError("network must not be called")
        with self.assertRaises(ModelLabError):
            discover_models("model", "unknown", opener=should_not_run)
        with self.assertRaises(ModelLabError):
            discover_models("model", "reasoning", limit=26, opener=should_not_run)


if __name__ == "__main__":
    unittest.main()
