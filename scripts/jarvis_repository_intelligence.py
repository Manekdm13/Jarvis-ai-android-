#!/usr/bin/env python3
"""Build a bounded, secret-aware structural index of a JARVIS source checkout.

This is repository intelligence, not a code executor. It reads source metadata and
small text files only; it never follows symlinks or reads credential-bearing paths.
"""
from __future__ import annotations

import argparse
import json
import re
from collections import Counter
from pathlib import Path

DEFAULT_MAX_FILES = 12000
DEFAULT_MAX_FILE_BYTES = 512 * 1024
SKIP_DIRS = {
    ".git", ".gradle", ".idea", ".kotlin", ".venv", "venv", "node_modules",
    "build", "dist", "out", "target", "__pycache__", ".pytest_cache",
    ".next", ".dart_tool", "Pods", "vendor",
}
SECRET_PARTS = {
    ".env", "secrets", "credentials", "keystore", "signing", "private_key",
    "id_rsa", "id_ed25519", "token", "password", "apikey", "api_key",
}
TEXT_SUFFIXES = {
    ".kt", ".kts", ".java", ".py", ".js", ".jsx", ".ts", ".tsx", ".json",
    ".toml", ".yaml", ".yml", ".xml", ".md", ".gradle", ".properties",
    ".sql", ".sh", ".txt",
}
IMPORT_RE = re.compile(r"^\\s*import\\s+(?:static\\s+)?([A-Za-z_][\\w.]*)", re.M)
PACKAGE_RE = re.compile(r"^\\s*package\\s+([A-Za-z_][\\w.]*)", re.M)
INCLUDE_RE = re.compile(r"""include\\s*\\(([^)]*)\\)|include\\s+([^\\n]+)""", re.S)
QUOTED_RE = re.compile(r"""["'](:?[A-Za-z0-9_.:-]+)["']""")


class IndexError(ValueError):
    """Unsafe or invalid repository-index request."""


def _is_secret_path(relative: Path) -> bool:
    parts = [part.lower() for part in relative.parts]
    name = relative.name.lower()
    return any(secret in part for part in parts for secret in SECRET_PARTS) or name.endswith(
        (".jks", ".keystore", ".p12", ".pfx", ".pem", ".key")
    )


def _language(path: Path) -> str:
    suffix = path.suffix.lower()
    return {
        ".kt": "kotlin", ".kts": "kotlin", ".java": "java", ".py": "python",
        ".js": "javascript", ".jsx": "javascript", ".ts": "typescript",
        ".tsx": "typescript", ".sql": "sql", ".xml": "xml", ".md": "markdown",
        ".sh": "shell", ".json": "json", ".yaml": "yaml", ".yml": "yaml",
    }.get(suffix, "config")


def _read_small_text(path: Path, max_bytes: int) -> str | None:
    try:
        if path.is_symlink() or not path.is_file() or path.stat().st_size > max_bytes:
            return None
        return path.read_text(encoding="utf-8")
    except (OSError, UnicodeError):
        return None


def build_index(root: str | Path, *, max_files: int = DEFAULT_MAX_FILES,
                max_file_bytes: int = DEFAULT_MAX_FILE_BYTES) -> dict:
    base = Path(root).expanduser().resolve(strict=True)
    if not base.is_dir() or max_files < 1 or max_file_bytes < 1:
        raise IndexError("A repository directory and positive scan limits are required.")

    files, languages, directories = [], Counter(), Counter()
    kotlin_packages, kotlin_imports, test_files = {}, {}, []
    skipped_secrets = 0
    visited = 0

    for current, dirnames, filenames in __import__("os").walk(base, topdown=True, followlinks=False):
        current_path = Path(current)
        dirnames[:] = sorted(
            name for name in dirnames
            if name not in SKIP_DIRS and not (current_path / name).is_symlink()
        )
        for filename in sorted(filenames):
            path = current_path / filename
            relative = path.relative_to(base)
            if _is_secret_path(relative):
                skipped_secrets += 1
                continue
            if path.is_symlink() or path.suffix.lower() not in TEXT_SUFFIXES:
                continue
            visited += 1
            if visited > max_files:
                raise IndexError(f"Repository exceeds the {max_files}-file scan budget.")
            try:
                size = path.stat().st_size
            except OSError:
                continue
            if size > max_file_bytes:
                continue
            rel = relative.as_posix()
            lang = _language(path)
            languages[lang] += 1
            directories[relative.parent.as_posix() or "."] += 1
            item = {"path": rel, "language": lang, "bytes": size}
            files.append(item)
            if "test" in relative.parts or relative.name.lower().endswith(("test.kt", "test.py", "tests.ts")):
                test_files.append(rel)
            if path.suffix.lower() in {".kt", ".kts", ".java"}:
                content = _read_small_text(path, max_file_bytes)
                if content is not None:
                    package = PACKAGE_RE.search(content)
                    if package:
                        kotlin_packages[rel] = package.group(1)
                    imports = sorted(set(IMPORT_RE.findall(content)))
                    if imports:
                        kotlin_imports[rel] = imports[:120]

    gradle_modules = []
    for settings in (base / "settings.gradle", base / "settings.gradle.kts"):
        content = _read_small_text(settings, max_file_bytes)
        if content:
            for match in INCLUDE_RE.finditer(content):
                raw = match.group(1) or match.group(2) or ""
                gradle_modules.extend(QUOTED_RE.findall(raw))
            break

    files.sort(key=lambda item: item["path"])
    return {
        "schema_version": 1,
        "root_name": base.name,
        "summary": {
            "indexed_files": len(files),
            "language_counts": dict(sorted(languages.items())),
            "directory_counts": dict(sorted(directories.items())),
            "test_file_count": len(test_files),
            "excluded_secret_path_count": skipped_secrets,
            "scan_budget": {"max_files": max_files, "max_file_bytes": max_file_bytes},
        },
        "gradle_modules": sorted(set(gradle_modules)),
        "files": files,
        "test_files": sorted(test_files),
        "kotlin_packages": dict(sorted(kotlin_packages.items())),
        "kotlin_imports": dict(sorted(kotlin_imports.items())),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--max-files", type=int, default=DEFAULT_MAX_FILES)
    parser.add_argument("--max-file-bytes", type=int, default=DEFAULT_MAX_FILE_BYTES)
    args = parser.parse_args()
    try:
        result = build_index(args.root, max_files=args.max_files, max_file_bytes=args.max_file_bytes)
        rendered = json.dumps(result, ensure_ascii=False, indent=2)
        if args.output:
            args.output.parent.mkdir(parents=True, exist_ok=True)
            temporary = args.output.with_suffix(args.output.suffix + ".tmp")
            temporary.write_text(rendered + "\\n", encoding="utf-8")
            temporary.replace(args.output)
        else:
            print(rendered)
        return 0
    except (IndexError, OSError, ValueError) as exc:
        print(json.dumps({"ok": False, "error": str(exc)}))
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
