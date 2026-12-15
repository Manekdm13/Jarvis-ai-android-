import unittest

from sandbox.firecracker_host.firecracker_api import FirecrackerAPI, FirecrackerAPIError


class RecordingAPI(FirecrackerAPI):
    def __init__(self):
        self.calls = []

    def request(self, method, path, body=None):
        self.calls.append((method, path, body))
        return {}


class FirecrackerVsockAPIConfigTests(unittest.TestCase):
    def test_vsock_is_configured_before_instance_start(self):
        api = RecordingAPI()
        api.configure_and_start(
            vcpu_count=1,
            memory_mib=256,
            boot_args="console=ttyS0",
            tap_name="tap-test",
            vsock_path="/vsock.sock",
            guest_cid=3,
        )
        paths = [call[1] for call in api.calls]
        self.assertLess(paths.index("/vsock"), paths.index("/actions"))
        self.assertEqual(api.calls[paths.index("/vsock")][2], {
            "guest_cid": 3,
            "uds_path": "/vsock.sock",
        })

    def test_rejects_invalid_guest_cid_before_api_calls(self):
        api = RecordingAPI()
        with self.assertRaises(FirecrackerAPIError):
            api.configure_and_start(
                vcpu_count=1,
                memory_mib=256,
                boot_args="console=ttyS0",
                tap_name="tap-test",
                guest_cid=True,
            )
        self.assertEqual(api.calls, [])

    def test_rejects_parent_path_in_vsock_socket(self):
        api = RecordingAPI()
        with self.assertRaises(FirecrackerAPIError):
            api.configure_and_start(
                vcpu_count=1,
                memory_mib=256,
                boot_args="console=ttyS0",
                tap_name="tap-test",
                vsock_path="/tmp/../vsock.sock",
            )
        self.assertEqual(api.calls, [])


if __name__ == "__main__":
    unittest.main()
