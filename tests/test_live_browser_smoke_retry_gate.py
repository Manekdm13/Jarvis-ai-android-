from pathlib import Path
import unittest


ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = ROOT / ".github" / "workflows" / "android.yml"


class LiveBrowserSmokeRetryGateTests(unittest.TestCase):
    def test_browser_smoke_retries_only_bounded_transient_failures(self):
        source = WORKFLOW.read_text(encoding="utf-8")
        start = source.index("live-browser-run:")
        end = source.index("\n  signed-installable-apk:", start)
        block = source[start:end]
        self.assertIn("for attempt in 1 2 3; do", block)
        self.assertIn("000|429|502|503|504)", block)
        self.assertIn("exhausted three attempts", block)
        self.assertIn("non-retryable HTTP", block)
        self.assertIn("Tokenless Cloudflare Browser Run did not meet the read-only success contract.", block)
        self.assertNotIn("continue-on-error: true", block)
        self.assertNotIn("if: always()", block)


if __name__ == "__main__":
    unittest.main()
