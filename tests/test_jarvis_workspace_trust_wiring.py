import importlib.util
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

MODULE_PATH = Path(__file__).resolve().parents[1] / "scripts" / "jarvis_self_improvement_workspace.py"
SPEC = importlib.util.spec_from_file_location("jarvis_workspace_trust_wiring", MODULE_PATH)
workspace = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(workspace)


class CapabilityTrustWiringTests(unittest.TestCase):
    def test_configured_independent_verifiers_are_wired_into_growth_engine(self):
        callbacks = (lambda _value: True, lambda _ref, _record: True,
                     lambda _scope, _granted: True)
        captured = {}

        class FakeEngine:
            def __init__(self, root, **kwargs):
                captured["root"] = root
                captured.update(kwargs)

        with patch.object(workspace._TRUST, "build_trust_verifiers", return_value=callbacks), \
             patch.object(workspace._GROWTH, "CapabilityGrowthEngine", FakeEngine):
            engine, status = workspace._build_capability_growth_engine()

        self.assertIsInstance(engine, FakeEngine)
        self.assertEqual("configured", status)
        self.assertIs(captured["attestation_verifier"], callbacks[0])
        self.assertIs(captured["approval_verifier"], callbacks[1])
        self.assertIs(captured["permission_verifier"], callbacks[2])

    def test_missing_trust_authority_keeps_promotion_fail_closed(self):
        captured = {}

        class FakeEngine:
            def __init__(self, root, **kwargs):
                captured.update(kwargs)

        with patch.object(workspace._TRUST, "build_trust_verifiers",
                          side_effect=workspace._TRUST.TrustProviderError(
                              "Required trust secret is not configured.")), \
             patch.object(workspace._GROWTH, "CapabilityGrowthEngine", FakeEngine):
            engine, status = workspace._build_capability_growth_engine()

        self.assertIsInstance(engine, FakeEngine)
        self.assertTrue(status.startswith("unavailable:"))
        self.assertFalse(captured["attestation_verifier"]({}))
        self.assertFalse(captured["approval_verifier"]("owner-ref", {}))
        self.assertFalse(captured["permission_verifier"]("browser:read", ["browser:read"]))

    def test_trust_configuration_failure_is_reported_without_disabling_engine_creation(self):
        class FakeEngine:
            def __init__(self, root, **kwargs):
                self.verifiers = kwargs

        with patch.object(workspace._TRUST, "build_trust_verifiers",
                          side_effect=workspace._TRUST.TrustProviderError("not configured")), \
             patch.object(workspace._GROWTH, "CapabilityGrowthEngine", FakeEngine):
            engine, status = workspace._build_capability_growth_engine()

        self.assertIsNotNone(engine)
        self.assertIn("not configured", status)
        self.assertTrue(all(callable(value) for value in engine.verifiers.values()))


if __name__ == "__main__":
    unittest.main()
