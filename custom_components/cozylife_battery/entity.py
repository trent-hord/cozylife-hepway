"""Shared parts of the CozyLife Battery controls."""
from __future__ import annotations

import asyncio

from homeassistant.exceptions import HomeAssistantError

from .api import CozyLifeError


async def async_set_confirmed(coordinator, api, attribute_id: str, value: int, name: str) -> None:
    """Change a setting, then show what the battery reports.

    Every reading is fetched again either way. One confirmed setting says
    nothing about the others, so it is never merged into older readings.
    """
    try:
        await api.set_state(attribute_id, value)
    except (asyncio.TimeoutError, OSError, ValueError, CozyLifeError) as err:
        # The change may still have reached the battery.
        await coordinator.async_refresh()
        raise HomeAssistantError(f"Could not change {name}: {err or 'no answer'}") from err
    await coordinator.async_refresh()
