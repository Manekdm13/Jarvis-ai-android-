#!/usr/bin/env python3
"""Fail-closed static review that must complete before JARVIS CI test jobs.

This gate inspects the PR diff, security-sensitive added lines, Python syntax,
and required regression-test pairing. It is intentionally not a test runner and
does not claim to replace independent human review.
"""
from __future__ import annotations

import ast
import os
import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def git(*args: str) -> str:
    result = subprocess.run(
        ["git", *args], cwd=ROOT, text=True, capture_output=True, check=False
    )
    if result.returncode:
        raise RuntimeError((result.stderr or result.stdout or "git command failed")[-2000:])
    return result.stdout


def review_change_set(paths: list[str], *, require_test_pairing: bool = True) -> list[dict[str, str]]:
    findings: list[dict[str, str]] = []
    for path in paths:
        candidate = Path(path)
        if candidate.is_absolute() or any(part in ("", ".", "..") for part in path.split("/")):
            findings.append({"rule": "unsafe_changed_path", "path": path, "detail": "Changed path is not canonical and repository-relative."})
            continue
        if path.endswith(".py"):
            try:
                ast.parse((ROOT / candidate).read_text(encoding="utf-8"), filename=path)
            except (OSError, UnicodeError, SyntaxError) as exc:
                findings.append({"rule": "python_static_parse", "path": path, "detail": str(exc)[:240]})

    required_pairs = (
        (("app/src/main/",), ("app/src/test/", "app/src/androidTest/")),
        (("worker/src/",), ("worker/test/",)),
        (("scripts/", "sandbox/"), ("tests/",)),
    )
    for source_prefixes, test_prefixes in required_pairs:
        source_changed = any(path.startswith(source_prefixes) for path in paths)
        matching_test_changed = any(path.startswith(test_prefixes) for path in paths)
        if require_test_pairing and source_changed and not matching_test_changed:
            findings.append({
                "rule": "missing_regression_test_changes",
                "path": ", ".join(source_prefixes),
                "detail": "Production changes require corresponding regression-test changes in the same pull request.",
            })
    return findings


def main() -> int:
    base = os.environ.get("JARVIS_REVIEW_BASE_SHA", "").strip()
    head = os.environ.get("JARVIS_REVIEW_HEAD_SHA", "").strip() or "HEAD"
    if not re.fullmatch(r"[0-9a-f]{40}", head):
        head = git("rev-parse", "HEAD").strip()
    if not re.fullmatch(r"[0-9a-f]{40}", base) or set(base) == {"0"}:
        base = git("rev-parse", head + "^").strip()
    changed = git("diff", "--name-only", "--diff-filter=ACDMR", base + "..." + head).splitlines()
    diff = git("diff", "--no-ext-diff", "--no-renames", "--unified=0", base + "..." + head)
    whitespace_result = subprocess.run(
        ["git", "diff", "--check", base + "..." + head],
        cwd=ROOT, text=True, capture_output=True, check=False,
    )
    whitespace = (whitespace_result.stdout + whitespace_result.stderr).strip()
    from jarvis_patch_review import review_diff
    findings = review_diff(diff, whitespace)
    require_test_pairing = os.environ.get("JARVIS_REQUIRE_TEST_PAIRING", "true").lower() == "true"
    findings.extend(review_change_set(changed, require_test_pairing=require_test_pairing))
    if whitespace_result.returncode and not whitespace:
        findings.append({"rule": "diff_whitespace_error", "path": "", "detail": "git diff --check failed."})

    summary = [
        "# JARVIS strict pre-test review",
        "",
        f"- Base: `{base}`",
        f"- Head: `{head}`",
        f"- Changed files: {len(changed)}",
        "- Scope: static diff review, unsafe-pattern scan, Python AST parsing, and source/test pairing.",
        f"- Regression-test pairing required: {require_test_pairing}.",
        "- No project tests or application code were executed by this gate.",
        "",
    ]
    if findings:
        summary += ["## Blocking findings", ""]
        for finding in findings:
            summary.append(
                f"- **{finding.get('rule', 'unknown')}** — `{finding.get('path', '')}`: "
                + finding.get("detail", "")
            )
        status = "BLOCKED"
    else:
        summary += ["## Result", "", "Static pre-test checks passed. Human review and all later validation gates remain required."]
        status = "PASS"
    report = "\n".join(summary) + "\n"
    print(report)
    summary_path = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary_path:
        with open(summary_path, "a", encoding="utf-8") as stream:
            stream.write(report)
    print(f"JARVIS_STRICT_REVIEW={status}")
    return 1 if findings else 0


if __name__ == "__main__":
    raise SystemExit(main())
