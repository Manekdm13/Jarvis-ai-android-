"""Asymmetric trust adapters for JARVIS capability lifecycle.

JARVIS stores only pinned Ed25519 public keys. Private signing keys remain with
independent sandbox, owner-approval, and permission authorities. This module
verifies evidence only; it never issues tokens, grants permissions, or runs code.
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import stat
import subprocess
import tempfile
import time
from pathlib import Path
from typing import Any


class TrustProviderError(RuntimeError):
    pass


def _canonical(value: Any) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False,
                      allow_nan=False).encode("utf-8")


def _verify_directory_chain(directory: Path, *, allowed_leaf_uid: int = 0) -> None:
    """Reject symlinked or attacker-writable ancestors of trust material.

    Root-owned sticky directories such as /tmp are permitted because the sticky
    bit prevents unprivileged users from replacing another owner's directory
    entry. The actual trust directory and all non-sticky ancestors remain root
    owned and non-writable by group/other.
    """
    current = directory
    leaf = True
    while True:
        info = current.stat(follow_symlinks=False)
        if not stat.S_ISDIR(info.st_mode) or stat.S_ISLNK(info.st_mode):
            raise TrustProviderError("Trust material directory chain contains a non-directory or symlink.")
        expected_uid = allowed_leaf_uid if leaf else 0
        mode = stat.S_IMODE(info.st_mode)
        sticky_root = info.st_uid == 0 and bool(info.st_mode & stat.S_ISVTX)
        if info.st_uid != expected_uid:
            raise TrustProviderError("Trust material directory chain has an untrusted owner.")
        if mode & (stat.S_IWGRP | stat.S_IWOTH) and not sticky_root:
            raise TrustProviderError("Trust material directory chain is writable by an untrusted user.")
        if current == current.parent:
            break
        current = current.parent
        leaf = False


def _trusted_public_key(name: str) -> tuple[Path, str]:
    configured = os.environ.get(name, "")
    if not configured:
        raise TrustProviderError(f"Required pinned public key file {name} is not configured.")
    path = Path(configured).expanduser()
    if not path.is_absolute():
        raise TrustProviderError(f"Pinned public key {name} must be an absolute regular non-symlink file.")
    try:
        if path.is_symlink() or not path.is_file():
            raise TrustProviderError(f"Pinned public key {name} must be an absolute regular non-symlink file.")
        parent_info = path.parent.stat(follow_symlinks=False)
        info = path.stat(follow_symlinks=False)
        material = path.read_bytes()
        resolved_parent = path.parent.resolve(strict=True)
        _verify_directory_chain(path.parent)
    except TrustProviderError:
        raise
    except (OSError, RuntimeError) as exc:
        raise TrustProviderError(f"Pinned public key {name} or its parent is unreadable or unsafe.") from exc
    if (path.parent.is_symlink() or resolved_parent != path.parent
            or not stat.S_ISDIR(parent_info.st_mode)
            or parent_info.st_uid != 0 or parent_info.st_mode & (stat.S_IWGRP | stat.S_IWOTH)
            or not stat.S_ISREG(info.st_mode) or info.st_uid != 0
            or info.st_mode & (stat.S_IWUSR | stat.S_IWGRP | stat.S_IWOTH)
            or not 1 <= len(material) <= 16_384
            or not material.lstrip().startswith(b"-----BEGIN PUBLIC KEY-----")):
        raise TrustProviderError(f"Pinned public key {name} must be root-owned, read-only, and stored in a protected directory.")
    return path, hashlib.sha256(material).hexdigest()


def _decode_token(token: str) -> tuple[dict, bytes, bytes]:
    if not isinstance(token, str) or len(token) > 16_384:
        raise TrustProviderError("Signed trust token is malformed.")
    parts = token.split(".")
    if len(parts) != 2 or any(not re.fullmatch(r"[A-Za-z0-9_-]+", part) for part in parts):
        raise TrustProviderError("Signed trust token must contain canonical base64url payload and signature.")
    try:
        raw = base64.urlsafe_b64decode(parts[0] + "=" * (-len(parts[0]) % 4))
        signature = base64.urlsafe_b64decode(parts[1] + "=" * (-len(parts[1]) % 4))
        claims = json.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeError, json.JSONDecodeError) as exc:
        raise TrustProviderError("Signed trust token payload or signature is invalid.") from exc
    try:
        canonical_claims = _canonical(claims)
    except (TypeError, ValueError) as exc:
        raise TrustProviderError("Signed trust token claims are not canonical JSON.") from exc
    if (base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=") != parts[0]
            or base64.urlsafe_b64encode(signature).decode("ascii").rstrip("=") != parts[1]
            or len(signature) != 64 or not isinstance(claims, dict) or canonical_claims != raw):
        raise TrustProviderError("Signed trust token is non-canonical or not an Ed25519 signature.")
    return claims, raw, signature


def _verify_signature(payload: bytes, signature: bytes, public_key: Path) -> None:
    openssl = Path("/usr/bin/openssl")
    try:
        openssl_info = openssl.stat(follow_symlinks=False)
        if (not openssl.is_file() or openssl.is_symlink()
                or openssl_info.st_uid != 0
                or openssl_info.st_mode & (stat.S_IWGRP | stat.S_IWOTH)):
            raise TrustProviderError("Root-owned pinned OpenSSL verifier is unavailable or writable by untrusted users.")
    except TrustProviderError:
        raise
    except OSError as exc:
        raise TrustProviderError("Root-owned pinned OpenSSL verifier cannot be inspected.") from exc
    try:
        with tempfile.TemporaryDirectory(prefix="jarvis-trust-verify-") as temp:
            root = Path(temp)
            os.chmod(root, 0o700)
            payload_path = root / "payload"
            signature_path = root / "signature"
            payload_path.write_bytes(payload)
            signature_path.write_bytes(signature)
            os.chmod(payload_path, 0o600)
            os.chmod(signature_path, 0o600)
            result = subprocess.run(
                [str(openssl), "pkeyutl", "-verify", "-pubin", "-inkey", str(public_key),
                 "-rawin", "-in", str(payload_path), "-sigfile", str(signature_path)],
                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                timeout=5, check=False,
                env={"PATH": "/usr/bin:/bin", "LANG": "C", "LC_ALL": "C"},
            )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise TrustProviderError("Ed25519 signature verifier could not complete.") from exc
    if result.returncode != 0:
        raise TrustProviderError("Signed trust token signature verification failed.")


def _verify(token: str, *, public_key: Path, issuer: str, audience: str,
            subject: str | None = None, now: int | None = None) -> dict:
    claims, raw, signature = _decode_token(token)
    _verify_signature(raw, signature, public_key)
    current = int(time.time()) if now is None else now
    issued, expires = claims.get("iat"), claims.get("exp")
    if claims.get("iss") != issuer or claims.get("aud") != audience:
        raise TrustProviderError("Signed trust token issuer or audience is invalid.")
    if (isinstance(issued, bool) or not isinstance(issued, int)
            or isinstance(expires, bool) or not isinstance(expires, int)):
        raise TrustProviderError("Signed trust token timestamps are invalid.")
    if issued > current + 30 or expires <= current or expires <= issued or expires - issued > 600:
        raise TrustProviderError("Signed trust token is expired or outside its ten-minute lifetime.")
    if not isinstance(claims.get("jti"), str) or not re.fullmatch(r"[A-Za-z0-9._:-]{8,128}", claims["jti"]):
        raise TrustProviderError("Signed trust token ID is invalid.")
    if subject is not None and claims.get("sub") != subject:
        raise TrustProviderError("Signed trust token subject is not the authenticated owner.")
    return claims


def _permission_tokens() -> list[str]:
    configured = os.environ.get("JARVIS_OWNER_PERMISSION_GRANTS_FILE", "")
    if not configured:
        raise TrustProviderError("Trusted permission-grant bundle is not configured.")
    path = Path(configured).expanduser()
    if not path.is_absolute():
        raise TrustProviderError("Permission-grant bundle must be an absolute regular non-symlink file.")
    try:
        if path.is_symlink() or not path.is_file():
            raise TrustProviderError("Permission-grant bundle must be an absolute regular non-symlink file.")
        parent_info = path.parent.stat(follow_symlinks=False)
        info = path.stat(follow_symlinks=False)
        payload = json.loads(path.read_text(encoding="utf-8"))
        resolved_parent = path.parent.resolve(strict=True)
        _verify_directory_chain(path.parent, allowed_leaf_uid=os.geteuid())
    except TrustProviderError:
        raise
    except (OSError, RuntimeError, json.JSONDecodeError) as exc:
        raise TrustProviderError("Permission-grant bundle or its parent is unreadable or unsafe.") from exc
    if (path.parent.is_symlink() or resolved_parent != path.parent or not stat.S_ISDIR(parent_info.st_mode)
            or parent_info.st_uid not in (0, os.geteuid())
            or parent_info.st_mode & (stat.S_IWGRP | stat.S_IWOTH)
            or info.st_uid not in (0, os.geteuid()) or not stat.S_ISREG(info.st_mode)
            or info.st_mode & (stat.S_IRWXG | stat.S_IRWXO)
            or info.st_size > 64 * 1024):
        raise TrustProviderError("Permission-grant bundle ownership, mode, or size is unsafe.")
    if not isinstance(payload, list) or len(payload) > 64 or any(not isinstance(item, str) for item in payload):
        raise TrustProviderError("Permission-grant bundle must be a bounded list of signed tokens.")
    return payload


def build_trust_verifiers(*, now_provider=None):
    """Return public-key-only verifiers for CapabilityGrowthEngine.

    Required runtime configuration:
      JARVIS_SANDBOX_ATTESTATION_PUBLIC_KEY_FILE
      JARVIS_OWNER_APPROVAL_PUBLIC_KEY_FILE
      JARVIS_OWNER_PERMISSION_GRANT_PUBLIC_KEY_FILE
      JARVIS_OWNER_SUBJECT
      JARVIS_OWNER_PERMISSION_GRANTS_FILE

    Each private Ed25519 signing key must remain with its separate authority.
    JARVIS receives only the three integrity-protected public keys.
    """
    now_provider = now_provider or (lambda: int(time.time()))
    owner_subject = os.environ.get("JARVIS_OWNER_SUBJECT", "")
    if not owner_subject or len(owner_subject) > 128:
        raise TrustProviderError("Authenticated owner subject is not configured.")
    key_names = (
        "JARVIS_SANDBOX_ATTESTATION_PUBLIC_KEY_FILE",
        "JARVIS_OWNER_APPROVAL_PUBLIC_KEY_FILE",
        "JARVIS_OWNER_PERMISSION_GRANT_PUBLIC_KEY_FILE",
    )
    keys = [_trusted_public_key(name) for name in key_names]
    if len({fingerprint for _path, fingerprint in keys}) != len(keys):
        raise TrustProviderError("Sandbox, owner-approval, and permission authorities must use distinct public keys.")
    attestation_key, approval_key, permission_key = (item[0] for item in keys)

    def verify_attestation(attestation: dict) -> bool:
        try:
            token = attestation.get("signed_token") if isinstance(attestation, dict) else None
            claims = _verify(
                token, public_key=attestation_key,
                issuer="jarvis-firecracker-host", audience="jarvis-capability-validation",
                now=now_provider(),
            )
            return (
                claims.get("result") == "passed"
                and claims.get("artifact_sha256") == attestation.get("artifact_sha256")
                and claims.get("checks") == attestation.get("checks")
                and attestation.get("result") == "passed"
            )
        except TrustProviderError:
            return False

    def verify_approval(reference: str, record: dict) -> bool:
        try:
            claims = _verify(
                reference, public_key=approval_key,
                issuer="jarvis-owner-approval", audience="jarvis-capability-promotion",
                subject=owner_subject, now=now_provider(),
            )
        except TrustProviderError:
            return False
        return (
            claims.get("capability_name") == record.get("name")
            and claims.get("artifact_sha256") == record.get("artifact_sha256")
            and claims.get("required_scopes") == record.get("required_scopes")
            and claims.get("decision") == "approve"
        )

    def verify_permission(scope: str, granted_scopes: list[str]) -> bool:
        try:
            tokens = _permission_tokens()
        except TrustProviderError:
            return False
        for token in tokens:
            try:
                claims = _verify(
                    token, public_key=permission_key,
                    issuer="jarvis-owner-permission-grant", audience="jarvis-capability-activation",
                    subject=owner_subject, now=now_provider(),
                )
            except TrustProviderError:
                continue
            if claims.get("scope") == scope and scope in granted_scopes and claims.get("decision") == "grant":
                return True
        return False

    return verify_attestation, verify_approval, verify_permission
