import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


class GuestServiceIdentityTests(unittest.TestCase):
    def test_systemd_service_uses_the_image_builders_pinned_numeric_identity(self):
        unit = (ROOT / "sandbox/firecracker_host/jarvis-guest.service").read_text(encoding="utf-8")
        builder = (ROOT / "sandbox/firecracker_host/build_guest_image.sh").read_text(encoding="utf-8")
        self.assertIn("JARVIS_UID=\"10001\"", builder)
        self.assertIn("JARVIS_GID=\"10001\"", builder)
        self.assertIn("User=10001", unit)
        self.assertIn("Group=10001", unit)
        self.assertNotIn("User=jarvis", unit)
        self.assertNotIn("Group=jarvis", unit)
        self.assertIn("guest_agent", unit)
        self.assertIn("ConditionPathIsMountPoint=/run/jarvis/credentials", unit)
        self.assertIn("/dev/vdd /run/jarvis/credentials ext4 ro,nosuid,nodev,noexec 0 2", builder)
        self.assertNotIn("guest_daemon", unit)


if __name__ == "__main__":
    unittest.main()
