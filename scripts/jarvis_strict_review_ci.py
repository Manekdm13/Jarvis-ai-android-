#!/usr/bin/env python3
"""Fail-closed static review that must complete before JARVIS CI test jobs.

The reviewed source is read from the exact Git tree under review, not from
mutable working-tree paths. This gate does not execute project code.
"""
from __future__ import annotations

import ast
import os
import re
import stat
import subprocess
from pathlib import Path, PurePosixPath

ROOT = Path(__file__).resolve().parents[1]
_SHA = re.compile(r"^[0-9a-f]{40}$")
_MAX_PYTHON_SOURCE_BYTES = 2 * 1024 * 1024


def git_bytes(*args: str) -> bytes:
    result = subprocess.run(["git", *args], cwd=ROOT, capture_output=True, check=False)
    if result.returncode:
        detail = result.stderr or result.stdout or b"git command failed"
        raise RuntimeError(detail.decode("utf-8", errors="replace")[-2000:])
    return result.stdout


def git(*args: str) -> str:
    return git_bytes(*args).decode("utf-8", errors="strict")


def _canonical_changed_path(path: str) -> bool:
    return bool(
        isinstance(path, str)
        and path
        and not path.startswith("/")
        and "\\" not in path
        and not any(ord(char) < 32 or ord(char) == 127 for char in path)
        and not any(part in ("", ".", "..") for part in path.split("/"))
        and len(path.encode("utf-8")) <= 1024
    )


def _git_tree_blob_sha(path: str, head_sha: str) -> str | None:
    """Resolve one literal Git-tree path and reject symlinks, submodules, and non-files."""
    records = git_bytes("--literal-pathspecs", "ls-tree", "-z", head_sha, "--", path).split(b"\0")
    selected: bytes | None = None
    for record in records:
        if not record:
            continue
        metadata, separator, raw_path = record.partition(b"\t")
        if not separator:
            continue
        try:
            entry_path = raw_path.decode("utf-8", errors="strict")
        except UnicodeError as exc:
            raise ValueError("Git tree contains a non-UTF-8 path.") from exc
        if entry_path == path:
            selected = metadata
            break
    if selected is None:
        return None
    mode_fields = selected.split()
    if len(mode_fields) != 3 or mode_fields[1] != b"blob":
        raise ValueError("Changed path is not a regular Git file blob.")
    if mode_fields[0] not in (b"100644", b"100755"):
        raise ValueError("Changed path is a symlink or non-regular Git entry.")
    return mode_fields[2].decode("ascii")


def _read_python_source(path: str, *, head_sha: str | None = None) -> str | None:
    """Read exact regular Python source bytes; missing/deleted paths are ignored."""
    if head_sha:
        blob_sha = _git_tree_blob_sha(path, head_sha)
        if blob_sha is None:
            return None
        size_text = git("cat-file", "-s", blob_sha).strip()
        if not size_text.isdigit() or int(size_text) > _MAX_PYTHON_SOURCE_BYTES:
            raise ValueError("Python source exceeds the static-review size limit.")
        raw = git_bytes("cat-file", "blob", blob_sha)
    else:
        candidate = ROOT.joinpath(*PurePosixPath(path).parts)
        try:
            metadata = candidate.lstat()
        except FileNotFoundError:
            return None
        if not stat.S_ISREG(metadata.st_mode):
            raise ValueError("Python source is a symlink or non-regular filesystem entry.")
        if metadata.st_size > _MAX_PYTHON_SOURCE_BYTES:
            raise ValueError("Python source exceeds the static-review size limit.")
        raw = candidate.read_bytes()
    return raw.decode("utf-8", errors="strict")

def review_change_set(
    paths: list[str], *, require_test_pairing: bool = True, head_sha: str | None = None
) -> list[dict[str, str]]:
    findings: list[dict[str, str]] = []
    for path in paths:
        if not _canonical_changed_path(path):
            findings.append({
                "rule": "unsafe_changed_path", "path": str(path)[:160],
                "detail": "Changed path is not a canonical repository-relative POSIX path.",
            })
            continue
        if head_sha:
            try:
                _git_tree_blob_sha(path, head_sha)
            except ValueError as exc:
                findings.append({
                    "rule": "changed_path_not_regular", "path": path,
                    "detail": str(exc)[:240],
                })
                continue
        if path.endswith(".py"):
            try:
                source = _read_python_source(path, head_sha=head_sha)
                if source is not None:
                    ast.parse(source, filename=path)
            except ValueError as exc:
                findings.append({
                    "rule": "python_source_not_regular", "path": path,
                    "detail": str(exc)[:240],
                })
            except (OSError, UnicodeError, SyntaxError) as exc:
                findings.append({
                    "rule": "python_static_parse", "path": path,
                    "detail": str(exc)[:240],
                })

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


def _resolve_base_commit(base_value: str, base_ref: str) -> str:
    zero_sha = "0" * 40
    if base_value and base_value != zero_sha:
        if not _SHA.fullmatch(base_value):
            raise RuntimeError("Review base SHA is malformed; refusing a partial-diff fallback.")
        commit = base_value
    else:
        if not base_ref or not base_ref.startswith("refs/remotes/origin/"):
            raise RuntimeError("A verified base SHA or fetched origin base ref is required for review.")
        git_bytes("check-ref-format", base_ref)
        commit = git("rev-parse", "--verify", "--end-of-options", base_ref + "^{commit}").strip()
        if not _SHA.fullmatch(commit):
            raise RuntimeError("Review base ref did not resolve to a commit.")
    git_bytes("cat-file", "-e", commit + "^{commit}")
    return commit


def main() -> int:
    head = os.environ.get("JARVIS_REVIEW_HEAD_SHA", "").strip()
    if not _SHA.fullmatch(head):
        raise RuntimeError("An exact 40-character review head SHA is required.")
    checked_out_head = git("rev-parse", "--verify", "HEAD^{commit}").strip()
    if checked_out_head != head:
        raise RuntimeError("Checked-out tree does not match the exact review head SHA.")

    base = _resolve_base_commit(
        os.environ.get("JARVIS_REVIEW_BASE_SHA", "").strip(),
        os.environ.get("JARVIS_REVIEW_BASE_REF", "").strip(),
    )
    changed_raw = git_bytes(
        "diff", "--name-only", "-z", "--diff-filter=ACDMRTUXB", base + "..." + head
    )
    try:
        changed = [
            item.decode("utf-8", errors="strict")
            for item in changed_raw.split(b"\0") if item
        ]
        diff = git(
            "diff", "--no-ext-diff", "--no-renames", "--unified=0", base + "..." + head
        )
    except UnicodeError as exc:
        raise RuntimeError("Review diff contains non-UTF-8 paths or source text.") from exc

    whitespace_result = subprocess.run(
        ["git", "diff", "--check", base + "..." + head],
        cwd=ROOT, text=True, capture_output=True, check=False,
    )
    whitespace = (whitespace_result.stdout + whitespace_result.stderr).strip()
    from jarvis_patch_review import review_diff

    allow_empty_rerun = (
        os.environ.get("JARVIS_ALLOW_EMPTY_REVIEW", "").lower() == "true"
        and os.environ.get("GITHUB_EVENT_NAME") == "workflow_dispatch"
    )
    if base == head and not changed and not diff and allow_empty_rerun:
        findings: list[dict[str, str]] = []
    else:
        findings = review_diff(diff, whitespace)

    require_test_pairing = os.environ.get("JARVIS_REQUIRE_TEST_PAIRING", "true").lower() == "true"
    findings.extend(review_change_set(changed, require_test_pairing=require_test_pairing, head_sha=head))
    if whitespace_result.returncode and not whitespace:
        findings.append({
            "rule": "diff_whitespace_error", "path": "",
            "detail": "git diff --check failed without a diagnostic.",
        })

    summary = [
        "# JARVIS strict pre-test review", "",
        f"- Base: `{base}`",
        f"- Head: `{head}`",
        f"- Changed files: {len(changed)}",
        "- Scope: exact Git-tree diff review, added-line safety rules, Python AST parsing, and source/test pairing.",
        f"- Regression-test pairing required: {require_test_pairing}.",
        "- Project code was not executed by this static gate.",
        "- This static gate is not a substitute for a protected required check or an independent human review.",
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
        summary += [
            "## Result", "",
            "Static pre-test checks passed. Human review and all later validation gates remain required.",
        ]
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
