"""Bounded, first-party phone-local JARVIS tools.

This source currently performs only bounded arithmetic and runtime-health
operations. It does not itself perform network I/O, filesystem operations,
subprocess execution, dynamic imports, or arbitrary-code execution.

IMPORTANT: Chaquopy runs inside the Android app process. This module is trusted
app code, not a sandbox or privilege boundary. Never execute user-supplied or
model-generated Python source here. Android permission checks still apply to
the app UID, and Python/Java interop must not be mistaken for isolation.
"""
from __future__ import annotations

import ast
import json
import math
import operator
import platform
import sys
from typing import Any

SCHEMA_VERSION = 1
MAX_REQUEST_BYTES = 16_384
MAX_EXPRESSION_CHARS = 256
MAX_AST_NODES = 64
MAX_AST_DEPTH = 16
MAX_ABS_RESULT = 1_000_000_000_000_000_000

_BINARY_OPERATORS = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.FloorDiv: operator.floordiv,
    ast.Mod: operator.mod,
    ast.Pow: operator.pow,
}
_UNARY_OPERATORS = {
    ast.UAdd: operator.pos,
    ast.USub: operator.neg,
}


class RequestError(ValueError):
    """A request failed the local runtime's strict input contract."""


def _bounded_number(value: Any) -> int | float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise RequestError("Only real numeric values are supported.")
    if isinstance(value, int):
        if value.bit_length() > 256:
            raise RequestError("Integer result exceeds the local safety bound.")
        if abs(value) > MAX_ABS_RESULT:
            raise RequestError("Result exceeds the local safety bound.")
    else:
        if not math.isfinite(value) or abs(value) > MAX_ABS_RESULT:
            raise RequestError("Result is not finite or exceeds the local safety bound.")
    return value


def _evaluate(node: ast.AST, depth: int = 0) -> int | float:
    if depth > MAX_AST_DEPTH:
        raise RequestError("Expression nesting is too deep.")
    if isinstance(node, ast.Expression):
        return _evaluate(node.body, depth + 1)
    if isinstance(node, ast.Constant):
        return _bounded_number(node.value)
    if isinstance(node, ast.UnaryOp) and type(node.op) in _UNARY_OPERATORS:
        return _bounded_number(_UNARY_OPERATORS[type(node.op)](_evaluate(node.operand, depth + 1)))
    if isinstance(node, ast.BinOp) and type(node.op) in _BINARY_OPERATORS:
        left = _evaluate(node.left, depth + 1)
        right = _evaluate(node.right, depth + 1)
        if isinstance(node.op, ast.Pow):
            if isinstance(right, bool) or not isinstance(right, int) or abs(right) > 12 or abs(left) > 1_000_000:
                raise RequestError("Exponent is outside the local safety bound.")
        try:
            return _bounded_number(_BINARY_OPERATORS[type(node.op)](left, right))
        except (ArithmeticError, OverflowError, ValueError) as exc:
            raise RequestError("Expression could not be evaluated safely.") from exc
    raise RequestError("Only basic arithmetic operators and numeric literals are supported.")


def calculate(expression: str) -> dict[str, Any]:
    if not isinstance(expression, str) or not expression.strip():
        raise RequestError("A non-empty arithmetic expression is required.")
    expression = expression.strip()
    if len(expression) > MAX_EXPRESSION_CHARS:
        raise RequestError("Expression exceeds the character limit.")
    try:
        parsed = ast.parse(expression, mode="eval")
    except (SyntaxError, ValueError) as exc:
        raise RequestError("Expression syntax is invalid.") from exc
    if sum(1 for _ in ast.walk(parsed)) > MAX_AST_NODES:
        raise RequestError("Expression contains too many elements.")
    result = _evaluate(parsed)
    return {
        "value": str(result),
        "numeric_value": result,
        "result_type": "integer" if isinstance(result, int) else "decimal",
        "engine": "embedded-python",
    }


def handle_json(raw_request: str) -> str:
    """Handle one bounded JSON request and always return a versioned JSON response."""
    request_id = ""
    try:
        if not isinstance(raw_request, str) or len(raw_request.encode("utf-8")) > MAX_REQUEST_BYTES:
            raise RequestError("Request exceeds the local runtime size limit.")
        request = json.loads(raw_request)
        if not isinstance(request, dict) or set(request) != {
            "schema_version", "request_id", "operation", "arguments"
        }:
            raise RequestError("Request fields do not match the supported schema.")
        if request["schema_version"] != SCHEMA_VERSION or isinstance(request["schema_version"], bool):
            raise RequestError("Unsupported request schema version.")
        request_id = request["request_id"]
        if not isinstance(request_id, str) or not 8 <= len(request_id) <= 80:
            raise RequestError("Request ID is invalid.")
        operation = request["operation"]
        arguments = request["arguments"]
        if not isinstance(arguments, dict):
            raise RequestError("Request arguments must be an object.")

        if operation == "health":
            if arguments:
                raise RequestError("Health check does not accept arguments.")
            result = {
                "status": "ready",
                "engine": "embedded-python",
                "python_version": platform.python_version(),
                "platform": sys.platform,
                "network_required": False,
            }
        elif operation == "calculate":
            if set(arguments) != {"expression"}:
                raise RequestError("Calculation requires exactly one expression field.")
            result = calculate(arguments["expression"])
        else:
            raise RequestError("Operation is not in the local runtime allowlist.")

        response = {"schema_version": SCHEMA_VERSION, "request_id": request_id, "ok": True, "result": result}
    except (UnicodeError, json.JSONDecodeError, RequestError, TypeError, RecursionError) as exc:
        response = {
            "schema_version": SCHEMA_VERSION,
            "request_id": request_id if isinstance(request_id, str) else "",
            "ok": False,
            "error": str(exc)[:240],
        }
    return json.dumps(response, separators=(",", ":"), ensure_ascii=False, allow_nan=False)
