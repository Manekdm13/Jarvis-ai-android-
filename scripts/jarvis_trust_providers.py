"""Production trust adapters for JARVIS capability lifecycle.

Trust is established by HMAC-SHA256 evidence from independently controlled
attestation and owner authorities. Permission grants are issued directly by the
authenticated owner authority; there is no permission-broker service. This module
verifies evidence only; it never issues tokens, grants permissions, or runs code.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import re
import stat
import time
from pathlib import Path
from typing import Any


class TrustProviderError(RuntimeError):
    pass


def _canonical(value: Any) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def _secret(name: str) -> bytes:
    value = os.environ.get(name, "")
    if len(value) < 32:
        raise TrustProviderError(f"Required trust secret {name} is not configured with at least 32 characters.")
    return value.encode("utf-8")


def _decode_token(token: str) -> tuple[dict, str]:
    if not isinstance(token, str) or len(token) > 16_384:
        raise TrustProviderError("Signed trust token is malformed.")
    parts = token.split(".")
    if len(parts) != 2:
        raise TrustProviderError("Signed trust token must contain payload and signature.")
    try:
        raw = base64.urlsafe_b64decode(parts[0] + "=" * (-len(parts[0]) % 4))
        claims = json.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeError, json.JSONDecodeError) as exc:
        raise TrustProviderError("Signed trust token payload is invalid.") from exc
    if not isinstance(claims, dict) or _canonical(claims) != raw:
        raise TrustProviderError("Signed trust token payload is not canonical.")
    if not re.fullmatch(r"[0-9a-f]{64}", parts[1]):
        raise TrustProviderError("Signed trust token signature is malformed.")
    return claims, parts[1]


def _verify(token: str, *, secret_name: str, issuer: str, audience: str,
            subject: str | None = None, now: int | None = None) -> dict:
    claims, signature = _decode_token(token)
    expected = hmac.new(_secret(secret_name), _canonical(claims), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected, signature):
        raise TrustProviderError("Signed trust token signature verification failed.")
    current = int(time.time()) if now is None else now
    issued, expires = claims.get("iat"), claims.get("exp")
    if claims.get("iss") != issuer or claims.get("aud") != audience:
        raise TrustProviderError("Signed trust token issuer or audience is invalid.")
    if not isinstance(issued, int) or not isinstance(expires, int):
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
    if path.is_symlink() or not path.is_file():
        raise TrustProviderError("Permission-grant bundle must be a regular non-symlink file.")
    info = path.stat()
    if info.st_mode & (stat.S_IRWXG | stat.S_IRWXO):
        raise TrustProviderError("Permission-grant bundle permissions must be owner-only.")
    if info.st_size > 64 * 1024:
        raise TrustProviderError("Permission-grant bundle exceeds its size limit.")
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise TrustProviderError("Permission-grant bundle is unreadable.") from exc
    if not isinstance(payload, list) or len(payload) > 64 or any(not isinstance(item, str) for item in payload):
        raise TrustProviderError("Permission-grant bundle must be a bounded list of signed tokens.")
    return payload


def build_trust_verifiers(*, now_provider=None):
    """Return independent verifier callbacks for CapabilityGrowthEngine.

    Required runtime configuration:
      JARVIS_SANDBOX_ATTESTATION_HMAC_KEY
      JARVIS_OWNER_APPROVAL_HMAC_KEY
      JARVIS_OWNER_PERMISSION_GRANT_HMAC_KEY
      JARVIS_OWNER_SUBJECT
      JARVIS_PERMISSION_GRANTS_FILE

    The three keys must be distinct and held by separate trusted authorities.
    """
    now_provider = now_provider or (lambda: int(time.time()))
    owner_subject = os.environ.get("JARVIS_OWNER_SUBJECT", "")
    if not owner_subject or len(owner_subject) > 128:
        raise TrustProviderError("Authenticated owner subject is not configured.")
    # Validate all independent authorities at startup. A partially configured
    # trust plane is treated as unavailable rather than failing later mid-cycle.
    secret_names = (
        "JARVIS_SANDBOX_ATTESTATION_HMAC_KEY",
        "JARVIS_OWNER_APPROVAL_HMAC_KEY",
        "JARVIS_OWNER_PERMISSION_GRANT_HMAC_KEY",
    )
    configured_secrets = [_secret(secret_name) for secret_name in secret_names]
    # Separate environment-variable names do not establish independent trust.
    # Refuse startup if two authorities share the same key material.
    if len(set(configured_secrets)) != len(configured_secrets):
        raise TrustProviderError("Sandbox, owner-approval, and permission authorities must use distinct key material.")

    def verify_attestation(attestation: dict) -> bool:
        try:
            token = attestation.get("signed_token") if isinstance(attestation, dict) else None
            claims = _verify(
                token, secret_name="JARVIS_SANDBOX_ATTESTATION_HMAC_KEY",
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
        claims = _verify(
            reference, secret_name="JARVIS_OWNER_APPROVAL_HMAC_KEY",
            issuer="jarvis-owner-approval", audience="jarvis-capability-promotion",
            subject=owner_subject, now=now_provider(),
        )
        return (
            claims.get("capability_name") == record.get("name")
            and claims.get("artifact_sha256") == record.get("artifact_sha256")
            and claims.get("required_scopes") == record.get("required_scopes")
            and claims.get("decision") == "approve"
        )

    def verify_permission(scope: str, granted_scopes: list[str]) -> bool:
        for token in _permission_tokens():
            try:
                claims = _verify(
                    token, secret_name="JARVIS_OWNER_PERMISSION_GRANT_HMAC_KEY",
                    issuer="jarvis-owner-permission-grant", audience="jarvis-capability-activation",
                    subject=owner_subject, now=now_provider(),
                )
            except TrustProviderError:
                continue
            if claims.get("scope") == scope and scope in granted_scopes and claims.get("decision") == "grant":
                return True
        return False

    return verify_attestation, verify_approval, verify_permission
