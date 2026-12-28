"""Regression tests for the APK-bundled JARVIS Python runtime."""
from __future__ import annotations

import ast
import json
import sys
import unittest
from pathlib import Path

RUNTIME_DIR = Path(__file__).resolve().parents[1] / "app" / "src" / "main" / "python"
sys.path.insert(0, str(RUNTIME_DIR))
import jarvis_local_runtime as runtime  # noqa: E402


class EmbeddedPythonRuntimeTests(unittest.TestCase):
    def request(self, operation="health", arguments=None, **overrides):
        body = {
            "schema_version": 1,
            "request_id": "test-request-0001",
            "operation": operation,
            "arguments": arguments or {},
        }
        body.update(overrides)
        return json.loads(runtime.handle_json(json.dumps(body)))

    def test_health_check_is_local_and_reports_runtime(self):
        response = self.request()
        self.assertTrue(response["ok"])
        self.assertEqual("test-request-0001", response["request_id"])
        self.assertEqual("embedded-python", response["result"]["engine"])
        self.assertFalse(response["result"]["network_required"])

    def test_bundled_runtime_source_has_only_reviewed_imports_and_no_dynamic_execution(self):
        source_path = RUNTIME_DIR / "jarvis_local_runtime.py"
        tree = ast.parse(source_path.read_text(encoding="utf-8"))
        allowed_imports = {"__future__", "ast", "json", "math", "operator", "platform", "sys", "typing"}
        imported = set()
        forbidden_calls = {"open", "eval", "exec", "compile", "__import__"}

        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imported.update(alias.name.split(".", 1)[0] for alias in node.names)
            elif isinstance(node, ast.ImportFrom):
                if node.module:
                    imported.add(node.module.split(".", 1)[0])
            elif isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
                self.assertNotIn(
                    node.func.id,
                    forbidden_calls,
                    f"Bundled Python must not add dynamic/file-execution call {node.func.id!r}.",
                )

        self.assertLessEqual(
            imported,
            allowed_imports,
            f"Review new Python dependencies before expanding the in-process trust surface: {imported - allowed_imports}",
        )

    def test_calculation_supports_precedence_parentheses_and_unary_operators(self):
        response = self.request("calculate", {"expression": "-(2 + 3) * 4 + 2 ** 3"})
        self.assertTrue(response["ok"], response)
        self.assertEqual("-12", response["result"]["value"])
        self.assertEqual("integer", response["result"]["result_type"])

    def test_decimal_division_is_supported(self):
        response = self.request("calculate", {"expression": "7 / 2"})
        self.assertTrue(response["ok"], response)
        self.assertEqual("3.5", response["result"]["value"])
        self.assertEqual("decimal", response["result"]["result_type"])

    def test_calls_names_attributes_and_subscripts_are_rejected(self):
        expressions = [
            "__import__('os').system('id')",
            "open('/etc/passwd').read()",
            "x + 1",
            "(1).__class__",
            "[1, 2][0]",
        ]
        for expression in expressions:
            with self.subTest(expression=expression):
                response = self.request("calculate", {"expression": expression})
                self.assertFalse(response["ok"])

    def test_division_by_zero_and_unbounded_power_fail_closed(self):
        for expression in ("1 / 0", "10 ** 13", "1000001 ** 2"):
            with self.subTest(expression=expression):
                self.assertFalse(self.request("calculate", {"expression": expression})["ok"])

    def test_malformed_and_oversized_requests_are_rejected(self):
        malformed = json.loads(runtime.handle_json("not-json"))
        self.assertFalse(malformed["ok"])
        oversized = " " * (runtime.MAX_REQUEST_BYTES + 1)
        self.assertFalse(json.loads(runtime.handle_json(oversized))["ok"])
        self.assertFalse(self.request("calculate", {"expression": "1 + 1", "extra": True})["ok"])
        self.assertFalse(self.request("unknown", {})["ok"])

    def test_large_or_deep_expressions_are_bounded(self):
        self.assertFalse(self.request("calculate", {"expression": "1" * 300})["ok"])
        self.assertFalse(self.request("calculate", {"expression": "-" * 20 + "1"})["ok"])


    def test_boolean_non_finite_and_out_of_range_numbers_fail_closed(self):
        for expression in (
            "True",
            "False",
            "1e309",
            "-1e309",
            "1000000000000000001",
            "1000000 ** 12",
        ):
            with self.subTest(expression=expression):
                response = self.request("calculate", {"expression": expression})
                self.assertFalse(response["ok"], response)

    def test_bounded_negative_exponents_remain_supported(self):
        response = self.request("calculate", {"expression": "2 ** -3"})
        self.assertTrue(response["ok"], response)
        self.assertEqual("0.125", response["result"]["value"])
        self.assertEqual("decimal", response["result"]["result_type"])


if __name__ == "__main__":
    unittest.main()
