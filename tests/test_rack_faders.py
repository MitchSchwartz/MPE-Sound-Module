"""The Rack's live faders: Level, Mod and FX on each slot's card, run against that
slot and never the active tab.

Norm and the effect depth are saved per preset, and Sampler A and B share those
stores, so a fader that resolved through the active tab would write the wrong
slot's saved value for good. Every control is driven here on every slot with a
different tab up."""

from __future__ import annotations

import os
import sys
import unittest
from unittest import mock

from tests.fake_pygame import install_fake_pygame

install_fake_pygame()

from patch_browser import engine_slots as es  # noqa: E402
from patch_browser import fx_host_protocol, rack_home, rack_levels  # noqa: E402
from patch_browser.mixer_controls import SlotView, mixer_control_by_id  # noqa: E402
from patch_browser.soundfont_catalog import SoundfontCatalog  # noqa: E402
from patch_browser.patch_sidecar_key import sidecar_kwargs_from_patch  # noqa: E402
from patch_browser.touch_ui_enums import Screen  # noqa: E402
from tests.test_engine_provider import ProviderCase  # noqa: E402

ENGINES = ("surge", "sampler", "sampler_b")
SURGE_MOD = 93  # Surge's kept mod wheel, set before the drags


def center(rect):
    return rect.x + rect.w // 2, rect.y + rect.h // 2


class _FadersCase(ProviderCase):
    def setUp(self):
        super().setUp()
        patcher = mock.patch.dict(os.environ, {rack_home.RACK_HOME_ENV: "1"})
        patcher.start()
        self.addCleanup(patcher.stop)
        # One pygame for every browser module (see test_rack_home._RackCase).
        for name, module in list(sys.modules.items()):
            if name.startswith("patch_browser.") and hasattr(module, "pygame") and module.pygame is not sys.modules["pygame"]:
                p = mock.patch.object(module, "pygame", sys.modules["pygame"])
                p.start()
                self.addCleanup(p.stop)

    def rack(self):
        """Surge on a mod-wheel patch, A on "Deep Bass", B on "Grand" (different
        presets, so the shared stores can tell the slots apart), every effect on."""
        es.set_choice(self.big, slot=es.SLOT_B)
        self.publish(ROW_LUMI)
        rack_levels.levels_path().unlink(missing_ok=True)  # every Rack starts with each slot on Norm
        b = self._make_browser(fx_enabled=True)
        catalog = SoundfontCatalog(
            roots=lambda: [("system", self.fonts)],
            favorites_path=self.root / "sampler-fav.json",
            metadata_path=self.root / "sampler-meta.json",
        )
        catalog.scan()
        b.providers["sampler"].catalog = catalog
        b.screen_state = Screen.BROWSER
        b.loader.send_patch_mod.side_effect = lambda value, final=True: self.policy.set_patch_mod(value, final=final)
        wheel = self.root / "wheel.fxp"
        wheel.write_bytes(b'hdr<patch><modrouting source="6"/></patch>')
        self.policy.on_patch_loaded(wheel)
        self.policy.set_mask(1 << fx_host_protocol.EFFECT_TUBE_DRIVE)
        self.policy.set_patch_mod(SURGE_MOD, final=True)
        self.policy.set_depth(0.5, final=True)
        b.surge_session.detail_patch = {"name": "Kick", "category": "Argitoth", "path": str(wheel)}
        b.surge_session.loaded_patch_info = dict(b.surge_session.detail_patch)
        items = {i["name"]: i for i in catalog.get_patches_in_folder("Big")}
        for engine, name in (("sampler", "Deep Bass"), ("sampler_b", "Grand")):
            p = b.providers[engine]
            p.session.detail_patch = items[name]
            p.fx.on_preset_loaded(items[name])
            p.voice_changed(items[name])  # what a tap does: the slot plays it
            p.fx.set_depth(0.5, final=True)
            p.fx.set_patch_mod(40, final=True)
            # The stores are files that outlive one rack() call in a test.
            p.stores.norm.clear_trim_db(items[name]["name"], **sidecar_kwargs_from_patch(items[name]))
        b._refresh_engine_slots(force=True)
        b._layout()
        return b

    # -- reading what each slot holds -----------------------------------------

    def fx(self, b, engine):
        return b.providers[engine].fx

    def depths(self, b):
        return {e: round(self.fx(b, e).depth, 3) for e in ENGINES}

    def mods(self, b):
        return {e: self.fx(b, e).patch_mod for e in ENGINES}

    def norms(self, b):
        """Sampler A's and B's saved Norm (the shared store, by preset) and how
        often Surge's own Norm store was written."""
        stores = b.providers["sampler"].stores.norm
        return {
            "sampler": self.trim(b, "sampler"),
            "sampler_b": self.trim(b, "sampler_b"),
            "surge_writes": b.loader.normalization.set_user_trim_db.call_count
            + b.loader.normalization.clear_user_trim_db.call_count,
        }

    def trim(self, b, engine):
        """A sampler slot's saved Norm, read from the shared per-preset store."""
        patch = b.sessions[engine].detail_patch
        return b.providers[engine].stores.norm.get_trim_db(patch["name"], **sidecar_kwargs_from_patch(patch))

    def channel(self, b, engine, channel_id):
        return next(c for c in b.rack_channels if c.engine == engine and c.channel_id == channel_id)

    def drag(self, path, b, channel, frac_from, frac_to):
        """Drag on a rack fader from `frac_from` to `frac_to` of its track (0 bottom)."""
        t = channel.track_rect
        x = channel.column_rect.centerx
        y_from = t.bottom - int(t.h * frac_from)
        y_to = t.bottom - int(t.h * frac_to)
        self.touch(path, b, (x, y_from), end=(x, y_to))

    def touch(self, path, b, pos, end=None):
        import pygame

        if path == "pygame":
            b._handle_event(pygame.event.Event(pygame.MOUSEBUTTONDOWN, {"pos": pos, "button": 1}))
            if end is not None:
                b._handle_event(pygame.event.Event(pygame.MOUSEMOTION, {"pos": end, "rel": (0, 0), "buttons": (1, 0, 0)}))
            b._handle_event(pygame.event.Event(pygame.MOUSEBUTTONUP, {"pos": end or pos, "button": 1}))
            return
        b._evdev_touch_queue.put(("down", pos))
        b._drain_evdev_touch_queue()
        if end is not None:
            b._evdev_touch_queue.put(("motion", end))
            b._drain_evdev_touch_queue()
        b._evdev_touch_queue.put(("up", end or pos))
        b._drain_evdev_touch_queue()

    def others(self, engine):
        return [e for e in ENGINES if e != engine]


from tests.test_engine_slots import ROW_LUMI  # noqa: E402


class SlotViewTests(_FadersCase):
    def test_a_view_answers_its_own_slot_whichever_tab_is_up(self):
        b = self.rack()
        for active in ENGINES:
            b.active_engine = active
            for engine in ENGINES:
                view = SlotView(b, engine)
                with self.subTest(active=active, engine=engine):
                    self.assertIs(view.provider, b.providers[engine])
                    self.assertIs(view.fx_model, b.providers[engine].fx)
                    self.assertIs(view.session, b.sessions[engine])
                    self.assertIs(view.detail_patch, b.sessions[engine].detail_patch)
                    self.assertIs(view.loaded_patch_info, b.sessions[engine].loaded_patch_info)

    def test_everything_else_is_the_browsers_and_nothing_can_be_set_on_the_view(self):
        b = self.rack()
        view = SlotView(b, "sampler")
        self.assertIs(view.loader, b.loader)
        with self.assertRaises(AttributeError):
            view.detail_patch = None

    def test_the_lookup_through_a_view_finds_that_slots_control(self):
        b = self.rack()
        b.active_engine = "surge"
        norm = mixer_control_by_id(SlotView(b, "sampler_b"), "norm")
        self.assertIs(norm.provider, b.providers["sampler_b"])
        self.assertIsNot(norm, mixer_control_by_id(b, "norm"))


class RackChannels(_FadersCase):
    def test_each_card_shows_level_mod_and_fx_with_fixed_labels(self):
        b = self.rack()
        for engine in ENGINES:
            got = [(c.channel_id, c.label) for c in b.rack_channels if c.engine == engine]
            with self.subTest(engine=engine):
                self.assertEqual(got, [("level", "Level"), ("patch_mod", "Mod"), ("effect", "FX")])

    def test_fx_is_absent_without_the_fx_host_and_a_cards_columns_stay_inside_it(self):
        b = self.rack()
        for engine in ENGINES:
            card = b.rack_cards[engine]
            for c in b.rack_channels:
                if c.engine == engine:
                    self.assertTrue(card.rect.x <= c.column_rect.x and c.column_rect.right <= card.rect.right)
                    self.assertTrue(card.fader_rect.y <= c.track_rect.y and c.column_rect.bottom <= card.fader_rect.bottom)
        self.policy.enabled = False  # MPE_FX_HOST off: Surge has no effect host
        b._layout()
        ids = [c.channel_id for c in b.rack_channels if c.engine == "surge"]
        self.assertEqual(ids, ["level", "patch_mod"])

    def test_the_value_each_fader_shows_is_its_own_slots(self):
        b = self.rack()
        b.active_engine = "surge"
        self.assertEqual(b._mixer_value(self.channel(b, "sampler", "patch_mod")), 40.0)
        self.assertEqual(b._mixer_value(self.channel(b, "surge", "patch_mod")), float(SURGE_MOD))
        self.fx(b, "sampler_b").set_depth(0.25, final=True)
        self.assertAlmostEqual(b._mixer_value(self.channel(b, "sampler_b", "effect")), 0.25)
        self.assertAlmostEqual(b._mixer_value(self.channel(b, "sampler", "effect")), 0.5)

    def test_the_handles_follow_the_hardware_knob_on_every_slot(self):
        b = self.rack()
        b.active_engine = "sampler"
        ch = self.channel(b, "sampler_b", "effect")
        y = b._value_to_handle_y(ch, b._mixer_value(ch))
        self.fx(b, "sampler_b").depth = 0.9  # the knob moved it (poll_levels)
        self.assertLess(b._value_to_handle_y(ch, b._mixer_value(ch)), y)

    def test_greyed_when_the_slot_has_nothing_to_drive(self):
        b = self.rack()
        b.active_engine = "surge"
        with mock.patch.object(type(self.fx(b, "sampler")), "effect_locked", True):
            ch = self.channel(b, "sampler", "effect")
            self.assertFalse(b._mixer_channel_enabled(ch))
            self.assertEqual(b._mixer_value(ch), 0.0)
            self.assertTrue(b._mixer_channel_enabled(self.channel(b, "surge", "effect")))
        # Surge's wheel locked greys Surge's Mod only
        b.providers["surge"].fx.uses_mod_wheel = False
        self.assertFalse(b._mixer_channel_enabled(self.channel(b, "surge", "patch_mod")))
        self.assertTrue(b._mixer_channel_enabled(self.channel(b, "sampler", "patch_mod")))

    def test_a_patch_that_hides_a_fader_relayouts_the_rack(self):
        b = self.rack()
        before = len(b.rack_channels)
        b.surge_session.detail_patch = b.surge_session.loaded_patch_info = None  # Surge plays nothing
        b._draw_browser()
        self.assertEqual(len(b.rack_channels), before - 3)
        self.assertFalse([c for c in b.rack_channels if c.engine == "surge"], "no Level, Mod or FX with no patch")


class EveryControlOnEverySlot(_FadersCase):
    PATHS = ("pygame", "evdev")

    def test_level_pins_its_own_slot_with_a_different_tab_up(self):
        for path in self.PATHS:
            for engine in ENGINES:
                for active in self.others(engine):
                    b = self.rack()
                    b.active_engine = active
                    before = self.norms(b)
                    with self.subTest(path=path, engine=engine, active=active):
                        self.drag(path, b, self.channel(b, engine, "level"), 0.5, 0.2)
                        self.assertIsNotNone(b.level_pins.get(engine), "the dragged slot is pinned")
                        for other in self.others(engine):
                            self.assertIsNone(b.level_pins.get(other), f"{other} still follows Norm")
                        self.assertEqual(self.norms(b), before, "Level never writes a Norm store")

    def test_mod_sends_to_its_own_slot_with_a_different_tab_up(self):
        for path in self.PATHS:
            for engine in ENGINES:
                for active in self.others(engine):
                    b = self.rack()
                    b.active_engine = active
                    before = self.mods(b)
                    with self.subTest(path=path, engine=engine, active=active):
                        self.drag(path, b, self.channel(b, engine, "patch_mod"), 0.1, 0.9)
                        after = self.mods(b)
                        self.assertNotEqual(after[engine], before[engine])
                        for other in self.others(engine):
                            self.assertEqual(after[other], before[other], f"{other}'s mod wheel moved")
                        if engine == "surge":
                            b.loader.send_patch_mod.assert_called()
                        else:
                            b.loader.send_patch_mod.assert_not_called()

    def test_fx_depth_moves_its_own_slot_with_a_different_tab_up(self):
        for path in self.PATHS:
            for engine in ENGINES:
                for active in self.others(engine):
                    b = self.rack()
                    b.active_engine = active
                    before = self.depths(b)
                    with self.subTest(path=path, engine=engine, active=active):
                        self.drag(path, b, self.channel(b, engine, "effect"), 0.5, 0.9)
                        after = self.depths(b)
                        self.assertGreater(after[engine], before[engine])
                        for other in self.others(engine):
                            self.assertEqual(after[other], before[other], f"{other}'s depth moved")

    def test_a_drag_is_saved_on_release_on_its_own_slot_only(self):
        for engine in ENGINES:
            b = self.rack()
            b.active_engine = next(iter(self.others(engine)))
            saves = {e: mock.patch.object(self.fx(b, e), "finish_depth", wraps=self.fx(b, e).finish_depth) for e in ENGINES}
            started = {e: p.start() for e, p in saves.items()}
            self.addCleanup(lambda: [p.stop() for p in saves.values()])
            with self.subTest(engine=engine):
                self.drag("pygame", b, self.channel(b, engine, "effect"), 0.5, 0.9)
                for e in ENGINES:
                    self.assertEqual(started[e].call_count, 1 if e == engine else 0, e)
            for p in saves.values():
                p.stop()

    def test_the_level_pins_are_saved_on_release_and_no_norm_store_is(self):
        for engine in ENGINES:
            b = self.rack()
            b.active_engine = next(iter(self.others(engine)))
            with self.subTest(engine=engine), \
                    mock.patch.object(b.level_pins, "save", wraps=b.level_pins.save) as pins_save, \
                    mock.patch.object(b.providers["sampler"].stores.norm, "save") as sampler_save:
                self.drag("pygame", b, self.channel(b, engine, "level"), 0.5, 0.2)
                self.assertEqual(pins_save.call_count, 1, "once, at the release")
                sampler_save.assert_not_called()
                b.loader.normalization.save.assert_not_called()

    def test_a_double_tap_on_one_slots_fx_resets_that_slot_only(self):
        for engine in ENGINES:
            b = self.rack()
            b.active_engine = next(iter(self.others(engine)))
            ch = self.channel(b, engine, "effect")
            pos = center(ch.track_rect)
            with self.subTest(engine=engine):
                self.touch("pygame", b, pos)
                self.touch("pygame", b, pos)
                after = self.depths(b)
                self.assertEqual(after[engine], 0.0)
                for other in self.others(engine):
                    self.assertEqual(after[other], 0.5)

    def test_a_tap_on_one_slots_fx_then_anothers_is_not_a_double_tap(self):
        b = self.rack()
        a, c = self.channel(b, "surge", "effect"), self.channel(b, "sampler", "effect")
        self.touch("pygame", b, center(a.track_rect))
        self.touch("pygame", b, center(c.track_rect))
        self.assertNotEqual(self.depths(b)["surge"], 0.0)
        self.assertNotEqual(self.depths(b)["sampler"], 0.0)

    def test_a_double_tap_on_level_and_mod_resets_that_slot_only(self):
        b = self.rack()
        b.active_engine = "surge"
        ch = self.channel(b, "sampler_b", "patch_mod")
        self.touch("pygame", b, center(ch.track_rect))
        self.touch("pygame", b, center(ch.track_rect))
        self.assertEqual(self.mods(b), {"surge": SURGE_MOD, "sampler": 40, "sampler_b": 0})
        # Below Norm: an unmeasured preset's pin never boosts past as authored.
        for engine, db in (("sampler_b", -3.0), ("sampler", -2.0)):
            b.providers[engine].pin_level(db, persist=False)
        n = self.channel(b, "sampler_b", "level")
        self.touch("pygame", b, center(n.track_rect))
        self.touch("pygame", b, center(n.track_rect))
        self.assertIsNone(b.providers["sampler_b"].level_pin(), "double-tap: B follows Norm again")
        self.assertEqual(b.providers["sampler"].level_pin(), -2.0, "A keeps its pin")

    def test_a_press_on_the_rack_never_acts_on_the_hidden_patch_screens_fx_label(self):
        b = self.rack()
        label = b._effect_label_rect()
        self.assertGreater(label.w, 0, "the Patch screen's own fader pane is laid out, hidden")
        # The hidden pane sits where a card's own FX label may be: a press there
        # is that card's (it opens that slot's picker), never the pane's.
        card_label = b._rack_effect_label_at(center(label))
        active = b.active_engine
        with mock.patch.object(b, "_open_fx_effect_modal", create=True) as modal:
            self.touch("pygame", b, center(label))
        self.assertEqual(modal.called, card_label is not None)
        if card_label is not None:
            modal.assert_called_once_with(card_label)
            self.assertEqual(b.active_engine, active, "the picker does not move the active slot")
        else:
            self.assertEqual((b.screen_state, b.home_view), (Screen.BROWSER, "rack"))

    def test_the_fx_label_on_a_collapsed_card_opens_the_picker_for_that_slot_alone(self):
        for path in ("pygame", "evdev"):
            for engine in ENGINES:
                b = self.rack()
                b._set_active_engine("surge")
                self.assertIsNone(b.rack_expanded_card)
                effect = self.channel(b, engine, "effect")
                depth = self.depths(b)
                label = b._effect_label_rect(effect)
                self.assertGreater(label.w, 0)
                self.assertTrue(effect.column_rect.contains(*center(label)), "the label is inside the card's FX column")
                with self.subTest(path=path, engine=engine):
                    self.touch(path, b, center(label))
                    self.assertEqual(b.screen_state, Screen.FX_EFFECT_MODAL)
                    self.assertEqual(b.active_engine, "surge", "the active slot does not move (owner ruling)")
                    self.assertIs(b.fx_model, b.providers[engine].fx, "the picker acts on that card's slot")
                    self.assertEqual(self.depths(b), depth, "the press set no depth")
                    effect_id = b.fx_model.effect_ids[0]
                    on = {e: self.fx(b, e).is_on(effect_id) for e in ENGINES}
                    b._toggle_fx_effect(effect_id)
                    now = {e: self.fx(b, e).is_on(effect_id) for e in ENGINES}
                    self.assertNotEqual(now[engine], on[engine], "the tapped card's chain changed")
                    for other in self.others(engine):
                        if self.fx(b, other).effect_ids == self.fx(b, engine).effect_ids:
                            self.assertEqual(now[other], on[other], f"{other} untouched")
                    b._close_fx_effect_modal()
                    self.assertEqual((b.screen_state, b.home_view, b.rack_expanded), (Screen.BROWSER, "rack", None))
                    self.assertEqual(b.active_engine, "surge")
                    self.assertIs(b.fx_model, b.providers["surge"].fx, "closed: the active slot's again")

    def test_a_drag_that_starts_on_a_cards_fx_label_does_not_open_the_picker(self):
        b = self.rack()
        effect = self.channel(b, "sampler_b", "effect")
        label = center(b._effect_label_rect(effect))
        self.touch("pygame", b, label, end=(label[0], label[1] - 60))
        self.assertEqual(b.screen_state, Screen.BROWSER)

    def test_a_collapsed_cards_fx_label_has_the_caret_that_marks_it_tappable(self):
        import pygame

        b = self.rack()
        carets = []
        with mock.patch.object(pygame.draw, "polygon", side_effect=lambda *a, **k: carets.append(a[2])):
            b._draw_rack()
        for engine in ENGINES:
            rect = b._effect_caret_rect(self.channel(b, engine, "effect"))
            card = b.rack_cards[engine].rect
            self.assertTrue(card.x <= rect.x and rect.right <= card.right, f"{engine}'s caret is inside its card")
            self.assertTrue(
                any(rect.x <= min(x for x, _y in tri) and max(x for x, _y in tri) <= rect.right for tri in carets),
                f"{engine}'s FX label draws its caret",
            )

    def test_the_patch_screens_faders_are_not_live_on_the_rack_and_back_again(self):
        b = self.rack()
        self.assertEqual(b._live_mixer_channels(), b.rack_channels)
        b._show_patch_view()
        self.assertEqual(b._live_mixer_channels(), b.mixer_channels)
        self.assertTrue(all(c.engine is None for c in b.mixer_channels))

    def test_the_rack_draws_every_fader(self):
        b = self.rack()
        b._draw_browser()
        self.assertEqual(len(b.rack_channels), 9)


class ColoursOfTheCards(_FadersCase):
    def test_the_name_is_primary_text_and_the_label_and_font_line_are_dim(self):
        b = self.rack()
        def spy(font):
            real = font.render

            def render(text, aa, color, *a, **k):
                seen.append((text, color))
                return real(text, aa, color, *a, **k)

            return render

        seen = []
        with mock.patch.object(b.font_md, "render", side_effect=spy(b.font_md)), mock.patch.object(
            b.font_xs, "render", side_effect=spy(b.font_xs)
        ):
            b._draw_browser()
        theme = b.theme
        colour = dict((t, c) for t, c in seen)
        self.assertEqual(colour["Kick"], theme.text)
        # The label and the font or category are two small lines, both dim.
        for line in ("SURGE", "Argitoth", "SAMPLER A"):
            self.assertEqual(colour[line], theme.muted, line)


if __name__ == "__main__":
    unittest.main()
