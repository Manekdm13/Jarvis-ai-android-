#!/usr/bin/env python3
"""Trusted, default-branch static review for pull requests targeting main."""
from __future__ import annotations
import ast, base64, binascii, json, os, re, sys
import urllib.error, urllib.parse, urllib.request
from dataclasses import dataclass
from typing import Any
from jarvis_patch_review import review_diff

_SHA = re.compile(r"^[0-9a-f]{40}$")
_REPO = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
_CONTEXT = "jarvis/trusted-static-review"
_MAX_PYTHON_BYTES = 2 * 1024 * 1024
_MAX_FILES = 300
_ALLOWED_WORKFLOWS = {
    419457561: "Android debug APK, signed installable APK, and emulator tests",
    460444447: "JARVIS direct-provider routing validation",
    460301567: "Income research Worker validation",
    458263565: "JARVIS Firecracker sandbox qualification",
}


class ReviewError(RuntimeError):
    pass


def _is_sha(value: Any) -> bool:
    return isinstance(value, str) and bool(_SHA.fullmatch(value))


def validate_regular_git_blob_entry(entry: Any, expected_path: str) -> str:
    if (
        not isinstance(entry, dict) or entry.get("path") != expected_path
        or entry.get("type") != "blob" or entry.get("mode") not in {"100644", "100755"}
        or not _is_sha(entry.get("sha"))
    ):
        raise ReviewError("Changed Python source is a symlink or non-regular Git tree entry.")
    return entry["sha"]


@dataclass(frozen=True)
class WorkflowRun:
    run_id: int
    workflow_id: int
    head_sha: str
    name: str
    html_url: str


def parse_workflow_run_event(payload: Any, repository: str) -> WorkflowRun:
    if not isinstance(payload, dict) or not _REPO.fullmatch(repository):
        raise ReviewError("Workflow event or repository identity is malformed.")
    if payload.get("action") != "completed":
        raise ReviewError("Only completed workflow_run events are accepted.")
    if not isinstance(payload.get("repository"), dict) or payload["repository"].get("full_name") != repository:
        raise ReviewError("Workflow event repository does not match this workflow repository.")
    run = payload.get("workflow_run")
    if not isinstance(run, dict) or run.get("event") != "pull_request" or run.get("status") != "completed":
        raise ReviewError("Only completed pull_request workflow runs are eligible.")
    name, workflow_id = run.get("name"), run.get("workflow_id")
    if isinstance(workflow_id, bool) or not isinstance(workflow_id, int) or _ALLOWED_WORKFLOWS.get(workflow_id) != name:
        raise ReviewError("Upstream workflow ID and name are not on the trusted allowlist.")
    run_id, head_sha = run.get("id"), run.get("head_sha")
    if isinstance(run_id, bool) or not isinstance(run_id, int) or run_id <= 0 or not _is_sha(head_sha):
        raise ReviewError("Workflow run ID or head SHA is invalid.")
    html_url = run.get("html_url", "")
    if not isinstance(html_url, str) or not html_url.startswith("https://github.com/"):
        raise ReviewError("Workflow run URL is invalid.")
    return WorkflowRun(run_id, workflow_id, head_sha, name, html_url)


def current_main_pr_numbers(pull_requests: Any, head_sha: str) -> list[int]:
    if not isinstance(pull_requests, list) or not _is_sha(head_sha):
        raise ReviewError("Associated pull-request response or expected SHA is malformed.")
    selected = []
    for pr in pull_requests:
        if not isinstance(pr, dict):
            raise ReviewError("Associated pull-request entry is malformed.")
        number = pr.get("number")
        base, head = pr.get("base"), pr.get("head")
        if isinstance(number, bool) or not isinstance(number, int) or number <= 0:
            raise ReviewError("Associated pull-request number is invalid.")
        if not isinstance(base, dict) or not isinstance(head, dict):
            raise ReviewError("Associated pull-request refs are malformed.")
        if base.get("ref") == "main" and head.get("sha") == head_sha:
            selected.append(number)
    return sorted(set(selected))


def github_api_content_path(path: str) -> str:
    """Validate and URL-encode a repository-relative path for GitHub contents APIs."""
    if not canonical_changed_path(path):
        raise ReviewError("Refusing a noncanonical GitHub contents path.")
    return urllib.parse.quote(path, safe="/")


def canonical_changed_path(path: Any) -> bool:
    if not isinstance(path, str) or not path or path.startswith("/") or "\\" in path:
        return False
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in path):
        return False
    if any(part in ("", ".", "..") for part in path.split("/")):
        return False
    try:
        return len(path.encode("utf-8", errors="strict")) <= 1024
    except UnicodeError:
        return False


def decode_python_content(item: Any, expected_path: str) -> str:
    if not isinstance(item, dict) or item.get("type") != "file" or item.get("path") != expected_path:
        raise ReviewError("Changed Python source is not a regular file at the expected path.")
    size = item.get("size")
    if isinstance(size, bool) or not isinstance(size, int) or size < 0 or size > _MAX_PYTHON_BYTES:
        raise ReviewError("Changed Python source exceeds the static-review size limit.")
    if item.get("encoding") != "base64" or not isinstance(item.get("content"), str):
        raise ReviewError("Changed Python source encoding is unavailable or unsupported.")
    try:
        raw = base64.b64decode(re.sub(r"\s+", "", item["content"]), validate=True)
        if len(raw) != size:
            raise ReviewError("Changed Python source size does not match its API metadata.")
        return raw.decode("utf-8", errors="strict")
    except (binascii.Error, UnicodeError) as exc:
        raise ReviewError("Changed Python source is not valid base64 UTF-8.") from exc


def validate_patch_completeness(files: Any) -> None:
    """Require GitHub patch hunks to account for every API-reported line change."""
    if not isinstance(files, list) or len(files) > _MAX_FILES:
        raise ReviewError("Changed-file list is malformed or exceeds the trusted review limit.")
    for item in files:
        if not isinstance(item, dict):
            raise ReviewError("Changed-file metadata is malformed.")
        path = item.get("filename")
        additions, deletions = item.get("additions"), item.get("deletions")
        if (
            not canonical_changed_path(path)
            or isinstance(additions, bool) or not isinstance(additions, int) or additions < 0
            or isinstance(deletions, bool) or not isinstance(deletions, int) or deletions < 0
        ):
            raise ReviewError("Changed-file path or line-count metadata is invalid.")
        patch = item.get("patch")
        if not isinstance(patch, str) or not patch:
            # review_changed_files separately blocks missing/non-text patches.
            continue
        observed_additions = 0
        observed_deletions = 0
        for line in patch.splitlines():
            if line.startswith(("@@", "\\ No newline at end of file")):
                continue
            if line.startswith(("+++ b/", "--- a/")):
                continue
            if line.startswith("+"):
                observed_additions += 1
            elif line.startswith("-"):
                observed_deletions += 1
        if observed_additions != additions or observed_deletions != deletions:
            raise ReviewError(
                f"Patch for {path} is incomplete or inconsistent with GitHub metadata "
                f"(expected +{additions}/-{deletions}, received "
                f"+{observed_additions}/-{observed_deletions})."
            )


def review_changed_files(files: Any, python_sources: dict[str, Any]) -> list[dict[str, str]]:
    if not isinstance(files, list) or len(files) > _MAX_FILES:
        return [{"rule":"changed_file_list_invalid","path":"","detail":"Changed files must be a list of at most 300 entries."}]
    paths, diff_parts, findings = [], [], []
    for item in files:
        if not isinstance(item, dict):
            findings.append({"rule":"changed_file_entry_invalid","path":"","detail":"Changed-file entry is malformed."})
            continue
        path = item.get("filename")
        if not canonical_changed_path(path):
            findings.append({"rule":"unsafe_changed_path","path":str(path)[:160],"detail":"Changed path is not a canonical repository-relative POSIX path."})
            continue
        paths.append(path)
        if path.startswith(".github/workflows/") or path in {
            "scripts/jarvis_trusted_pr_review.py", "scripts/jarvis_patch_review.py",
            "scripts/jarvis_ci_strict_review.py"
        }:
            findings.append({"rule":"trusted_review_control_changed","path":path,
                             "detail":"Workflow or trusted reviewer changes require separate human/admin control."})
        status = item.get("status")
        if status not in {"added","modified","removed","renamed","copied","changed","unchanged"}:
            findings.append({"rule":"changed_file_status_invalid","path":path,"detail":"Changed-file status is missing or unsupported."})
            continue
        patch = item.get("patch")
        if isinstance(patch, str) and patch:
            diff_parts.append(f"diff --git a/{path} b/{path}\n--- a/{path}\n+++ b/{path}\n{patch}\n")
        else:
            findings.append({"rule":"review_patch_unavailable","path":path,"detail":"GitHub did not return a text patch; trusted review fails closed."})
        if path.endswith(".py") and status != "removed":
            if path not in python_sources:
                findings.append({"rule":"python_source_snapshot_missing","path":path,"detail":"Exact PR-head Python source blob was not fetched."})
            else:
                try:
                    ast.parse(decode_python_content(python_sources[path], path), filename=path)
                except (ReviewError, SyntaxError) as exc:
                    findings.append({"rule":"python_static_parse","path":path,"detail":str(exc)[:240]})
    pairs = (
        (("app/src/main/",), ("app/src/test/","app/src/androidTest/")),
        (("worker/src/",), ("worker/test/",)),
        (("scripts/","sandbox/"), ("tests/",)),
    )
    for source_prefixes, test_prefixes in pairs:
        if any(p.startswith(source_prefixes) for p in paths) and not any(p.startswith(test_prefixes) for p in paths):
            findings.append({"rule":"missing_regression_test_changes","path":", ".join(source_prefixes),
                             "detail":"Production changes require regression-test changes in the same PR."})
    findings.extend(review_diff("\n".join(diff_parts)))
    return findings


class GitHubApi:
    def __init__(self, token: str, repository: str, api_url: str = "https://api.github.com") -> None:
        parsed = urllib.parse.urlsplit(api_url)
        if (not token or not _REPO.fullmatch(repository) or parsed.scheme != "https"
            or parsed.hostname != "api.github.com" or parsed.username or parsed.password):
            raise ReviewError("GitHub API configuration is incomplete or invalid.")
        self.token, self.repository, self.api_url = token, repository, api_url.rstrip("/")

    def request_json(self, path: str, method: str = "GET", body: dict[str, Any] | None = None) -> Any:
        path_only = path.split("?", 1)[0]
        if not path.startswith("/repos/") or any(part == ".." for part in path_only.split("/")):
            raise ReviewError("Refusing an unsafe GitHub API path.")
        payload = None if body is None else json.dumps(body, separators=(",", ":")).encode()
        request = urllib.request.Request(
            self.api_url + path, data=payload, method=method,
            headers={
                "Accept":"application/vnd.github+json", "Authorization":"Bearer " + self.token,
                "X-GitHub-Api-Version":"2022-11-28", "User-Agent":"JARVIS-trusted-static-review",
                **({"Content-Type":"application/json"} if payload is not None else {}),
            },
        )
        try:
            with urllib.request.urlopen(request, timeout=20) as response:
                raw = response.read(8 * 1024 * 1024 + 1)
                if len(raw) > 8 * 1024 * 1024:
                    raise ReviewError("GitHub API response exceeds the 8 MiB safety limit.")
                return json.loads(raw.decode("utf-8"))
        except urllib.error.HTTPError as exc:
            raise ReviewError(f"GitHub API returned HTTP {exc.code} for a trusted review request.") from exc
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError, UnicodeError) as exc:
            raise ReviewError("GitHub API request failed or returned invalid JSON.") from exc

    def get_pull_request(self, number: int) -> dict[str, Any]:
        result = self.request_json(f"/repos/{self.repository}/pulls/{number}")
        if not isinstance(result, dict):
            raise ReviewError("Canonical pull-request response is malformed.")
        return result

    def get_changed_files(self, number: int) -> list[dict[str, Any]]:
        files = []
        for page in range(1, 4):
            result = self.request_json(f"/repos/{self.repository}/pulls/{number}/files?per_page=100&page={page}")
            if not isinstance(result, list):
                raise ReviewError("GitHub changed-file response is malformed.")
            files.extend(result)
            if len(files) > _MAX_FILES:
                raise ReviewError("Pull request exceeds the 300-file trusted review limit.")
            if len(result) < 100:
                return files
        return files

    def get_python_source(self, path: str, head_sha: str, source_repository: str) -> dict[str, Any]:
        if source_repository != self.repository:
            raise ReviewError("Fork pull requests are not eligible for trusted status publishing.")
        if not hasattr(self, "_tree_entries"):
            commit = self.request_json(f"/repos/{self.repository}/git/commits/{head_sha}")
            if not isinstance(commit, dict) or not isinstance(commit.get("tree"), dict):
                raise ReviewError("Exact PR-head Git commit metadata is unavailable.")
            tree_sha = commit["tree"].get("sha")
            if not _is_sha(tree_sha):
                raise ReviewError("Exact PR-head Git tree SHA is invalid.")
            tree = self.request_json(f"/repos/{self.repository}/git/trees/{tree_sha}?recursive=1")
            if not isinstance(tree, dict) or tree.get("truncated") is not False or not isinstance(tree.get("tree"), list):
                raise ReviewError("Exact PR-head Git tree is missing, malformed, or truncated.")
            self._tree_entries = {}
            for entry in tree["tree"]:
                if isinstance(entry, dict) and isinstance(entry.get("path"), str):
                    self._tree_entries.setdefault(entry["path"], []).append(entry)
        entries = self._tree_entries.get(path, [])
        if len(entries) != 1:
            raise ReviewError("Changed Python path is absent or ambiguous in the exact Git tree.")
        blob_sha = validate_regular_git_blob_entry(entries[0], path)
        blob = self.request_json(f"/repos/{self.repository}/git/blobs/{blob_sha}")
        if not isinstance(blob, dict) or blob.get("sha") != blob_sha:
            raise ReviewError("Exact Python blob identity did not match the Git tree.")
        return {"type":"file","path":path,"size":blob.get("size"),
                "encoding":blob.get("encoding"),"content":blob.get("content")}

    def set_status(self, sha: str, state: str, description: str, target_url: str) -> None:
        if not _is_sha(sha) or state not in {"pending","success","failure","error"}:
            raise ReviewError("Commit status input is invalid.")
        self.request_json(
            f"/repos/{self.repository}/statuses/{sha}", "POST",
            {"state":state,"context":_CONTEXT,"description":description[:140],"target_url":target_url},
        )


def validate_canonical_pull_request(pr: Any, number: int, head_sha: str, base_repository: str) -> tuple[int, str]:
    if not isinstance(pr, dict) or pr.get("number") != number or pr.get("state") != "open":
        raise ReviewError("Canonical pull request is not open or does not match the requested number.")
    head, base = pr.get("head"), pr.get("base")
    if not isinstance(head, dict) or not isinstance(base, dict) or head.get("sha") != head_sha or base.get("ref") != "main":
        raise ReviewError("Canonical pull-request head changed or does not target main.")
    base_repo, head_repo = base.get("repo"), head.get("repo")
    if not isinstance(base_repo, dict) or base_repo.get("full_name") != base_repository or not isinstance(head_repo, dict) or head_repo.get("full_name") != base_repository:
        raise ReviewError("Trusted status publishing is restricted to same-repository pull requests.")
    count = pr.get("changed_files")
    if isinstance(count, bool) or not isinstance(count, int) or count < 1 or count > _MAX_FILES:
        raise ReviewError("Pull request file count is empty, invalid, or exceeds the 300-file review cap.")
    return count, base_repository


def fetch_and_review_pr(api: GitHubApi, number: int, head_sha: str) -> list[dict[str, str]]:
    count, source_repo = validate_canonical_pull_request(api.get_pull_request(number), number, head_sha, api.repository)
    files = api.get_changed_files(number)
    if len(files) != count:
        raise ReviewError("GitHub returned an incomplete changed-file list; trusted review fails closed.")
    validate_patch_completeness(files)
    sources = {}
    for item in files:
        if isinstance(item, dict) and isinstance(item.get("filename"), str) and item["filename"].endswith(".py") and item.get("status") != "removed":
            path = item["filename"]
            if canonical_changed_path(path):
                sources[path] = api.get_python_source(path, head_sha, source_repo)
    return review_changed_files(files, sources)


def main() -> int:
    repository = os.environ.get("GITHUB_REPOSITORY", "")
    token = os.environ.get("GITHUB_TOKEN", "")
    event_path = os.environ.get("GITHUB_EVENT_PATH", "")
    if os.environ.get("JARVIS_TARGET_BRANCH", "main") != "main":
        raise ReviewError("Trusted static review is pinned to main.")
    try:
        with open(event_path, encoding="utf-8") as stream:
            payload = json.load(stream)
    except (OSError, json.JSONDecodeError, UnicodeError) as exc:
        raise ReviewError("GitHub workflow event file could not be read safely.") from exc
    run = parse_workflow_run_event(payload, repository)
    api = GitHubApi(token, repository, os.environ.get("GITHUB_API_URL", "https://api.github.com"))
    detail = api.request_json(f"/repos/{repository}/actions/runs/{run.run_id}")
    if not isinstance(detail, dict) or detail.get("id") != run.run_id or detail.get("event") != "pull_request" or detail.get("status") != "completed" or detail.get("name") != run.name or detail.get("workflow_id") != run.workflow_id or detail.get("head_sha") != run.head_sha:
        raise ReviewError("Canonical workflow-run metadata does not match the triggering event.")
    numbers = current_main_pr_numbers(detail.get("pull_requests"), run.head_sha)
    if not numbers:
        print("No current PR targeting main matches this completed run; no status was posted.")
        return 0
    failed = False
    for number in numbers:
        pending = False
        try:
            validate_canonical_pull_request(api.get_pull_request(number), number, run.head_sha, repository)
            api.set_status(run.head_sha, "pending", "Independent static review is running.", run.html_url)
            pending = True
            findings = fetch_and_review_pr(api, number, run.head_sha)
            if findings:
                api.set_status(run.head_sha, "failure", f"Trusted static review blocked ({len(findings)} finding(s)).", run.html_url)
                for finding in findings[:40]:
                    print(f"BLOCK {finding.get('rule')} {finding.get('path')}: {finding.get('detail')}")
                failed = True
            else:
                api.set_status(run.head_sha, "success", "Independent base-branch static review passed.", run.html_url)
                print(f"Trusted static review passed for PR #{number} at {run.head_sha}.")
        except Exception as exc:
            if pending:
                try:
                    api.set_status(run.head_sha, "failure", "Trusted static review could not complete; fail closed.", run.html_url)
                except Exception:
                    pass
            print(f"Trusted static review failed closed for PR #{number}: {exc}", file=sys.stderr)
            failed = True
    return 1 if failed else 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except ReviewError as exc:
        print(f"JARVIS trusted static review failed closed: {exc}", file=sys.stderr)
        raise SystemExit(1)
