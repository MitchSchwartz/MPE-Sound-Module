"""The Settings Wi‑Fi row must not run nmcli on the frame loop."""

from __future__ import annotations

import subprocess
import threading
import time
import unittest
from unittest import mock

from tests.fake_pygame import install_fake_pygame

install_fake_pygame()

from patch_browser.touch_browser_wifi_modal import TouchBrowserWifiModalMixin  # noqa: E402
from patch_browser.touch_ui_enums import Screen  # noqa: E402


class _Host(TouchBrowserWifiModalMixin):
    def __init__(self) -> None:
        self.screen_state = Screen.SETTINGS
        self.relayouts = 0

    def _layout_settings_content(self) -> None:
        self.relayouts += 1


def _drain(host: _Host, want: str, timeout: float = 2.0) -> None:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        host._poll_wifi_label()
        if getattr(host, "_wifi_label_cache", None) == want:
            return
        time.sleep(0.01)


class WifiLabelAsyncTests(unittest.TestCase):
    def test_frame_loop_read_never_calls_subprocess(self) -> None:
        host = _Host()
        main = threading.current_thread()
        callers: list[threading.Thread] = []

        def fake(*_a, **_k):
            callers.append(threading.current_thread())
            time.sleep(0.05)
            return subprocess.CompletedProcess([], 0, "yes:Cafe\n", "")

        with mock.patch("patch_browser.wifi_manager.subprocess.run", side_effect=fake):
            for _ in range(50):
                host.wifi_settings_row_label()
                host._poll_wifi_work()
            _drain(host, "Wi‑Fi — Cafe")
        self.assertEqual(host._wifi_label_cache, "Wi‑Fi — Cafe")
        self.assertTrue(callers)
        self.assertNotIn(main, callers)

    def test_label_read_returns_immediately_while_nmcli_hangs(self) -> None:
        host = _Host()

        def slow(*_a, **_k):
            time.sleep(0.5)
            raise subprocess.TimeoutExpired(cmd=["nmcli"], timeout=10.0)

        with mock.patch("patch_browser.wifi_manager.subprocess.run", side_effect=slow):
            start = time.monotonic()
            host.wifi_settings_row_label()
            self.assertLess(time.monotonic() - start, 0.2)
            _drain(host, "Wi‑Fi — unavailable")
        self.assertEqual(host._wifi_label_cache, "Wi‑Fi — unavailable")
        self.assertEqual(host.relayouts, 1)

    def test_timeout_does_not_raise_and_one_refresh_in_flight(self) -> None:
        host = _Host()
        calls = []

        def fake(*_a, **_k):
            calls.append(1)
            raise subprocess.TimeoutExpired(cmd=["nmcli"], timeout=10.0)

        with mock.patch("patch_browser.wifi_manager.subprocess.run", side_effect=fake):
            for _ in range(20):
                host.wifi_settings_row_label()
            _drain(host, "Wi‑Fi — unavailable")
            # Fresh cache: further reads start no new refresh.
            for _ in range(20):
                host.wifi_settings_row_label()
            time.sleep(0.1)
        self.assertEqual(len(calls), 1)

    def test_worker_exception_falls_back(self) -> None:
        host = _Host()
        with mock.patch(
            "patch_browser.touch_browser_wifi_modal.wifi_settings_row_label",
            side_effect=RuntimeError("boom"),
        ):
            host.wifi_settings_row_label()
            _drain(host, "Wi‑Fi — unavailable")
        self.assertEqual(host._wifi_label_cache, "Wi‑Fi — unavailable")


if __name__ == "__main__":
    unittest.main()
