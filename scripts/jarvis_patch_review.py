"""Deterministic pre-test review for AI-generated repository patches.

This is a fail-closed safety gate, not a substitute for tests or human review.
It inspects added diff lines and rejects common high-risk regressions before
any build or test command is launched.
"""
from __future__ import annotations

import re


_RULES = (
    ("private_key", re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----")),
    ("embedded_credential", re.compile(
        r"""(?i)\b(?:api[_-]?key|access[_-]?token|client[_-]?secret|password)\s*[:=]\s*["'][^"']{8,}["']"""
    )),
    ("tls_verification_disabled", re.compile(
        r"(?i)(?:rejectUnauthorized\s*:\s*false|CERT_NONE|verify\s*=\s*False)"
    )),
    ("dynamic_code_execution", re.compile(r"(?i)\b(?:eval|exec)\s*\(")),
    ("shell_escape_hatch", re.compile(
        r"(?i)(?:\bshell\s*=\s*True|\bos\.system\s*\(|\bchild_process\.(?:exec|execSync)\s*\()"
    )),
    ("test_disabled", re.compile(
        r"(?i)(?:\b(?:describe|it|test)\.(?:only|skip)\s*\(|\bpytest\.mark\.skip\b|"
        r"\bcontinue-on-error\s*:\s*true|\b@Disabled\b)"
    )),
    ("unsafe_deserialization", re.compile(r"(?i)\b(?:pickle\.(?:loads?|Unpickler)|marshal\.loads|yaml\.load)\s*\(")),
    ("weak_hash", re.compile(r"(?i)\bhashlib\.(?:md5|sha1)\s*\(")),
    ("tls_verification_bypass", re.compile(r"(?i)(?:NODE_TLS_REJECT_UNAUTHORIZED\s*=\s*0|_create_unverified_context\s*\()")),
)


def review_diff(diff: str, whitespace_errors: str = "") -> list[dict[str, str]]:
    """Return deterministic blocking findings for added lines in a unified diff."""
    findings: list[dict[str, str]] = []
    if whitespace_errors.strip():
        findings.append({
            "rule": "diff_whitespace_error",
            "path": "",
            "line": "",
            "detail": whitespace_errors.strip()[:240],
        })

    current_path = ""
    test_path = False
    added_assertions = 0
    removed_assertions = 0

    def finish_test_file() -> None:
        if test_path and removed_assertions > added_assertions:
            findings.append({
                "rule": "test_assertion_regression",
                "path": current_path,
                "line": "",
                "detail": (
                    "The patch removes more test assertions than it adds in this file; "
                    "review or replace the lost coverage before running tests."
                ),
            })

    previous_path = ""
    for line in diff.splitlines():
        if line.startswith("--- a/"):
            previous_path = line[6:]
            continue
        if line == "+++ /dev/null":
            finish_test_file()
            current_path = previous_path
            test_path = bool(re.search(
                r"(^|/)(test|tests|__tests__)(/|$)|\\.(test|spec)\\.[^.]+$", current_path
            ))
            added_assertions = 0
            removed_assertions = 0
            continue
        if line.startswith("+++ b/"):
            finish_test_file()
            current_path = line[6:]
            test_path = bool(re.search(
                r"(^|/)(test|tests|__tests__)(/|$)|\.(test|spec)\.[^.]+$", current_path
            ))
            added_assertions = 0
            removed_assertions = 0
            continue
        if line.startswith(("diff --git ", "--- ", "index ", "@@")):
            continue
        if line.startswith("+") and not line.startswith("+++"):
            content = line[1:]
            for rule, pattern in _RULES:
                if pattern.search(content):
                    findings.append({
                        "rule": rule, "path": current_path,
                        "line": content.strip()[:160],
                        "detail": "Added code matched a pre-test safety rule.",
                    })
            if test_path and re.search(r"\b(?:assert|expect|should|verify)\b", content):
                added_assertions += 1
        elif line.startswith("-") and not line.startswith("---"):
            content = line[1:]
            if test_path and re.search(r"\b(?:assert|expect|should|verify)\b", content):
                removed_assertions += 1

    finish_test_file()
    finish_test_file()
    if not diff.strip():
        findings.append({
            "rule": "empty_review_diff",
            "path": "",
            "line": "",
            "detail": "No changed-file diff was available for pre-test review.",
        })
    return findings
