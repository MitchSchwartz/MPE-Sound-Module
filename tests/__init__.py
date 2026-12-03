"""MPE-Module unit tests package."""

# The sampler's own state files (favourites, Set instrument) default to the
# real home. A suite must never read or write there: every test module imports
# this package first (`tests.fake_pygame`), so the redirect is in place before
# any catalog is built.
import os
import tempfile

_STATE = tempfile.mkdtemp(prefix="mpe-sampler-state-")
os.environ.setdefault("MPE_SAMPLER_FAVORITES_FILE", os.path.join(_STATE, "sampler-favorites.json"))
os.environ.setdefault("MPE_SAMPLER_METADATA_FILE", os.path.join(_STATE, "sampler-metadata.json"))
