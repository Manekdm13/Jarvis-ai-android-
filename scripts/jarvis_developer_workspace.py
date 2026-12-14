#!/usr/bin/env python3
"""Permission-bounded project workspace for JARVIS Developer Studio.

This module deliberately exposes file operations and fixed validation presets,
not an arbitrary shell or unrestricted host filesystem. The caller must first
validate an authenticated, explicitly approved mission envelope.
"""
from __future__ import annotations

import ast
import json
import os
import re
import subprocess
import tempfile
from html.parser import HTMLParser
from urllib.parse import urlsplit
from pathlib import Path, PurePosixPath

WORKSPACE_ROOT = Path(os.environ.get(
    "JARVIS_DEVELOPER_WORKSPACES",
    str(Path.home() / ".jarvis" / "developer-workspaces"),
)).expanduser()
MISSION_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
PROTECTED = re.compile(
    r"(^|/)(\.git|\.env([^/]*)?|\.npmrc|\.pypirc|\.netrc|\.git-credentials|"
    r"secrets?([^/]*)?|credentials?([^/]*)?|local\.properties|gradle\.properties|"
    r"google-services\.json|id_rsa|id_ed25519|authorized_keys)(/|$)|"
    r"\.(pem|key|p12|pfx|keystore|jks|mobileprovision)$",
    re.IGNORECASE,
)
MAX_FILES = 100
MAX_FILE_BYTES = 256_000
MAX_TOTAL_BYTES = 1_000_000
MAX_INSPECT_FILES = 300
MAX_COMMAND_SECONDS = 180

CHECKS = {
    "node_test": ["npm", "test"],
    "node_build": ["npm", "run", "build"],
    "node_typecheck": ["npm", "run", "typecheck"],
    "python_unittest": ["python", "-m", "unittest", "discover", "-v"],
    "python_pytest": ["python", "-m", "pytest", "-q"],
    "android_unit": ["./gradlew", "testDebugUnitTest", "--no-daemon"],
    "android_build": ["./gradlew", "assembleDebug", "--no-daemon"],
}


class DeveloperWorkspaceError(RuntimeError):
    pass


def _mission_id(value: object) -> str:
    if not isinstance(value, str) or not MISSION_ID.fullmatch(value):
        raise DeveloperWorkspaceError("A valid approved mission ID is required.")
    return value


def _root() -> Path:
    configured = WORKSPACE_ROOT.expanduser()
    for parent in (configured, *configured.parents):
        if parent.is_symlink():
            raise DeveloperWorkspaceError("Developer workspace root must not traverse symbolic links.")
    configured.mkdir(parents=True, exist_ok=True, mode=0o700)
    root = configured.resolve()
    if not root.is_dir():
        raise DeveloperWorkspaceError("Developer workspace root is not a regular directory.")
    try:
        root.chmod(0o700)
    except OSError:
        pass
    return root


def _workspace(mission_id: object, create: bool = False) -> Path:
    mission = _mission_id(mission_id)
    root = _root()
    candidate = root / mission
    if candidate.is_symlink():
        raise DeveloperWorkspaceError("Workspace symlinks are not permitted.")
    if create:
        candidate.mkdir(mode=0o700, parents=False, exist_ok=True)
    if not candidate.exists() or not candidate.is_dir():
        raise DeveloperWorkspaceError("Developer workspace does not exist; create it first.")
    resolved = candidate.resolve()
    if resolved.parent != root:
        raise DeveloperWorkspaceError("Workspace escaped its configured root.")
    try:
        resolved.chmod(0o700)
    except OSError:
        pass
    return resolved


def _safe_relative(value: object) -> str:
    if not isinstance(value, str) or not value or len(value) > 240:
        raise DeveloperWorkspaceError("File path must be a non-empty relative path under 240 characters.")
    if "\\" in value or value.startswith("/") or re.match(r"^[A-Za-z]:", value):
        raise DeveloperWorkspaceError("Absolute paths and backslash paths are not permitted.")
    if any(part in ("", ".", "..") for part in value.split("/")):
        raise DeveloperWorkspaceError("Path traversal and ambiguous path segments are not permitted.")
    path = PurePosixPath(value)
    if any(part in ("", ".", "..") for part in path.parts):
        raise DeveloperWorkspaceError("Path traversal and ambiguous path segments are not permitted.")
    normalized = path.as_posix()
    if PROTECTED.search(normalized) or normalized.startswith(".git/"):
        raise DeveloperWorkspaceError("Protected credential or repository metadata paths cannot be edited.")
    return normalized


def _target(workspace: Path, relative: str, allow_missing: bool = True) -> Path:
    target = workspace.joinpath(*PurePosixPath(relative).parts)
    current = workspace
    for part in PurePosixPath(relative).parts:
        current = current / part
        if current.is_symlink():
            raise DeveloperWorkspaceError("Symlink traversal is not permitted.")
    resolved_parent = target.parent.resolve()
    if resolved_parent != workspace and workspace not in resolved_parent.parents:
        raise DeveloperWorkspaceError("File path escaped the mission workspace.")
    if target.exists() and not target.is_file():
        raise DeveloperWorkspaceError("Only regular files may be accessed.")
    if not allow_missing and not target.is_file():
        raise DeveloperWorkspaceError("Requested project file does not exist.")
    return target


def create_workspace(mission_id: object) -> dict:
    workspace = _workspace(mission_id, create=True)
    return {"ok": True, "mission_id": str(mission_id), "workspace": str(workspace),
            "status": "created_or_resumed", "isolated": True}


def inspect_workspace(mission_id: object) -> dict:
    workspace = _workspace(mission_id)
    files = []
    total_bytes = 0
    for path in sorted(workspace.rglob("*")):
        relative = path.relative_to(workspace).as_posix()
        if path.is_symlink():
            raise DeveloperWorkspaceError("Workspace contains a symlink; inspection stopped safely.")
        if path.is_dir():
            continue
        if PROTECTED.search(relative) or relative.startswith(".git/"):
            continue
        if not path.is_file():
            continue
        size = path.stat().st_size
        total_bytes += size
        files.append({"path": relative, "bytes": size})
        if len(files) >= MAX_INSPECT_FILES:
            break
    return {"ok": True, "mission_id": str(mission_id), "file_count": len(files),
            "total_bytes": total_bytes, "files": files}


def write_files(mission_id: object, files: object) -> dict:
    workspace = _workspace(mission_id)
    if not isinstance(files, dict) or not files or len(files) > MAX_FILES:
        raise DeveloperWorkspaceError("Provide between 1 and 100 project files.")
    prepared = []
    total = 0
    for raw_path, content in files.items():
        relative = _safe_relative(raw_path)
        if not isinstance(content, str):
            raise DeveloperWorkspaceError("Every project file must contain UTF-8 text.")
        encoded = content.encode("utf-8")
        if len(encoded) > MAX_FILE_BYTES:
            raise DeveloperWorkspaceError("A project file exceeds the 256 KB limit.")
        total += len(encoded)
        prepared.append((relative, encoded))
    if total > MAX_TOTAL_BYTES:
        raise DeveloperWorkspaceError("The project write exceeds the 1 MB mission limit.")
    replacing = {relative for relative, _ in prepared}
    existing_count = 0
    existing_bytes = 0
    for existing in workspace.rglob("*"):
        if existing.is_symlink():
            raise DeveloperWorkspaceError("Workspace contains a symbolic link; write stopped safely.")
        if not existing.is_file():
            continue
        relative = existing.relative_to(workspace).as_posix()
        if relative in replacing:
            continue
        existing_count += 1
        existing_bytes += existing.stat().st_size
    if existing_count + len(prepared) > MAX_FILES:
        raise DeveloperWorkspaceError("The complete workspace would exceed the 100-file mission limit.")
    if existing_bytes + total > MAX_TOTAL_BYTES:
        raise DeveloperWorkspaceError("The complete workspace would exceed the 1 MB mission limit.")
    # Validate every path before changing any file, then stage and atomically replace.
    targets = [(relative, _target(workspace, relative)) for relative, _ in prepared]
    written = []
    for (relative, encoded), (_, target) in zip(prepared, targets):
        target.parent.mkdir(parents=True, exist_ok=True)
        if target.parent.resolve() != workspace and workspace not in target.parent.resolve().parents:
            raise DeveloperWorkspaceError("Project directory escaped the mission workspace.")
        fd, temporary_name = tempfile.mkstemp(prefix=".jarvis-write-", dir=str(target.parent))
        temporary = Path(temporary_name)
        try:
            os.fchmod(fd, 0o600)
            with os.fdopen(fd, "wb") as handle:
                handle.write(encoded)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temporary, target)
        finally:
            temporary.unlink(missing_ok=True)
        written.append({"path": relative, "bytes": len(encoded)})
    return {"ok": True, "mission_id": str(mission_id), "written": written,
            "total_bytes": total, "workspace_only": True}


def _safe_environment() -> dict[str, str]:
    allowed = (
        "PATH", "HOME", "TMPDIR", "TMP", "TEMP", "LANG", "LC_ALL", "TERM",
        "JAVA_HOME", "ANDROID_HOME", "ANDROID_SDK_ROOT", "ANDROID_USER_HOME",
        "ANDROID_NDK_HOME", "ANDROID_NDK_ROOT", "GRADLE_USER_HOME",
    )
    env = {key: os.environ[key] for key in allowed if os.environ.get(key)}
    env.update({"GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull,
                "GIT_TERMINAL_PROMPT": "0", "GCM_INTERACTIVE": "Never"})
    return env


def validate_workspace(mission_id: object, checks: object) -> dict:
    # A fixed command name is not a sandbox: npm scripts, Python tests and Gradle
    # plugins execute project-controlled code. Until a real OS/container sandbox
    # is available on the target device, fail closed and do not start subprocesses.
    workspace = _workspace(mission_id)
    if not isinstance(checks, list) or not checks or len(checks) > 4:
        raise DeveloperWorkspaceError("Select between 1 and 4 fixed validation checks.")
    if any(not isinstance(check, str) or check not in CHECKS for check in checks):
        raise DeveloperWorkspaceError("Validation contains a command outside the fixed allowlist.")
    static_validation = None
    if (workspace / "index.html").is_file():
        static_validation = validate_static_website(mission_id)
    return {
        "ok": False,
        "status": "blocked_sandbox_unavailable",
        "mission_id": str(mission_id),
        "static_validation": static_validation,
        "results": [{
            "check": check,
            "ok": False,
            "skipped": True,
            "error": "Project code was not executed. A genuine OS-level sandbox runtime is not yet implemented for this device.",
        } for check in checks],
        "note": "Static checks may run without executing project code. Runtime tests, dependency scripts and builds remain blocked; no network access or deployment occurred.",
    }



class _StaticWebsiteParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.lang = ""
        self.title = ""
        self.h1 = ""
        self.has_main = False
        self.has_viewport = False
        self.in_title = False
        self.in_h1 = False
        self.resources = []
        self.images_without_alt = []

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "html":
            self.lang = str(attrs.get("lang") or "").strip()
        elif tag == "title":
            self.in_title = True
        elif tag == "h1":
            self.in_h1 = True
        elif tag == "main":
            self.has_main = True
        elif tag == "meta" and str(attrs.get("name") or "").lower() == "viewport":
            self.has_viewport = bool(attrs.get("content"))
        elif tag == "script" and attrs.get("src"):
            self.resources.append(("script", str(attrs["src"])))
        elif tag == "link" and attrs.get("href") and "stylesheet" in str(attrs.get("rel") or "").lower().split():
            self.resources.append(("stylesheet", str(attrs["href"])))
        elif tag == "img":
            if not str(attrs.get("alt") or "").strip():
                self.images_without_alt.append(str(attrs.get("src") or "(missing src)"))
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


def validate_static_website(mission_id: object) -> dict:
    """Perform non-executing static checks; never run generated project code."""
    workspace = _workspace(mission_id)
    required = ("index.html", "styles.css", "app.js", "README.md", "tests/test_site.py")
    contents = {}
    file_list = []
    total_bytes = 0
    for path in sorted(workspace.rglob("*")):
        relative = path.relative_to(workspace).as_posix()
        if path.is_symlink():
            raise DeveloperWorkspaceError("Static website contains a symbolic link; validation stopped safely.")
        if not path.is_file():
            continue
        if PROTECTED.search(relative) or relative.startswith(".git/"):
            raise DeveloperWorkspaceError("Static website contains a protected path.")
        size = path.stat().st_size
        if size > MAX_FILE_BYTES:
            raise DeveloperWorkspaceError("Static website file exceeds the configured size limit.")
        total_bytes += size
        file_list.append(relative)
        if len(file_list) > MAX_FILES or total_bytes > MAX_TOTAL_BYTES:
            raise DeveloperWorkspaceError("Static website exceeds the file-count or total-size limit.")
        try:
            contents[relative] = path.read_text(encoding="utf-8")
        except UnicodeDecodeError as exc:
            raise DeveloperWorkspaceError("Static website files must be UTF-8 text.") from exc

    missing = [name for name in required if name not in contents]
    if missing:
        return {"ok": False, "status": "static_validation_failed", "errors": ["Missing required project files: " + ", ".join(missing)],
                "files": sorted(file_list), "runtime_executed": False}

    html = contents["index.html"]
    css = contents["styles.css"]
    js = contents["app.js"]
    readme = contents["README.md"]
    parser = _StaticWebsiteParser()
    try:
        parser.feed(html)
        parser.close()
    except Exception as exc:
        return {"ok": False, "status": "static_validation_failed", "errors": ["HTML parsing failed: " + str(exc)[:300]],
                "files": sorted(file_list), "runtime_executed": False}

    errors = []
    if not parser.lang or not parser.title.strip() or not parser.h1.strip() or not parser.has_main or not parser.has_viewport:
        errors.append("HTML requires lang, title, viewport metadata, a main landmark, and a non-empty h1.")
    if parser.images_without_alt:
        errors.append("Every image must have descriptive alt text.")
    for kind, value in parser.resources:
        parsed = urlsplit(value)
        if parsed.scheme or parsed.netloc or value.startswith("//") or not parsed.path or parsed.path.startswith("/") or ".." in Path(parsed.path).parts:
            errors.append("Remote or unsafe " + kind + " resource is not permitted: " + value[:120])
            continue
        resource = workspace / parsed.path
        if resource.is_symlink() or not resource.is_file():
            errors.append("Local " + kind + " resource does not exist: " + value[:120])
            continue
        try:
            resource.resolve().relative_to(workspace.resolve())
        except ValueError:
            errors.append("Local " + kind + " resource escapes the workspace: " + value[:120])
    if "@media" not in css:
        errors.append("CSS must include a responsive media query.")
    if re.search(r"@import\s+url\s*\(|url\s*\(\s*['\"]?https?://", css, re.IGNORECASE):
        errors.append("CSS must not load remote assets.")
    if re.search(r"\bfetch\s*\(\s*['\"]https?://|XMLHttpRequest", js, re.IGNORECASE):
        errors.append("Static website JavaScript must not make remote requests.")
    if not re.search(r"addEventListener|on(click|change|input)\s*=", js):
        errors.append("app.js must define a real user interaction handler.")
    if re.search(r"lorem ipsum|coming soon|todo|fixme", html + "\n" + css + "\n" + js, re.IGNORECASE):
        errors.append("Website source still contains placeholder or unfinished content.")
    if "python -m http.server" not in readme:
        errors.append("README must explain how to preview the website locally.")

    try:
        test_tree = ast.parse(contents["tests/test_site.py"], filename="tests/test_site.py")
    except SyntaxError as exc:
        errors.append("Project regression test has invalid Python syntax: " + str(exc)[:240])
        test_tree = None
    if test_tree is not None:
        test_classes = [
            node for node in ast.walk(test_tree)
            if isinstance(node, ast.ClassDef) and any(
                (isinstance(base, ast.Name) and base.id == "TestCase") or
                (isinstance(base, ast.Attribute) and base.attr == "TestCase")
                for base in node.bases
            )
        ]
        has_test_method = any(
            isinstance(node, ast.FunctionDef) and node.name.startswith("test_")
            for cls in test_classes for node in cls.body
        )
        if not test_classes or not has_test_method:
            errors.append("tests/test_site.py must define unittest.TestCase with at least one test_ method.")

    return {
        "ok": not errors,
        "status": "static_checks_passed_runtime_not_executed" if not errors else "static_validation_failed",
        "errors": errors,
        "files": sorted(file_list),
        "runtime_executed": False,
        "evidence": (
            "HTML structure, local assets, responsive CSS, JavaScript interaction markers, README, and test syntax were checked without executing project code."
            if not errors else "Static checks found issues; no project code was executed."
        ),
        "next_step": "A real isolated runtime sandbox is still required before executing project tests, builds, or dependency scripts.",
    }

def execute(operation: str, request: dict) -> dict:
    if not isinstance(request, dict):
        raise DeveloperWorkspaceError("Request must be an object.")
    mission_id = _mission_id(request.get("mission_id"))
    if operation == "developer_create":
        return create_workspace(mission_id)
    if operation == "developer_inspect":
        return inspect_workspace(mission_id)
    if operation == "developer_write":
        return write_files(mission_id, request.get("files"))
    if operation == "developer_validate":
        result = validate_workspace(mission_id, request.get("checks"))
        result["operation"] = "developer_validate"
        result["validation_passed"] = False
        result["static_validation_passed"] = bool(
            isinstance(result.get("static_validation"), dict)
            and result["static_validation"].get("ok") is True
        )
        # The request was processed safely, but runtime validation remains blocked.
        result["ok"] = True
        return result
    raise DeveloperWorkspaceError("Unsupported Developer Studio operation.")


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("operation", choices=("developer_create", "developer_inspect", "developer_write", "developer_validate"))
    parser.add_argument("--request", required=True)
    args = parser.parse_args()
    try:
        result = execute(args.operation, json.loads(args.request))
        print(json.dumps(result, separators=(",", ":")))
        raise SystemExit(0 if result.get("ok") else 2)
    except (DeveloperWorkspaceError, ValueError, OSError) as exc:
        print(json.dumps({"ok": False, "error": str(exc)[:500]}, separators=(",", ":")))
        raise SystemExit(2)
