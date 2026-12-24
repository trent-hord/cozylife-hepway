"""Shared parts of the CozyLife Battery controls."""
from __future__ import annotations

import asyncio

from homeassistant.exceptions import HomeAssistantError

from .api import CozyLifeError, CozyLifeRefused


def _reason(err: BaseException) -> str:
    """Say what went wrong, also for errors that carry no message."""
    if isinstance(err, asyncio.TimeoutError):
        return "the battery did not answer in time"
    if isinstance(err, CozyLifeError):
        return str(err)
    if isinstance(err, OSError):
        return f"the connection to the battery failed ({err or type(err).__name__})"
    return "the battery's answer could not be read"


def require_available(entity) -> None:
    """Refuse a change while the setting's own reading is missing, and say why."""
    if entity.available:
        return
    if not entity.coordinator.last_update_success:
        raise HomeAssistantError(
            f"{entity._attr_name} can't be changed right now, because the battery's "
            "readings are not up to date. Try again after the next update"
        )
    raise HomeAssistantError(
        f"{entity._attr_name} can't be changed. The battery answers, but it does not "
        "report a value for this setting that the integration knows, so this model "
        "may not support it"
    )


async def async_set_confirmed(coordinator, api, attribute_id: str, value: int, name: str) -> None:
    """Change a setting, then show what the battery reports.

    Every reading is fetched again either way. One confirmed setting says
    nothing about the others, so it is never merged into older readings.

    When the outcome is unknown, everything is unavailable until a full update
    works, so an earlier reading can't pass for the result of the change.
    """
    try:
        await api.set_state(attribute_id, value)
    except CozyLifeRefused as err:
        await coordinator.async_refresh()
        raise HomeAssistantError(f"{name} was not changed: {_reason(err)}") from err
    except (asyncio.TimeoutError, OSError, ValueError, CozyLifeError) as err:
        coordinator.async_set_update_error(err)
        await coordinator.async_refresh()
        raise HomeAssistantError(
            f"It is not known whether {name} changed: {_reason(err)}. "
            "Check the value the battery reports before you try again"
        ) from err
    except BaseException:
        # Interrupted, for example canceled. The next scheduled update checks.
        coordinator.async_set_update_error(
            CozyLifeError(f"the change to {name} was interrupted")
        )
        raise
    await coordinator.async_refresh()
