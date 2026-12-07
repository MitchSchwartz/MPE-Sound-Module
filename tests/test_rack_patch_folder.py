"""A Rack panel's "Patch >" opens the browser on the folder the playing patch was
selected from: Favorites if it was picked there, its category folder if it was
picked there, and the patch's own category when nothing says otherwise."""

from __future__ import annotations

from tests.fake_pygame import install_fake_pygame

install_fake_pygame()

from patch_browser.rack_home import VIEW_RACK  # noqa: E402
from tests.test_rack_faders import _FadersCase  # noqa: E402


class _FolderCase(_FadersCase):
    def sampler_ready(self):
        """The Rack with Sampler A's session set up (its first visit done), back on the Rack."""
        b = self.rack()
        b._open_patch_screen("sampler")
        b.home_view = VIEW_RACK
        return b

    @staticmethod
    def browsing(b):
        return b.categories[b.browse_folder_index], b.browse_inner_segments

    def library_row(self, b, category="Big"):
        return b.provider.catalog.get_patches_in_category(category)[0]

    def favourite(self, b, row):
        """`row` added to Favorites; returns its Favorites view."""
        catalog = b.provider.catalog
        self.assertTrue(catalog.add_patch_to_favorites(row))
        b._sync_categories_after_favorites_change()
        label = catalog.favorites_label()
        return next(r for r in catalog.get_patches_in_category(label) if r["stable_key"] == row["stable_key"])

    def browse_elsewhere(self, b, category="Other"):
        b._enter_folder(b.categories.index(category))


class OpensOnTheFolderItWasSelectedFrom(_FolderCase):
    def test_picked_from_its_category_folder_opens_that_folder_not_where_the_tab_was_left(self):
        b = self.sampler_ready()
        row = self.library_row(b, "Big")
        b.provider.session.mark_loaded(row)
        self.browse_elsewhere(b, "Other")
        b._open_patch_screen("sampler")
        self.assertEqual(self.browsing(b), ("Big", ()))

    def test_picked_from_favorites_opens_favorites(self):
        b = self.sampler_ready()
        view = self.favourite(b, self.library_row(b, "Big"))
        b.provider.session.mark_loaded(view)
        self.browse_elsewhere(b, "Other")
        b._open_patch_screen("sampler")
        self.assertEqual(self.browsing(b)[0], b.provider.catalog.favorites_label())

    def test_a_patch_that_came_without_a_tap_opens_its_own_category(self):
        """A scene load or the boot restore: the engine's row is the library's."""
        b = self.sampler_ready()
        b.provider.session.mark_loaded(self.library_row(b, "Other"))
        b._enter_folder(b.categories.index("Big"))
        b._open_patch_screen("sampler")
        self.assertEqual(self.browsing(b), ("Other", ()))

    def test_a_removed_favourite_falls_back_to_the_patchs_own_category(self):
        b = self.sampler_ready()
        row = self.library_row(b, "Big")
        view = self.favourite(b, row)
        b.provider.session.mark_loaded(view)
        b.provider.catalog.remove_patch_from_favorites(row)
        b._sync_categories_after_favorites_change()
        self.browse_elsewhere(b, "Other")
        b._open_patch_screen("sampler")
        self.assertEqual(self.browsing(b), ("Big", ()))

    def test_an_empty_slot_keeps_the_folder_it_was_left_on(self):
        b = self.sampler_ready()
        b.provider.session.clear_loaded()
        self.browse_elsewhere(b, "Other")
        b._open_patch_screen("sampler")
        self.assertEqual(self.browsing(b), ("Other", ()))
