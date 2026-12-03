"""The engines the browser has, in tab order.

Adding an engine is a provider class (`engine_provider.EngineProvider`: its
slot, session, mixer controls, Settings row, activation) and one line below.
The browser builds its sessions, slots, right panel and Settings rows from this
list; nothing else names an engine.
"""

from __future__ import annotations

from patch_browser.engine_provider import SurgeProvider
from patch_browser.sampler_provider import SamplerProvider

PROVIDERS: list[type] = [
    SurgeProvider,
    SamplerProvider,
]


def build_providers(host) -> dict[str, object]:
    return {cls.engine: cls.build(host) for cls in PROVIDERS}
