import base64
import json
import os
import subprocess
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from scripts import jarvis_trust_providers as trust


def signed(claims, private_key):
    payload = json.dumps(claims, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()
    with tempfile.TemporaryDirectory(prefix="jarvis-test-sign-") as temp:
        raw = Path(temp) / "payload"
        raw.write_bytes(payload)
        result = subprocess.run(
            ["/usr/bin/openssl", "pkeyutl", "-sign", "-rawin", "-inkey", str(private_key), "-in", str(raw)],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=True, timeout=5,
        )
    signature = base64.urlsafe_b64encode(result.stdout).decode().rstrip("=")
    encoded = base64.urlsafe_b64encode(payload).decode().rstrip("=")
    return encoded + "." + signature


class TrustProviderTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        root = Path(self.temp.name)
        self.path = root / "permission-grants.json"
        self.private = {}
        self.public = {}
        for name in ("sandbox", "owner", "permission"):
            private = root / (name + "-private.pem")
            public = root / (name + "-public.pem")
            subprocess.run(
                ["/usr/bin/openssl", "genpkey", "-algorithm", "ED25519", "-out", str(private)],
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=True, timeout=5,
            )
            subprocess.run(
                ["/usr/bin/openssl", "pkey", "-in", str(private), "-pubout", "-out", str(public)],
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=True, timeout=5,
            )
            private.chmod(0o600)
            public.chmod(0o644)
            self.private[name] = private
            self.public[name] = public
        self.keys = {
            "JARVIS_SANDBOX_ATTESTATION_PUBLIC_KEY_FILE": str(self.public["sandbox"]),
            "JARVIS_OWNER_APPROVAL_PUBLIC_KEY_FILE": str(self.public["owner"]),
            "JARVIS_OWNER_PERMISSION_GRANT_PUBLIC_KEY_FILE": str(self.public["permission"]),
            "JARVIS_OWNER_SUBJECT": "owner:primary",
            "JARVIS_OWNER_PERMISSION_GRANTS_FILE": str(self.path),
        }
        self.env = patch.dict(os.environ, self.keys, clear=False)
        self.env.start()
        self.now = int(time.time())
        self.verifiers = trust.build_trust_verifiers(now_provider=lambda: self.now)

    def tearDown(self):
        self.env.stop()
        self.temp.cleanup()

    def claims(self, issuer, audience, **extra):
        return {
            "iss": issuer, "aud": audience, "sub": "owner:primary",
            "iat": self.now - 1, "exp": self.now + 120,
            "jti": "token-id-0001", **extra,
        }

    def test_valid_ed25519_sandbox_attestation_is_accepted(self):
        claims = self.claims(
            "jarvis-firecracker-host", "jarvis-capability-validation",
            result="passed", artifact_sha256="a" * 64, checks=["unit", "integration"],
        )
        token = signed(claims, self.private["sandbox"])
        attestation = {
            "signed_token": token, "result": "passed",
            "artifact_sha256": "a" * 64, "checks": ["unit", "integration"],
        }
        self.assertTrue(self.verifiers[0](attestation))

    def test_attestation_payload_cannot_be_changed_after_signing(self):
        claims = self.claims(
            "jarvis-firecracker-host", "jarvis-capability-validation",
            result="passed", artifact_sha256="a" * 64, checks=["unit"],
        )
        token = signed(claims, self.private["sandbox"])
        self.assertFalse(self.verifiers[0]({
            "signed_token": token, "result": "passed",
            "artifact_sha256": "b" * 64, "checks": ["unit"],
        }))

    def test_owner_approval_is_bound_to_exact_candidate_and_owner(self):
        record = {
            "name": "voice-capability", "artifact_sha256": "d" * 64,
            "required_scopes": ["jarvis:internal"],
        }
        claims = self.claims(
            "jarvis-owner-approval", "jarvis-capability-promotion",
            capability_name=record["name"], artifact_sha256=record["artifact_sha256"],
            required_scopes=record["required_scopes"], decision="approve",
        )
        token = signed(claims, self.private["owner"])
        self.assertTrue(self.verifiers[1](token, record))
        record["artifact_sha256"] = "e" * 64
        self.assertFalse(self.verifiers[1](token, record))

    def test_direct_owner_permission_grant_requires_signed_bundle_and_private_file(self):
        claims = self.claims(
            "jarvis-owner-permission-grant", "jarvis-capability-activation",
            scope="jarvis:internal", decision="grant",
        )
        token = signed(claims, self.private["permission"])
        self.path.write_text(json.dumps([token]), encoding="utf-8")
        self.path.chmod(0o600)
        self.assertTrue(self.verifiers[2]("jarvis:internal", ["jarvis:internal"]))
        self.assertFalse(self.verifiers[2]("account:write", ["jarvis:internal"]))

    def test_expired_token_is_rejected(self):
        claims = self.claims(
            "jarvis-firecracker-host", "jarvis-capability-validation",
            result="passed", artifact_sha256="a" * 64, checks=["unit"],
        )
        claims["exp"] = self.now - 1
        token = signed(claims, self.private["sandbox"])
        self.assertFalse(self.verifiers[0]({
            "signed_token": token, "result": "passed",
            "artifact_sha256": "a" * 64, "checks": ["unit"],
        }))

    def test_missing_public_key_fails_closed(self):
        with patch.dict(os.environ, {"JARVIS_OWNER_APPROVAL_PUBLIC_KEY_FILE": ""}):
            with self.assertRaises(trust.TrustProviderError):
                trust.build_trust_verifiers()

    def test_authorities_must_not_share_public_key_material(self):
        with patch.dict(os.environ, {
            "JARVIS_OWNER_APPROVAL_PUBLIC_KEY_FILE": str(self.public["sandbox"]),
        }):
            with self.assertRaisesRegex(trust.TrustProviderError, "distinct public keys"):
                trust.build_trust_verifiers()

    def test_group_or_world_writable_public_key_is_rejected(self):
        self.public["owner"].chmod(0o666)
        with self.assertRaisesRegex(trust.TrustProviderError, "unsafe ownership"):
            trust.build_trust_verifiers()


if __name__ == "__main__":
    unittest.main()
