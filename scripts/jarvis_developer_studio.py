#!/usr/bin/env python3
"""Create and verify local static websites in isolated JARVIS worktrees."""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import sys
import time
import zipfile
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urlsplit

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import jarvis_self_improvement_workspace as workspace

MAX_FILES = 20
MAX_BYTES = 2_000_000
ARTIFACTS = workspace.WORKSPACES.parent / "developer-studio-artifacts"
EXCLUDED = {".git", "node_modules", "__pycache__", "dist", "build", ".jarvis"}
SECRET_NAMES = {".env", ".env.local", ".env.production", ".DS_Store"}
SECRET_SUFFIXES = {".pyc", ".pem", ".key", ".p12", ".pfx", ".jks"}


class DeveloperStudioError(workspace.WorkspaceError):
    pass


class SiteParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.lang = ""
        self.title = ""
        self.h1 = ""
        self.main = False
        self.viewport = False
        self.in_title = False
        self.in_h1 = False
        self.resources = []
        self.missing_alt = []

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "html":
            self.lang = str(attrs.get("lang") or "").strip()
        elif tag == "title":
            self.in_title = True
        elif tag == "h1":
            self.in_h1 = True
        elif tag == "main":
            self.main = True
        elif tag == "meta" and str(attrs.get("name") or "").lower() == "viewport":
            self.viewport = bool(attrs.get("content"))
        elif tag == "script" and attrs.get("src"):
            self.resources.append(("script", str(attrs["src"])))
        elif tag == "link" and attrs.get("href") and "stylesheet" in str(attrs.get("rel") or "").lower().split():
            self.resources.append(("stylesheet", str(attrs["href"])))
        elif tag == "img":
            if not str(attrs.get("alt") or "").strip():
                self.missing_alt.append(str(attrs.get("src") or "(missing src)"))
            if attrs.get("src"):
                self.resources.append(("image", str(attrs["src"])))

    def handle_endtag(self, tag):
        if tag == "title":
            self.in_title = False
        elif tag == "h1":
            self.in_h1 = False

    def handle_data(self, data):
        if self.in_title:
            self.title += data
        if self.in_h1:
            self.h1 += data


def slugify(value):
    if not isinstance(value, str) or not value.strip() or len(value.strip()) > 100:
        raise DeveloperStudioError("Project name must contain 1–100 characters.")
    slug = re.sub(r"[^a-z0-9]+", "-", value.lower()).strip("-")[:48].strip("-")
    if not slug:
        raise DeveloperStudioError("Project name does not produce a safe directory name.")
    return slug


def safe_project_root(target: Path, relative: str) -> Path:
    path = Path(relative)
    if path.is_absolute() or ".." in path.parts or len(path.parts) != 2 or path.parts[0] != "projects":
        raise DeveloperStudioError("Project path must be projects/<safe-name> inside the isolated worktree.")
    if (target / "projects").is_symlink():
        raise DeveloperStudioError("Project parent must not be a symbolic link.")
    candidate = target / path
    resolved = candidate.resolve()
    if target.resolve() not in resolved.parents or candidate.is_symlink():
        raise DeveloperStudioError("Project path escapes the isolated worktree.")
    return candidate


def validate_site(target: Path, relative: str, mission: dict) -> dict:
    root = safe_project_root(target, relative)
    required = ("index.html", "styles.css", "app.js", "README.md", "tests/test_site.py")
    if not root.is_dir():
        return {"ok": False, "error": "Generated project directory is missing.", "results": []}
    for name in required:
        item = root / name
        if item.is_symlink() or not item.is_file():
            return {"ok": False, "error": f"Required project file is missing or unsafe: {name}", "results": []}

    files, total = [], 0
    for item in root.rglob("*"):
        if item.is_symlink():
            return {"ok": False, "error": "Project contains a symbolic link.", "results": []}
        if not item.is_file():
            continue
        rel = item.relative_to(root)
        if any(part in EXCLUDED for part in rel.parts) or item.name in SECRET_NAMES or item.suffix.lower() in SECRET_SUFFIXES:
            return {"ok": False, "error": f"Project contains a forbidden cache, secret, or build artifact: {rel}", "results": []}
        size = item.stat().st_size
        if size > 1_000_000:
            return {"ok": False, "error": f"Project file exceeds the size limit: {rel}", "results": []}
        total += size
        files.append(rel.as_posix())
    if len(files) > MAX_FILES or total > MAX_BYTES:
        return {"ok": False, "error": "Project exceeds the bounded file-count or total-size limit.", "results": []}

    try:
        html = (root / "index.html").read_text(encoding="utf-8")
        css = (root / "styles.css").read_text(encoding="utf-8")
        js = (root / "app.js").read_text(encoding="utf-8")
        readme = (root / "README.md").read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        return {"ok": False, "error": f"Project text file could not be read: {exc}", "results": []}

    parser = SiteParser()
    parser.feed(html)
    parser.close()
    if not parser.lang or not parser.title.strip() or not parser.h1.strip() or not parser.main or not parser.viewport:
        return {"ok": False, "error": "HTML needs lang, title, viewport, main landmark, and non-empty h1.", "results": []}
    if parser.missing_alt:
        return {"ok": False, "error": "Every image must include descriptive alt text.", "results": []}
    for kind, value in parser.resources:
        parsed = urlsplit(value)
        if parsed.scheme or parsed.netloc or value.startswith("//") or not parsed.path or parsed.path.startswith("/") or ".." in Path(parsed.path).parts:
            return {"ok": False, "error": f"Remote or unsafe {kind} resource is not permitted: {value[:120]}", "results": []}
        resource = root / parsed.path
        if resource.is_symlink() or not resource.is_file():
            return {"ok": False, "error": f"Local {kind} resource does not exist: {value[:120]}", "results": []}
        try:
            resource.resolve().relative_to(root.resolve())
        except ValueError:
            return {"ok": False, "error": f"Local {kind} resource escapes the project: {value[:120]}", "results": []}
    if re.search(r"""@import\s+url\s*\(|url\s*\(\s*['"]?https?://""", css, re.IGNORECASE):
        return {"ok": False, "error": "CSS must not load remote assets.", "results": []}
    if re.search(r"""\bfetch\s*\(\s*['"]https?://|XMLHttpRequest""", js, re.IGNORECASE):
        return {"ok": False, "error": "Static project JavaScript must not make remote requests.", "results": []}
    if re.search(r"lorem ipsum|coming soon|todo|fixme", html + "\n" + css + "\n" + js, re.IGNORECASE):
        return {"ok": False, "error": "Project still contains placeholder or unfinished content.", "results": []}
    if "@media" not in css:
        return {"ok": False, "error": "Website CSS must include a responsive media query.", "results": []}
    if "index.html" not in readme.lower() or "python -m http.server" not in readme:
        return {"ok": False, "error": "README must explain how to preview the website locally.", "results": []}

    node = shutil.which("node")
    if not node:
        return {"ok": False, "blocked": True, "error": "Node.js is required for website JavaScript validation.", "results": []}
    node_result = workspace.run([node, "--check", str(Path(relative) / "app.js")], target, 60)
    results = [{
        "check": "project_node_syntax", "command": "node --check " + relative + "/app.js",
        "exit_code": node_result.returncode, "output": node_result.stdout[-3000:],
    }]
    if node_result.returncode:
        return {"ok": False, "error": "Generated website JavaScript failed syntax validation.", "results": results}

    command = [sys.executable, "-m", "unittest", "discover", "-s", str(Path(relative) / "tests"), "-p", "test_*.py"]
    test_result = workspace.run(command, target, min(180, mission["max_build_minutes"] * 60))
    results.append({
        "check": "project_tests", "command": " ".join(command),
        "exit_code": test_result.returncode, "output": test_result.stdout[-4000:],
    })
    match = re.search(r"Ran (\d+) tests?", test_result.stdout)
    if test_result.returncode or not match or int(match.group(1)) < 1:
        return {"ok": False, "error": "Project regression tests failed or no tests were discovered.", "results": results}
    return {"ok": True, "results": results, "files": sorted(files), "bytes": total,
            "evidence": "HTML structure, local assets, responsive CSS, JS syntax, and project tests passed."}


def package_site(root: Path, slug: str, mission_id: str) -> Path:
    ARTIFACTS.mkdir(mode=0o700, parents=True, exist_ok=True)
    if ARTIFACTS.is_symlink():
        raise DeveloperStudioError("Artifact directory must not be a symbolic link.")
    os.chmod(ARTIFACTS, 0o700)
    archive_path = ARTIFACTS / f"{slug}-{mission_id}.zip"
    if archive_path.is_symlink():
        raise DeveloperStudioError("Refusing to overwrite a symbolic-link artifact.")
    total = 0
    with zipfile.ZipFile(archive_path, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as archive:
        for item in sorted(root.rglob("*")):
            if item.is_symlink():
                raise DeveloperStudioError("Refusing to package symbolic links.")
            if not item.is_file():
                continue
            rel = item.relative_to(root)
            if any(part in EXCLUDED for part in rel.parts) or item.name in SECRET_NAMES or item.suffix.lower() in SECRET_SUFFIXES:
                continue
            total += item.stat().st_size
            if total > MAX_BYTES:
                raise DeveloperStudioError("Project artifact exceeds the total size limit.")
            archive.write(item, (Path(slug) / rel).as_posix())
    os.chmod(archive_path, 0o600)
    return archive_path


def create_static_site(request: dict, mission: dict) -> dict:
    project_name = request.get("project_name") or str(request.get("brief") or mission.get("goal") or "")[:80]
    brief = request.get("brief") or request.get("goal") or mission.get("goal")
    if not isinstance(brief, str) or not brief.strip() or len(brief) > 4000:
        raise DeveloperStudioError("A non-empty project brief of at most 4,000 characters is required.")
    slug = slugify(project_name)
    relative = "projects/" + slug
    if not workspace.allowed_path(relative, mission.get("allowed_paths", [])):
        raise DeveloperStudioError("Approved mission scope does not include the requested project directory.")
    scoped = dict(mission, allowed_paths=[relative], goal="Create and verify static website " + slug)
    base = request.get("base_revision") or workspace.git(workspace.ROOT, "rev-parse", "HEAD")
    ledger_path = workspace.MISSION_LEDGER_ROOT / (mission["id"] + ".json")
    if not ledger_path.exists() and workspace.git(workspace.ROOT, "ls-tree", "-r", "--name-only", base, "--", relative):
        raise DeveloperStudioError("A project with this name already exists in the approved base revision.")

    with workspace.mission_execution_lock(mission["id"]):
        target, branch = workspace.ensure_worktree(scoped, base, branch_prefix="jarvis/developer-studio/")
        workspace.ledger_start(scoped, base, branch)
        root = safe_project_root(target, relative)
        root.mkdir(mode=0o700, parents=True, exist_ok=True)
        attempts, failure, summary = [], "", ""
        deadline = time.monotonic() + mission["max_build_minutes"] * 60
        for attempt in range(1, 4):
            if time.monotonic() >= deadline:
                failure = "Developer Studio time budget was exhausted."
                break
            current_files = []
            for item in sorted(root.rglob("*")):
                if item.is_file() and not item.is_symlink():
                    try:
                        current_files.append("\n--- " + item.relative_to(target).as_posix() + " ---\n" + item.read_text(encoding="utf-8")[:1400])
                    except (OSError, UnicodeDecodeError):
                        continue
            extra = (
                "Project type: static_site\nProject name: " + slug + "\n"
                "User brief: " + brief.strip() + "\nProject directory: " + relative + "\n"
                "Required files: index.html, styles.css, app.js, README.md, tests/test_site.py.\n"
                "Create a polished responsive accessible website with semantic HTML and meaningful local JavaScript interaction.\n"
                "Use local assets only. No CDN, remote fonts, remote images, analytics, external scripts, or remote fetch calls.\n"
                "The test file must contain a discoverable unittest.TestCase with at least one real test.\n"
                "No TODO, FIXME, lorem ipsum, or unfinished sections. Only modify files inside " + relative + ".\n"
                + "".join(current_files)[:4500]
            )
            if failure:
                extra += "\nPrevious failure to repair:\n" + failure[:3000]
                extra += "\nCurrent scoped diff:\n" + workspace.git(target, "diff", "--", relative)[:2500]
            context = workspace.model_context(target, scoped, extra)
            prompt = (
                "You are JARVIS Developer Studio. Build a complete locally runnable static website from the user brief.\n"
                "Return only JSON with string summary and string patch fields. Patch must be a complete unified Git diff.\n"
                "Required files: " + relative + "/index.html, styles.css, app.js, README.md, tests/test_site.py.\n"
                "Use semantic, accessible HTML; responsive CSS; meaningful JavaScript interaction; local assets only.\n"
                "The regression test must be a real unittest.TestCase discovered by unittest discover.\n"
                "Change production website files and the test file together. Only edit under " + relative + ".\n"
                "No shell commands, credentials, remote requests, deployment, or publishing. Patch limit 6 KiB.\n"
                "Use actual newlines and valid unified-diff hunk ranges. User brief: " + brief.strip()
            )
            try:
                summary, patch = workspace.parse_ai_patch(workspace.ask_model(prompt, context))
                if not patch:
                    failure = "Developer Studio returned an empty patch."
                    attempts.append({"attempt": attempt, "summary": summary, "validation_ok": False, "error": failure})
                    continue
                applied = workspace.apply_patch({"patch": patch}, scoped)
                if not workspace._specialist_patch_has_source_and_test(applied["paths"]):
                    failure = "Project patch must change website implementation and an automated test file."
                    attempts.append({"attempt": attempt, "summary": summary, "changed_files": applied["paths"],
                                     "validation_ok": False, "error": failure})
                    workspace.ledger_checkpoint(mission["id"], {"phase": "project_acceptance_rejected", "attempt": attempt},
                                                {"passed": False, "error": failure})
                    continue
                review = workspace.review_before_tests(target, scoped)
                if not review["ok"]:
                    failure = "Pre-test review rejected project patch: " + json.dumps(review["findings"])[:2500]
                    attempts.append({"attempt": attempt, "summary": summary, "changed_files": applied["paths"],
                                     "validation_ok": False, "error": failure})
                    workspace.ledger_checkpoint(mission["id"], {"phase": "project_review_rejected", "attempt": attempt},
                                                {"passed": False, "findings": review["findings"]})
                    continue
                checks = workspace.validation_checks_for_paths(applied["paths"])
                global_result = workspace.validate({"checks": checks}, scoped)
                if global_result.get("blocked"):
                    workspace.ledger_finish(mission["id"], "blocked", {"phase": "global_validation_blocked"},
                                             {"passed": False, "error": global_result.get("error")})
                    return {"ok": False, "status": "blocked", "operation": "developer_project_create",
                            "mission_id": mission["id"], "error": global_result.get("error")}
                site_result = validate_site(target, relative, mission)
                results = global_result.get("results", []) + site_result.get("results", [])
                passed = bool(global_result.get("ok")) and bool(site_result.get("ok"))
                attempts.append({"attempt": attempt, "summary": summary, "changed_files": applied["paths"],
                                 "validation_ok": passed, "pretest_review": review, "results": results})
                if not passed:
                    failure = str(global_result.get("evidence") or "") + "\n" + str(site_result.get("error") or "") + "\n" + json.dumps(results)[:3000]
                    workspace.ledger_checkpoint(mission["id"], {"phase": "project_validation_failed", "attempt": attempt},
                                                {"passed": False, "results": results, "error": failure[:2500]})
                    continue
                changed, revision = workspace.commit_isolated_changes(target, scoped, summary)
                workspace.record_validation_evidence(target, scoped, summary, checks, results, revision, base)
                artifact = package_site(root, slug, mission["id"])
                workspace.ledger_finish(
                    mission["id"], "completed",
                    {"phase": "project_created_and_verified", "workspace_revision": revision,
                     "project_path": relative, "artifact_path": str(artifact)},
                    {"passed": True, "changed_files": changed, "checks": checks, "results": results,
                     "project_path": relative, "artifact_path": str(artifact), "revision": revision},
                )
                return {"ok": True, "status": "completed", "operation": "developer_project_create",
                        "mission_id": mission["id"], "project_name": project_name, "project_type": "static_site",
                        "project_path": str(root), "artifact_path": str(artifact), "workspace": str(target),
                        "branch": branch, "revision": revision, "changed_files": changed, "attempts": attempts,
                        "evidence": "Isolated website source and regression test passed global checks, deterministic site validation, JavaScript syntax validation, and project tests. A local commit and ZIP artifact were created; nothing was published or deployed."}
            except workspace.WorkspaceError as exc:
                failure = str(exc)
                attempts.append({"attempt": attempt, "summary": summary, "validation_ok": False, "error": failure})
                workspace.ledger_checkpoint(mission["id"], {"phase": "project_attempt_failed", "attempt": attempt},
                                            {"passed": False, "error": failure[:2500]})
        workspace.ledger_finish(mission["id"], "failed", {"phase": "project_creation_failed"},
                                {"passed": False, "attempts": attempts, "error": failure[:2500]})
        return {"ok": False, "status": "failed", "operation": "developer_project_create",
                "mission_id": mission["id"], "project_path": relative, "attempts": attempts,
                "error": failure or "Developer Studio could not verify the generated project."}


def main():
    parser = argparse.ArgumentParser(description="JARVIS Developer Studio static website creator")
    parser.add_argument("--request", required=True, help="JSON request containing the approved mission and project brief")
    args = parser.parse_args()
    try:
        request = json.loads(args.request)
        if not isinstance(request, dict):
            raise DeveloperStudioError("Developer Studio request must be a JSON object.")
        mission = workspace.validate_mission(request)
        result = create_static_site(request, mission)
    except (DeveloperStudioError, workspace.WorkspaceError, json.JSONDecodeError) as exc:
        result = {"ok": False, "status": "failed", "operation": "developer_project_create", "error": str(exc)}
    print(json.dumps(result, ensure_ascii=False))
    if not result.get("ok"):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
