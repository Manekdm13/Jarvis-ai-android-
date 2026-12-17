import base64
import hashlib
import hmac
import json
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from scripts import jarvis_trust_providers as trust


def signed(claims, key):
    payload = json.dumps(claims, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()
    encoded = base64.urlsafe_b64encode(payload).decode().rstrip("=")
    signature = hmac.new(key.encode(), payload, hashlib.sha256).hexdigest()
    return encoded + "." + signature


class TrustProviderTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.path = Path(self.temp.name) / "permission-grants.json"
        self.keys = {
            "JARVIS_SANDBOX_ATTESTATION_HMAC_KEY": "sandbox-secret-" + "a" * 40,
            "JARVIS_OWNER_APPROVAL_HMAC_KEY": "owner-secret-" + "b" * 40,
            "JARVIS_OWNER_PERMISSION_GRANT_HMAC_KEY": "permission-secret-" + "c" * 40,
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

    def test_valid_signed_sandbox_attestation_is_accepted(self):
        claims = self.claims(
            "jarvis-firecracker-host", "jarvis-capability-validation",
            result="passed", artifact_sha256="a" * 64, checks=["unit", "integration"],
        )
        token = signed(claims, self.keys["JARVIS_SANDBOX_ATTESTATION_HMAC_KEY"])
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
        token = signed(claims, self.keys["JARVIS_SANDBOX_ATTESTATION_HMAC_KEY"])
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
        token = signed(claims, self.keys["JARVIS_OWNER_APPROVAL_HMAC_KEY"])
        self.assertTrue(self.verifiers[1](token, record))
        record["artifact_sha256"] = "e" * 64
        self.assertFalse(self.verifiers[1](token, record))

    def test_direct_owner_permission_grant_requires_signed_bundle_and_private_file(self):
        claims = self.claims(
            "jarvis-owner-permission-grant", "jarvis-capability-activation",
            scope="jarvis:internal", decision="grant",
        )
        token = signed(claims, self.keys["JARVIS_OWNER_PERMISSION_GRANT_HMAC_KEY"])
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
        token = signed(claims, self.keys["JARVIS_SANDBOX_ATTESTATION_HMAC_KEY"])
        self.assertFalse(self.verifiers[0]({
            "signed_token": token, "result": "passed",
            "artifact_sha256": "a" * 64, "checks": ["unit"],
        }))

    def test_missing_secrets_fail_closed(self):
        with patch.dict(os.environ, {"JARVIS_OWNER_APPROVAL_HMAC_KEY": ""}):
            with self.assertRaises(trust.TrustProviderError):
                trust.build_trust_verifiers()

    def test_authorities_must_not_share_key_material(self):
        with patch.dict(os.environ, {
            "JARVIS_OWNER_APPROVAL_HMAC_KEY": self.keys["JARVIS_SANDBOX_ATTESTATION_HMAC_KEY"],
        }):
            with self.assertRaisesRegex(trust.TrustProviderError, "distinct key material"):
                trust.build_trust_verifiers()


if __name__ == "__main__":
    unittest.main()
