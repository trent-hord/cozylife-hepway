"""Switch platform for CozyLife Battery."""
from __future__ import annotations

from typing import Any

from homeassistant.components.switch import SwitchEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from homeassistant.helpers.entity import DeviceInfo

from .api import AC_POWER, as_number
from .const import DOMAIN
from .entity import async_set_confirmed

async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up the CozyLife switch."""
    data = hass.data[DOMAIN][entry.entry_id]
    coordinator = data["coordinator"]
    api = data["api"]

    async_add_entities(
        [
            CozyLifeSwitch(
                coordinator,
                api,
                entry,
                AC_POWER,
                "AC Power",
            ),
        ]
    )


class CozyLifeSwitch(CoordinatorEntity, SwitchEntity):
    """Representation of a CozyLife Switch."""

    def __init__(
        self,
        coordinator,
        api,
        entry,
        attribute_id,
        name,
    ):
        """Initialize the switch."""
        super().__init__(coordinator)
        self._api = api
        self._attribute_id = attribute_id
        self._attr_name = name
        self._attr_unique_id = f"{entry.entry_id}_{attribute_id}"
        self._attr_has_entity_name = True
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry.entry_id)},
            name=entry.title,
            manufacturer="CozyLife / Hepway",
            model="Portable Battery",
        )

    @property
    def is_on(self) -> bool | None:
        """Return true if switch is on."""
        val = as_number((self.coordinator.data or {}).get(self._attribute_id))
        return {0: False, 1: True}.get(val)

    @property
    def available(self) -> bool:
        """Only offer the switch while the battery reports on or off."""
        return super().available and self.is_on is not None

    async def async_turn_on(self, **kwargs: Any) -> None:
        """Turn the switch on."""
        await self._async_set(1)

    async def async_turn_off(self, **kwargs: Any) -> None:
        """Turn the switch off."""
        await self._async_set(0)

    async def _async_set(self, value: int) -> None:
        """Send the new state, and fail visibly if the battery doesn't confirm it."""
        if not self.available:
            raise HomeAssistantError(f"The battery does not report {self._attr_name} right now")
        await async_set_confirmed(
            self.coordinator, self._api, self._attribute_id, value, self._attr_name
        )
