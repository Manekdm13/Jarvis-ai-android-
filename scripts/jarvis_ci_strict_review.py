#!/usr/bin/env python3
"""Deterministic pre-test CI review. Never executes project code."""
from __future__ import annotations
import gzip, hashlib, json, os, re, subprocess, sys, zlib
from pathlib import Path
from typing import Any
from jarvis_patch_review import review_diff
_SHA=re.compile(r"^[0-9a-f]{40}$")
_ZERO="0"*40
_MAX_FILES=300
_MAX_DIFF=4*1024*1024
_MAX_COMPRESSED_LOCK=1024*1024
_MAX_DECOMPRESSED_LOCK=16*1024*1024
_REVIEWED_COMPRESSED_LOCK="worker/package-lock.json.gz"
_REVIEWED_LOCK_SHA256="7ea72493d2bdb455577c0b0f412b63bd19b5e4f845584440ba422ef9ec9307d4"
class StrictReviewError(RuntimeError): pass
def valid_sha(value:Any)->bool: return isinstance(value,str) and bool(_SHA.fullmatch(value))
def git(root:Path,*args:str)->subprocess.CompletedProcess[str]:
    try:
        return subprocess.run(["git","-C",str(root),*args],check=False,capture_output=True,text=True,encoding="utf-8",errors="strict",timeout=30)
    except (OSError,UnicodeError,subprocess.TimeoutExpired) as exc:
        raise StrictReviewError("Git could not establish the review snapshot safely.") from exc
def require_commit(root:Path,sha:str)->None:
    if not valid_sha(sha): raise StrictReviewError("Review base/head SHA is missing or malformed.")
    if git(root,"cat-file","-e",f"{sha}^{{commit}}").returncode: raise StrictReviewError("Review base/head commit is unavailable in the checkout.")
def review_range(event_name:str,payload:Any,root:Path)->tuple[str,str,bool]:
    if not isinstance(payload,dict): raise StrictReviewError("GitHub event payload is malformed.")
    if event_name=="pull_request":
        pr=payload.get("pull_request")
        if not isinstance(pr,dict): raise StrictReviewError("Pull-request event does not contain canonical refs.")
        base,head=pr.get("base"),pr.get("head")
        if not isinstance(base,dict) or not isinstance(head,dict): raise StrictReviewError("Pull-request base/head metadata is malformed.")
        b,h=base.get("sha"),head.get("sha"); require_commit(root,b); require_commit(root,h)
        return b,h,True
    if event_name=="push":
        before,after=payload.get("before"),payload.get("after")
        if not valid_sha(after): raise StrictReviewError("Push event after-SHA is missing or malformed.")
        require_commit(root,after)
        if before==_ZERO:
            baseline=git(root,"rev-parse","refs/remotes/origin/main^{commit}")
            if baseline.returncode: raise StrictReviewError("Default-branch baseline is unavailable for a first-push review.")
            before=baseline.stdout.strip()
        require_commit(root,before); return before,after,False
    if event_name=="workflow_dispatch":
        h=git(root,"rev-parse","HEAD^{commit}"); b=git(root,"rev-parse","HEAD^1^{commit}")
        if h.returncode or b.returncode: raise StrictReviewError("Manual CI review requires a checkout with a parent commit.")
        hs,bs=h.stdout.strip(),b.stdout.strip(); require_commit(root,bs); require_commit(root,hs)
        return bs,hs,False
    raise StrictReviewError(f"Unsupported CI event for strict review: {event_name or '<empty>'}.")
def verify_reviewed_compressed_lock(root:Path,changed:list[str])->str|None:
    if _REVIEWED_COMPRESSED_LOCK not in changed:
        return None
    try:
        lock_path=root/_REVIEWED_COMPRESSED_LOCK
        if lock_path.stat().st_size>_MAX_COMPRESSED_LOCK:
            raise StrictReviewError("Compressed Worker dependency lock exceeds the compressed-size limit.")
        with gzip.open(lock_path,"rb") as stream:
            lock_bytes=stream.read(_MAX_DECOMPRESSED_LOCK+1)
            if len(lock_bytes)>_MAX_DECOMPRESSED_LOCK or stream.read(1):
                raise StrictReviewError("Compressed Worker dependency lock exceeds the decompressed-size limit.")
        digest=hashlib.sha256(lock_bytes).hexdigest()
        if digest!=_REVIEWED_LOCK_SHA256:
            raise StrictReviewError("Compressed Worker dependency lock does not match the reviewed SHA-256.")
        lock=json.loads(lock_bytes.decode("utf-8"))
        manifest=json.loads((root/"worker/package.json").read_text(encoding="utf-8"))
    except StrictReviewError:
        raise
    except (OSError,EOFError,zlib.error,UnicodeError,json.JSONDecodeError) as exc:
        raise StrictReviewError("Compressed Worker dependency lock could not be decompressed and parsed safely.") from exc
    if not isinstance(lock,dict) or not isinstance(manifest,dict):
        raise StrictReviewError("Compressed Worker dependency lock or manifest is not a JSON object.")
    if lock.get("lockfileVersion")!=3 or lock.get("name")!="jarvis-ai-gateway":
        raise StrictReviewError("Compressed Worker dependency lock has an unexpected npm lockfile identity or version.")
    entries=lock.get("packages")
    if not isinstance(entries,dict) or len(entries)<20:
        raise StrictReviewError("Compressed Worker dependency lock package graph is incomplete.")
    root_package=entries.get("")
    if not isinstance(root_package,dict) or root_package.get("name")!=manifest.get("name") or \
       root_package.get("dependencies")!=manifest.get("dependencies",{}) or \
       root_package.get("devDependencies")!=manifest.get("devDependencies",{}):
        raise StrictReviewError("Compressed Worker dependency lock root dependencies do not exactly match worker/package.json.")
    for name,entry in entries.items():
        if name=="":
            continue
        if not isinstance(name,str) or not name.startswith("node_modules/") or not isinstance(entry,dict):
            raise StrictReviewError("Compressed Worker dependency lock contains an unsupported package entry.")
        if not isinstance(entry.get("version"),str) or not isinstance(entry.get("resolved"),str) or \
           not entry["resolved"].startswith("https://registry.npmjs.org/") or \
           not isinstance(entry.get("integrity"),str) or not entry["integrity"].startswith("sha512-"):
            raise StrictReviewError("Compressed Worker dependency lock contains an unpinned or unverified package entry.")
    return f"Reviewed compressed Worker lock: {len(entries)-1} npm package entries, SHA-256 {digest}."

def collect_review(root:Path,event_name:str,payload:Any)->list[dict[str,str]]:
    base,head,three=review_range(event_name,payload,root)
    rev=f"{base}...{head}" if three else f"{base} {head}"
    names=git(root,"diff","--name-only","-z","--no-ext-diff",*rev.split())
    if names.returncode: raise StrictReviewError("Git could not enumerate the complete changed-file set.")
    changed=[x for x in names.stdout.split("\0") if x]
    if not changed: raise StrictReviewError("The selected base/head range contains no changed files.")
    if len(changed)>_MAX_FILES: raise StrictReviewError(f"Change set exceeds the {_MAX_FILES}-file strict-review limit.")
    raw=git(root,"diff","--raw","--no-abbrev","--no-ext-diff",*rev.split())
    if raw.returncode: raise StrictReviewError("Git could not inspect changed-file modes safely.")
    findings=[]
    for line in raw.stdout.splitlines():
        if not line.startswith(":"): continue
        parts=line.split("\t",1)[0].split()
        if len(parts)<5: raise StrictReviewError("Git returned malformed raw diff metadata.")
        old,new=parts[0][1:],parts[1]
        if new not in {"000000","100644","100755"}:
            findings.append({"rule":"non_regular_git_entry","path":"","detail":f"Changed file has unsupported Git mode {new} (symlinks and submodules are blocked)."})
        elif new=="100755" and old!="100755":
            findings.append({"rule":"git_mode_change","path":"","detail":"Adding or changing an executable file requires separate review."})
        elif old not in {"000000",new} and new!="000000":
            findings.append({"rule":"git_mode_change","path":"","detail":f"Changed file mode {old} -> {new} requires separate review."})
    diff=git(root,"diff","--no-ext-diff","--no-color","--unified=0",*rev.split())
    if diff.returncode: raise StrictReviewError("Git could not generate a complete unified diff.")
    if len(diff.stdout.encode("utf-8"))>_MAX_DIFF: raise StrictReviewError(f"Unified diff exceeds the {_MAX_DIFF}-byte strict-review limit.")
    compressed_lock_review=verify_reviewed_compressed_lock(root,changed)
    for line in diff.stdout.splitlines():
        if line.startswith(("Binary files ","GIT binary patch")):
            allowed_lock_binary=(
                _REVIEWED_COMPRESSED_LOCK in changed and
                line.startswith("Binary files ") and
                bool(re.fullmatch(
                    r"Binary files (?:/dev/null|a/worker/package-lock\.json\.gz) and (?:/dev/null|b/worker/package-lock\.json\.gz) differ",
                    line,
                ))
            )
            if not allowed_lock_binary:
                findings.append({"rule":"binary_diff_unreviewable","path":"","detail":"Binary file changes cannot be inspected by the text-only strict reviewer."}); break
    if compressed_lock_review:
        print(compressed_lock_review)
    lfs_pointer_prefix = "version https://git-lfs." + "github.com/spec/v1"
    if any(line.startswith("+" + lfs_pointer_prefix) for line in diff.stdout.splitlines()):
        findings.append({"rule":"lfs_pointer_unreviewable","path":"","detail":"Git LFS object changes require separate artifact review."})
    whitespace=git(root,"diff","--check","--no-ext-diff",*rev.split())
    if whitespace.stderr.strip(): raise StrictReviewError("Git whitespace verification failed to execute cleanly.")
    findings.extend(review_diff(diff.stdout,whitespace_errors=whitespace.stdout))
    return findings
def main()->int:
    event_path=os.environ.get("GITHUB_EVENT_PATH",""); event_name=os.environ.get("GITHUB_EVENT_NAME","")
    if not event_path: raise StrictReviewError("GITHUB_EVENT_PATH is required for strict review.")
    try: payload=json.loads(Path(event_path).read_text(encoding="utf-8"))
    except (OSError,UnicodeError,json.JSONDecodeError) as exc: raise StrictReviewError("GitHub event payload could not be read as valid UTF-8 JSON.") from exc
    findings=collect_review(Path.cwd(),event_name,payload)
    if findings:
        for f in findings[:100]: print("BLOCK {rule} {path}: {detail}".format(rule=f.get("rule","unknown"),path=f.get("path",""),detail=f.get("detail","Static review finding.")))
        print(f"Strict review blocked this change ({len(findings)} finding(s)).",file=sys.stderr); return 1
    print("Strict review passed: exact Git diff, changed-file bounds, and whitespace checks are clean."); return 0
if __name__=="__main__":
    try: raise SystemExit(main())
    except StrictReviewError as exc: print(f"Strict review failed closed: {exc}",file=sys.stderr); raise SystemExit(1)
