"""Shared parts of the CozyLife Battery controls."""
from __future__ import annotations

import asyncio

from homeassistant.exceptions import HomeAssistantError

from .api import CozyLifeError


async def async_set_confirmed(coordinator, api, attribute_id: str, value: int, name: str) -> None:
    """Change a setting, and show it only once the battery confirms it."""
    try:
        await api.set_state(attribute_id, value)
    except (asyncio.TimeoutError, OSError, ValueError, CozyLifeError) as err:
        # The change may still have reached the battery. Show what it says now.
        await coordinator.async_request_refresh()
        raise HomeAssistantError(f"Could not change {name}: {err or 'no answer'}") from err
    coordinator.async_set_updated_data({**(coordinator.data or {}), attribute_id: value})
