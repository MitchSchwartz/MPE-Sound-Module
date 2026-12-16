"""Tests for Wi‑Fi manager helpers."""

from __future__ import annotations

import subprocess
import unittest
from unittest import mock

from patch_browser.wifi_manager import (
    _parse_wifi_list_line,
    connect_failure_needs_password,
    connection_has_usable_profile,
    forget_wifi,
    humanize_connect_error,
    scan_wifi,
)


class WifiManagerTests(unittest.TestCase):
    def test_parse_wifi_list_line_bssid_first(self) -> None:
        parsed = _parse_wifi_list_line(r"E0\:63\:DA\:EA\:B2\:6D:Potato 2.4:89:WPA2:")
        self.assertIsNotNone(parsed)
        bssid_raw, ssid, signal, security, in_use = parsed
        self.assertEqual(bssid_raw, r"E0\:63\:DA\:EA\:B2\:6D")
        self.assertEqual(ssid, "Potato 2.4")
        self.assertEqual(signal, "89")
        self.assertEqual(security, "WPA2")

    def test_humanize_wrong_password(self) -> None:
        msg = humanize_connect_error(
            "Error: Connection activation failed: Secrets were required, but not provided.",
            had_password=True,
        )
        self.assertEqual(msg, "Wrong password — check and try again")

    @mock.patch("patch_browser.wifi_manager.known_connection_names", return_value={"Cafe"})
    @mock.patch("patch_browser.wifi_manager._run_nmcli")
    def test_forget_wifi_deletes_profile(self, run_mock: mock.Mock, _known: mock.Mock) -> None:
        run_mock.return_value = mock.Mock(returncode=0, stdout="", stderr="")
        ok, message = forget_wifi("Cafe")
        self.assertTrue(ok)
        self.assertEqual(message, "Forgot Cafe")
        run_mock.assert_called_once()
        self.assertEqual(run_mock.call_args.args[0][:2], ["connection", "delete"])

    @mock.patch("patch_browser.wifi_manager.known_connection_names", return_value=set())
    def test_forget_wifi_requires_saved_profile(self, _known: mock.Mock) -> None:
        ok, message = forget_wifi("Cafe")
        self.assertFalse(ok)
        self.assertEqual(message, "Network not saved")

    def test_connect_failure_needs_password(self) -> None:
        self.assertTrue(
            connect_failure_needs_password("Wrong password — check and try again")
        )
        self.assertTrue(connect_failure_needs_password("Enter the network password"))
        self.assertFalse(
            connect_failure_needs_password(
                "Network not in range — go back, Refresh, and try again"
            )
        )

    def test_humanize_saved_profile_needs_password(self) -> None:
        msg = humanize_connect_error(
            "Error: Connection activation failed: Secrets were required, but not provided.",
            had_password=False,
        )
        self.assertEqual(msg, "Enter the network password")
        msg = humanize_connect_error(
            "Error: No network with SSID 'Cafe' found.",
            had_password=True,
        )
        self.assertEqual(msg, "Network not in range — go back, Refresh, and try again")

    @mock.patch("patch_browser.wifi_manager.known_connection_names", return_value={"Potato"})
    @mock.patch("patch_browser.wifi_manager._run_nmcli")
    def test_usable_saved_profile_requires_psk(self, run_mock: mock.Mock, _known: mock.Mock) -> None:
        run_mock.return_value = mock.Mock(returncode=0, stdout="\n", stderr="")
        self.assertFalse(connection_has_usable_profile("Potato", secured=True))
        run_mock.return_value = mock.Mock(returncode=0, stdout="goodpassword\n", stderr="")
        self.assertTrue(connection_has_usable_profile("Potato", secured=True))

    @mock.patch("patch_browser.wifi_manager.connection_has_usable_profile", return_value=True)
    @mock.patch("patch_browser.wifi_manager._run_nmcli")
    def test_scan_wifi_falls_back_to_sudo(self, run_mock: mock.Mock, _saved: mock.Mock) -> None:
        scan_stdout = (
            r"E0\:63\:DA\:EA\:B2\:6D:Potato 2.4:70:WPA2:*" + "\n"
            r"18\:E8\:29\:51\:70\:52:Potato 2.4:55:WPA2:" + "\n"
            r"AA\:BB\:CC\:DD\:EE\:FF:Cafe:40:WPA2:" + "\n"
        )

        def side_effect(args, *, timeout, use_sudo=False):
            if args[:2] == ["-t", "-f"] and "--rescan" in args:
                if use_sudo:
                    return mock.Mock(returncode=0, stdout=scan_stdout, stderr="")
                return mock.Mock(returncode=0, stdout=r"E0\:63\:DA\:EA\:B2\:6D:Potato 2.4:70:WPA2:*\n", stderr="")
            return mock.Mock(returncode=1, stdout="", stderr="fail")

        run_mock.side_effect = side_effect
        networks, error = scan_wifi()
        self.assertIsNone(error)
        self.assertEqual(len(networks), 2)
        ssids = {network.ssid for network in networks}
        self.assertEqual(ssids, {"Potato 2.4", "Cafe"})
        self.assertTrue(any(call.kwargs.get("use_sudo") for call in run_mock.call_args_list))

    @mock.patch("patch_browser.wifi_manager.connection_has_usable_profile", return_value=True)
    @mock.patch("patch_browser.wifi_manager._run_nmcli")
    def test_scan_wifi_parses_bssid_and_dedupes(self, run_mock: mock.Mock, _saved: mock.Mock) -> None:
        def side_effect(args, *, timeout, use_sudo=False):
            if args[:2] == ["-t", "-f"] and "--rescan" in args:
                return mock.Mock(
                    returncode=0,
                    stdout=(
                        r"E0\:63\:DA\:EA\:B2\:6D:Potato 2.4:70:WPA2:*" + "\n"
                        r"18\:E8\:29\:51\:70\:52:Potato 2.4:55:WPA2:" + "\n"
                        r"AA\:BB\:CC\:DD\:EE\:FF:DIRECT-9A-HP DeskJet 2800 series:40:WPA2:" + "\n"
                        "11:22:33:44:55:66:Cafe:40:WPA2:\n"
                    ),
                    stderr="",
                )
            return mock.Mock(returncode=1, stdout="", stderr="fail")

        run_mock.side_effect = side_effect
        networks, error = scan_wifi()
        self.assertIsNone(error)
        self.assertEqual(len(networks), 3)
        potato = next(n for n in networks if n.ssid == "Potato 2.4")
        self.assertTrue(potato.in_use)
        self.assertTrue(potato.saved)
        self.assertEqual(potato.signal, 70)
        self.assertEqual(potato.bssid, "E0:63:DA:EA:B2:6D")


if __name__ == "__main__":
    unittest.main()


class NmcliFailureTests(unittest.TestCase):
    """A hung or missing NetworkManager must never raise into the UI."""

    @mock.patch(
        "patch_browser.wifi_manager.subprocess.run",
        side_effect=subprocess.TimeoutExpired(cmd=["nmcli"], timeout=10.0),
    )
    def test_status_helpers_survive_timeout(self, _run: mock.Mock) -> None:
        from patch_browser import wifi_manager as wm

        self.assertEqual(wm.current_wifi_label(), "Unavailable")
        self.assertEqual(wm.wifi_settings_row_label(), "Wi‑Fi — unavailable")
        self.assertEqual(wm.known_connection_names(), set())
        self.assertIsNone(wm.resolve_bssid("Cafe"))
        networks, error = wm.scan_wifi()
        self.assertEqual(networks, [])
        self.assertTrue(error)
        ok, message = wm.connect_wifi("Cafe", "secret-pass")
        self.assertFalse(ok)
        self.assertTrue(message)

    @mock.patch("patch_browser.wifi_manager.subprocess.run", side_effect=FileNotFoundError("nmcli"))
    def test_status_helpers_survive_missing_binary(self, _run: mock.Mock) -> None:
        from patch_browser import wifi_manager as wm

        self.assertEqual(wm.current_wifi_label(), "Unavailable")
        self.assertEqual(wm.scan_wifi()[0], [])
