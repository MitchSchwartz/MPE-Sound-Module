"""Owner rule: build this as if we're going to have other plugins.

A fake third engine is a provider class and one line in the registry. With no
other edit it gets a tab in the top bar, its own navigator session, its own
right panel, and a Settings row; a tap on its rows and its switch work.
"""

from __future__ import annotations

import re
import threading
import unittest
from pathlib import Path
from unittest import mock

from tests.fake_pygame import install_fake_pygame

install_fake_pygame()

from patch_browser import engine_registry  # noqa: E402
from patch_browser import engine_slots as es  # noqa: E402
from patch_browser.engine_provider import Activation, SettingsToggle, ToggleResult  # noqa: E402
from patch_browser.fx_policy import FxPolicy  # noqa: E402
from patch_browser.mixer_controls import MixerControlSpec, VolumeControl  # noqa: E402
from patch_browser.nav_session import NavSession  # noqa: E402
from patch_browser.touch_ui_enums import LeftNavMode  # noqa: E402
from tests.test_engine_provider import ProviderCase  # noqa: E402

REPO = Path(__file__).resolve().parents[1]

ITEMS = [
    {"name": "Wave A", "category": "Third Bank", "path": "/t/a", "stable_key": "third:a", "inner_segments": (),
     "instrument_primary": "pad"},
    {"name": "Wave B", "category": "Third Bank", "path": "/t/b", "stable_key": "third:b", "inner_segments": (),
     "instrument_primary": "pad"},
]


class ThirdCatalog:
    """The scanner-shaped surface the navigator reads, with two rows in one folder."""

    def __init__(self):
        self.scan_complete = threading.Event()
        self.scan_complete.set()
        self.scan_lock = threading.Lock()

    def get_categories(self):
        return ["Third Bank"]

    def get_patches_in_category(self, category):
        return [dict(i) for i in ITEMS]

    get_patches_in_folder = lambda self, category, inner=(): [dict(i) for i in ITEMS]  # noqa: E731

    def get_subfolders(self, category, inner=()):
        return []

    def get_patch_by_stable_key(self, key):
        return next((dict(i) for i in ITEMS if i["stable_key"] == key), None)

    def get_patch_by_path(self, path):
        return None

    def wait_for_scan(self, timeout=None):
        return True

    def scan_patches_background(self):
        pass

    def is_patch_in_favorites(self, patch):
        return False

    def favorites_label(self):
        return "Favourites"


class GainControl:
    spec = MixerControlSpec("third_gain", "Gain", 0.0, 1.0)

    def __init__(self):
        self.value = 0.5

    def visible(self, browser):
        return True

    def read(self, browser):
        return self.value

    def default(self, browser):
        return 0.5

    def write(self, browser, value, *, persist):
        self.value = value

    def reset(self, browser):
        self.value = 0.5

    def format(self, value):
        return f"{value:.2f}"

    def persist(self, browser):
        pass


class ThirdProvider:
    """Everything an engine declares. Nothing else in the repo knows its name."""

    engine = "third"
    has_normalize_toggle = False

    def __init__(self):
        self.catalog = ThirdCatalog()
        self.session = NavSession()
        self.fx = FxPolicy(enabled=False)
        self.on = True
        self.activated = []
        self._controls = [VolumeControl(), GainControl()]

    @classmethod
    def build(cls, host):
        return cls()

    def all_category(self):
        return None

    def sectioned(self, category):
        return False

    def is_favorites_folder(self, category):
        return False

    def row_subtitle(self, patch):
        return ""

    def flat_patch_list(self):
        return [], {}

    def activate(self, patch):
        self.activated.append(patch["name"])
        self.session.loaded_patch_info = dict(patch)
        self.session.detail_patch = dict(patch)
        return Activation(True, needs_layout=True)

    def current_item(self):
        return None

    def start_scan(self):
        pass

    def mixer_controls(self):
        return self._controls

    def send_patch_mod(self, value, *, final=True):
        return False

    def voice_changed(self, patch):
        pass

    def volume_changed(self, trim_db):
        pass

    def refresh(self, live):
        pass

    def slot_stamp(self):
        return self.on

    def slot(self, live, hint):
        return es.Slot("third", "THIRD", "Third engine", "on" if self.on else "off")

    def playing(self):
        return None

    def settings_toggle(self):
        return SettingsToggle("Third", lambda: self.on, self._toggle)

    def _toggle(self):
        self.on = not self.on
        return ToggleResult("Third on" if self.on else "Third off")


class AThirdEngineIsOneProviderAndOneLine(ProviderCase):
    def setUp(self):
        super().setUp()
        patcher = mock.patch.object(engine_registry, "PROVIDERS", [*engine_registry.PROVIDERS, ThirdProvider])
        patcher.start()
        self.addCleanup(patcher.stop)

    def browser(self):
        b = self.sampler_browser()
        self.third = b.providers["third"]
        return b

    def test_it_gets_a_tab_in_the_top_bar(self):
        b = self.browser()
        self.assertEqual([s.engine for s in b._engine_slot_list], ["surge", "sampler", "third"])
        self.assertIn("third", b.engine_slot_rects)
        rect = b.engine_slot_rects["third"]
        b._handle_browser_tap((rect.x + rect.w // 2, rect.y + rect.h // 2))
        self.assertEqual(b.active_engine, "third")

    def test_it_gets_its_own_navigator_session(self):
        b = self.browser()
        self.assertIs(b.sessions["third"], self.third.session)
        b._set_active_engine("third")
        self.assertIs(b.session, self.third.session)
        self.assertIs(b.scanner, self.third.catalog)
        self.assertEqual(b.categories, ["Third Bank"])
        self.assertEqual(b.surge_session.loaded_patch_info["name"], "Kick", "Surge's session is its own")
        b._set_active_engine("surge")
        b._set_active_engine("third")
        self.assertIs(b.session, self.third.session)

    def test_a_tap_on_its_row_is_its_providers_activate(self):
        b = self.browser()
        b._set_active_engine("third")
        b._enter_folder(0)
        b._select_nav_index(self.row(b, "Wave B"))
        self.assertEqual(self.third.activated, ["Wave B"])
        self.assertEqual(b.detail_patch["name"], "Wave B")

    def test_it_gets_its_own_right_panel(self):
        b = self.browser()
        b._set_active_engine("third")
        b._enter_folder(0)
        b._select_nav_index(self.row(b, "Wave A"))
        self.assertEqual([c.channel_id for c in b.mixer_channels], ["volume", "third_gain"])
        b._set_active_engine("surge")
        self.assertNotIn("third_gain", [c.channel_id for c in b.mixer_channels])

    def test_it_gets_a_settings_row_next_to_the_others(self):
        b = self.browser()
        b._layout_settings_content()
        rect = b.engine_toggle_rects["third"]
        self.assertGreater(rect.h, 0)
        self.assertLess(b.engine_toggle_rects["sampler"].y, rect.y)
        self.assertLess(rect.y, b.looper_engine_toggle_rect.y)
        b._open_settings_panel()
        # (the row may sit below the fold of the scrolled panel: hit-test its own coordinates)
        with mock.patch.object(b, "_settings_local_pos", return_value=(rect.x + rect.w // 2, rect.y + rect.h // 2)):
            hit = b._settings_hit_at((0, 0))
        self.assertEqual(hit, "engine:third")
        b._execute_settings_hit(hit, (0, 0))
        self.assertFalse(self.third.on)
        self.assertEqual(b.toast_message, "Third off")
        b._refresh_engine_slots(force=True)
        self.assertEqual(b._engine_slot_list[2].subtitle, "off")


class NothingElseNamesAnEngine(unittest.TestCase):
    """The reason a third engine is one file: the shared code never lists engines."""

    def test_the_engine_names_are_defined_once(self):
        found = {}
        for path in (REPO / "patch_browser").glob("*.py"):
            for line in path.read_text().splitlines():
                m = re.match(r"(ENGINE\w*)\s*=\s*[\"'](?:surge|sampler|looper)[\"']", line)
                if m:
                    found.setdefault(path.name, []).append(m.group(1))
        self.assertEqual(sorted(found), ["engine_switch.py"], found)

    def test_the_registry_is_the_one_list_of_providers(self):
        self.assertEqual([cls.engine for cls in engine_registry.PROVIDERS], ["surge", "sampler"])
        for module in ("nav_session", "mixer_controls", "touch_browser_engine_slots", "touch_browser_settings"):
            text = (REPO / "patch_browser" / f"{module}.py").read_text()
            self.assertNotRegex(text, r"SamplerProvider|SoundfontCatalog|SAMPLER_CONTROLS|sampler_engine", module)

    def test_build_slots_asks_each_provider(self):
        provider = ThirdProvider()
        built = es.build_slots([provider], mock.Mock(), None)
        self.assertEqual([s.engine for s in built], ["third"])


if __name__ == "__main__":
    unittest.main()
