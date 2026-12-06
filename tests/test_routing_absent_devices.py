"""The routing sheet also lists the controllers the loaded scene names that are not connected."""

from __future__ import annotations

import json
from unittest import mock

from tests.fake_pygame import install_fake_pygame

install_fake_pygame()

from patch_browser import midi_routing as routing  # noqa: E402
from patch_browser import rack_scenes as rs  # noqa: E402
from tests.test_rack_scenes_dot import _DotCase  # noqa: E402

SEA = {"key": "Seaboard", "name": "Seaboard RISE 2", "kind": "mpe", "target": "surge", "bound": True}


class _AbsentCase(_DotCase):
    def setUp(self):
        super().setUp()
        self.live = self.root / "midi-devices.state"
        patcher = mock.patch.object(routing, "LIVE_DEVICES_FILE", self.live)
        patcher.start()
        self.addCleanup(patcher.stop)

    def publish(self, *rows):
        self.live.write_text(json.dumps({"sampler_enabled": True, "sampler_provisioned": True, "devices": list(rows)}))

    def sheet(self, *rows):
        b, scene = self.loaded()
        self.publish(*rows)
        b._open_midi_routing_modal(from_browser=True)
        b._draw_midi_routing_modal()
        return b, scene

    def texts(self, b):
        seen = []
        real_md, real_sm = b.font_md.render, b.font_sm.render
        with mock.patch.object(b.font_md, "render", side_effect=lambda t, *a, **k: seen.append(t) or real_md(t, *a, **k)), \
                mock.patch.object(b.font_sm, "render", side_effect=lambda t, *a, **k: seen.append(t) or real_sm(t, *a, **k)):
            b._draw_midi_routing_modal()
        return seen

    @staticmethod
    def center(rect):
        return rect.x + rect.w // 2, rect.y + rect.h // 2

    def tap(self, b, pos):
        b._handle_midi_routing_modal_pointer_down(pos)
        b._handle_midi_routing_modal_pointer_up(pos)


class AbsentRows(_AbsentCase):
    def test_an_absent_scene_controller_is_listed_greyed_with_its_note_and_is_inert(self):
        b, _scene = self.sheet(SEA)  # the scene names LUMI Keys BLOCK too; it is not connected
        texts = self.texts(b)
        self.assertIn("LUMI Keys BLOCK", texts)
        self.assertIn("In this scene · not connected", texts)
        self.assertNotIn("No MIDI controllers connected", texts)
        self.assertEqual({k for k, _t, _r in b._midi_routing_segment_rects}, {"Seaboard"}, "no hit on absent segments")
        self.assertEqual({k for k, _r in b._midi_routing_layer_rects}, {"Seaboard"})
        before = (dict(routing.load_routes()), dict(routing.load_multi()))
        (rect,) = [r for k, r in b._midi_routing_absent_rects if k == "LUMI Keys BLOCK"]
        with mock.patch.object(b, "_toast") as toast:
            self.tap(b, self.center(rect))
        toast.assert_called_once()
        self.assertEqual(toast.call_args.args[0], "LUMI Keys BLOCK is in this scene but not connected")
        self.assertEqual((dict(routing.load_routes()), dict(routing.load_multi())), before, "nothing written")

    def test_absent_rows_come_after_the_connected_ones_and_do_not_move_them(self):
        b, _scene = self.sheet(SEA)
        def shape(b):
            """The connected segments' sizes and x, and their spacing (the panel recentres)."""
            rects = [r for _k, _t, r in b._midi_routing_segment_rects]
            return [(r.x, r.y - rects[0].y, r.w, r.h) for r in rects]

        with_absent = [r for _k, _t, r in b._midi_routing_segment_rects]
        shape_with = shape(b)
        absent_y = [r.y for _k, r in b._midi_routing_absent_rects]
        self.assertTrue(all(y > max(r.y for r in with_absent) for y in absent_y))
        b.scene_store.current = None  # no scene loaded: no absent rows, same connected geometry
        b._draw_midi_routing_modal()
        self.assertEqual(shape(b), shape_with)
        self.assertEqual(b._midi_routing_absent_rects, [])

    def test_no_controllers_connected_shows_the_absent_rows_not_the_empty_text(self):
        b, _scene = self.sheet()
        self.assertGreaterEqual(len(b._midi_routing_absent_rects), 1)
        self.assertNotIn("No MIDI controllers connected", self.texts(b))

    def test_without_a_loaded_scene_nothing_changes(self):
        b = self.browser()
        self.publish()
        b._open_midi_routing_modal(from_browser=True)
        b._draw_midi_routing_modal()
        self.assertEqual(b._midi_routing_absent_rects, [])
        self.assertIn("No MIDI controllers connected", self.texts(b))


class OverwriteKeepsAbsent(_AbsentCase):
    def test_overwriting_the_scene_keeps_an_absent_controllers_route_and_layer_flag(self):
        b, scene = self.loaded()
        self.publish(SEA)  # LUMI Keys BLOCK is not connected
        want_route, want_multi = scene.state.routes["LUMI Keys BLOCK"], scene.state.multi["LUMI Keys BLOCK"]
        self.assertEqual(routing.load_routes()["LUMI Keys BLOCK"], want_route, "loading wrote it to the store")
        b._load_surge_patch(self.surge_row(self.kick))
        self.settle(b)
        saved = b._overwrite_scene(b.scene_store.get(scene.id))
        self.assertEqual(saved.state.routes["LUMI Keys BLOCK"], want_route)
        self.assertTrue(saved.state.multi["LUMI Keys BLOCK"] is want_multi)
        again = rs.load_store().get(scene.id)
        self.assertEqual(again.state.routes["LUMI Keys BLOCK"], want_route)
        self.assertTrue(again.state.multi["LUMI Keys BLOCK"])


class AbsentNameReadsLikeAConnectedRow(_AbsentCase):
    """A saved device key is "<client>:<port>"; the row shows the port name, as
    a connected row's display name does, never the raw key."""

    def test_the_row_and_its_toast_use_the_display_name(self):
        import dataclasses
        key = "LUMI Keys BLOCK:LUMI Keys BLOCK MIDI 1"
        base = self.scene()
        state = dataclasses.replace(base.state, routes={key: ("sampler_b",)}, multi={})
        b, _scene = self.loaded(rs.RackScene(base.id, base.name, state, base.auto_name, base.used))
        self.publish(SEA)
        b._open_midi_routing_modal(from_browser=True)
        texts = self.texts(b)
        self.assertIn("LUMI Keys BLOCK MIDI 1", texts)
        self.assertNotIn(key, texts)
        (rect,) = [r for k, r in b._midi_routing_absent_rects if k == key]
        with mock.patch.object(b, "_toast") as toast:
            self.tap(b, self.center(rect))
        self.assertEqual(toast.call_args.args[0], "LUMI Keys BLOCK MIDI 1 is in this scene but not connected")
