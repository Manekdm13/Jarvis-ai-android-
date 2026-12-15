import unittest

from sandbox.firecracker_host.firecracker_api import FirecrackerAPI, FirecrackerAPIError


class FirecrackerVsockConfigurationTests(unittest.TestCase):
    def test_vsock_device_is_configured_before_instance_start(self):
        api = FirecrackerAPI("/tmp/firecracker-api.sock")
        calls = []
        api.request = lambda method, path, body=None: calls.append((method, path, body)) or {}
        api.configure_and_start(
            vcpu_count=2,
            memory_mib=512,
            boot_args="console=ttyS0 reboot=k panic=1",
            tap_name="tap-jarvis0",
            guest_cid=12345,
            vsock_uds_path="/vsock.sock",
        )
        paths = [item[1] for item in calls]
        self.assertLess(paths.index("/vsock"), paths.index("/actions"))
        self.assertEqual(
            {"guest_cid": 12345, "uds_path": "/vsock.sock"},
            calls[paths.index("/vsock")][2],
        )

    def test_invalid_guest_cid_is_rejected_before_api_calls(self):
        api = FirecrackerAPI("/tmp/firecracker-api.sock")
        calls = []
        api.request = lambda *args, **kwargs: calls.append((args, kwargs)) or {}
        with self.assertRaises(FirecrackerAPIError):
            api.configure_and_start(
                vcpu_count=2,
                memory_mib=512,
                boot_args="console=ttyS0",
                tap_name="tap-jarvis0",
                guest_cid=True,
            )
        self.assertEqual([], calls)

    def test_invalid_vsock_path_is_rejected(self):
        api = FirecrackerAPI("/tmp/firecracker-api.sock")
        api.request = lambda *args, **kwargs: {}
        with self.assertRaises(FirecrackerAPIError):
            api.configure_and_start(
                vcpu_count=2,
                memory_mib=512,
                boot_args="console=ttyS0",
                tap_name="tap-jarvis0",
                guest_cid=12345,
                vsock_uds_path="../vsock.sock",
            )


if __name__ == "__main__":
    unittest.main()
