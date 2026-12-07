"""Guard against test code leaking threads.

A full-suite run once left ~2000 polling threads alive (two per browser built by
a test and never stopped). Their stacks took the process to ~27 GB of virtual
size, and on a small CI runner ``pty.fork`` then failed with ENOMEM in the
terminal tests. Nothing about that was visible from the failing tests, so this
module checks the cause directly.
"""

from __future__ import annotations

import collections
import threading
import unittest

from tests.fake_pygame import install_fake_pygame

install_fake_pygame()

from tests.test_fx_touch_ui import _BrowserCase  # noqa: E402

#: Generous: a clean full run ends with a handful. A leak of one thread per
#: test case lands in the thousands.
MAX_LIVE_THREADS = 100


def _names() -> collections.Counter:
    return collections.Counter(t.name for t in threading.enumerate())


class BrowserCleansUpItsThreads(_BrowserCase):
    def test_a_built_browser_leaves_no_monitor_threads_after_cleanup(self) -> None:
        before = _names()

        class _Probe(_BrowserCase):
            def runTest(self) -> None:  # noqa: N802
                self._make_browser(fx_enabled=True)
                during = _names()
                for name in ("EngineStateMonitor", "LooperClockMonitor"):
                    assert during[name] == before[name] + 1, (name, during, before)

        result = unittest.TestResult()
        _Probe().run(result)
        self.assertTrue(result.wasSuccessful(), result.errors + result.failures)
        after = _names()
        for name in ("EngineStateMonitor", "LooperClockMonitor"):
            self.assertEqual(after[name], before[name], f"{name} thread left running")


class SmokeModuleCleansUpItsThreads(unittest.TestCase):
    """The smoke tests build their own browsers, outside ``_BrowserCase``."""

    def test_the_smoke_module_leaves_no_monitor_threads(self) -> None:
        before = _names()
        suite = unittest.defaultTestLoader.loadTestsFromName("tests.test_touch_browser_smoke")
        result = unittest.TestResult()
        suite.run(result)
        self.assertGreater(result.testsRun, 0)
        self.assertTrue(result.wasSuccessful(), result.errors + result.failures)
        after = _names()
        for name in ("EngineStateMonitor", "LooperClockMonitor"):
            self.assertEqual(after[name], before[name], f"{name} thread left running")


class WholeSuiteDoesNotLeakThreads(unittest.TestCase):
    """Runs last by file name, so it sees what every earlier module left."""

    def test_live_threads_stay_bounded(self) -> None:
        live = threading.active_count()
        self.assertLess(
            live,
            MAX_LIVE_THREADS,
            f"{live} threads alive; leaked by name: {_names().most_common(5)}",
        )


if __name__ == "__main__":
    unittest.main()
