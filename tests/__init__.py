"""MPE-Module unit tests package."""

# The sampler's own state files (favourites, Set instrument, and the per-preset
# Effects, Tail and Norm) default to the real home. A suite must never read or write there: every test module imports
# this package first (`tests.fake_pygame`), so the redirect is in place before
# any catalog is built.
import os
import tempfile

_STATE = tempfile.mkdtemp(prefix="mpe-sampler-state-")
os.environ.setdefault("MPE_SAMPLER_FAVORITES_FILE", os.path.join(_STATE, "sampler-favorites.json"))
os.environ.setdefault("MPE_SAMPLER_METADATA_FILE", os.path.join(_STATE, "sampler-metadata.json"))
for _env, _name in (
    ("MPE_SAMPLER_PRESET_FX_FILE", "sampler-preset-fx.json"),
    ("MPE_SAMPLER_PRESET_HOLD_FILE", "sampler-preset-hold.json"),
    ("MPE_SAMPLER_PRESET_NORM_FILE", "sampler-preset-norm.json"),
):
    os.environ.setdefault(_env, os.path.join(_STATE, _name))
# Each slot's live Level pin (`patch_browser.rack_levels`): never the real home.
os.environ.setdefault("MPE_RACK_LEVELS_FILE", os.path.join(_STATE, "rack-levels.json"))
# Each slot's live Oct (`patch_browser.rack_octave`): never the real home.
os.environ.setdefault("MPE_RACK_OCTAVE_FILE", os.path.join(_STATE, "rack-octave.json"))
