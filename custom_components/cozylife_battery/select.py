"""Select platform for CozyLife Battery."""
from __future__ import annotations

import logging

from homeassistant.components.select import SelectEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from homeassistant.helpers.entity import DeviceInfo

from .api import AC_CHARGING_POWER, AC_SLOW_CHARGING_POWER, as_number
from .const import DOMAIN
from .entity import async_set_confirmed

_LOGGER = logging.getLogger(__name__)

# In watts. See "Charging power" in the README for where these limits come from.
CHARGING_WATTS = (800, 1200, 1500, 1800)
SLOW_CHARGING_WATTS = (100, 200, 300, 400, 500, 600)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up the CozyLife selects."""
    data = hass.data[DOMAIN][entry.entry_id]
    coordinator = data["coordinator"]
    api = data["api"]

    entities = [
        CozyLifeSelect(
            coordinator,
            api,
            entry,
            AC_CHARGING_POWER,
            "AC Charging Power",
            CHARGING_WATTS,
        ),
    ]
    slow = CozyLifeSlowChargingSelect(
        coordinator,
        api,
        entry,
        AC_SLOW_CHARGING_POWER,
        "AC Slow Charging Power",
        SLOW_CHARGING_WATTS,
    )
    if slow.current_option is not None:
        entities.append(slow)
    else:
        _LOGGER.info(
            "Slow charging power is not offered: the battery reports %r for it",
            coordinator.data.get(AC_SLOW_CHARGING_POWER),
        )
    async_add_entities(entities)


class CozyLifeSelect(CoordinatorEntity, SelectEntity):
    """Representation of a CozyLife Select."""

    def __init__(
        self,
        coordinator,
        api,
        entry,
        attribute_id,
        name,
        watts,
    ):
        """Initialize the select."""
        super().__init__(coordinator)
        self._api = api
        self._attribute_id = attribute_id
        self._watts = {f"{value}W": value for value in watts}
        self._attr_name = name
        self._attr_options = list(self._watts)
        self._attr_unique_id = f"{entry.entry_id}_{attribute_id}"
        self._attr_has_entity_name = True
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry.entry_id)},
            name=entry.title,
            manufacturer="CozyLife / Hepway",
            model="Portable Battery",
        )

    @property
    def current_option(self) -> str | None:
        """Return the option the battery reports, or None if it isn't a listed one."""
        value = as_number(self.coordinator.data.get(self._attribute_id))
        option = f"{value}W"
        return option if option in self._watts else None

    async def async_select_option(self, option: str) -> None:
        """Change the selected option."""
        if option not in self._watts:
            raise HomeAssistantError(f"{option} is not an option for {self._attr_name}")
        await async_set_confirmed(
            self.coordinator, self._api, self._attribute_id, self._watts[option], self._attr_name
        )


class CozyLifeSlowChargingSelect(CozyLifeSelect):
    """Slow charging power, which only some batteries have."""

    @property
    def available(self) -> bool:
        """Only offer the control while the battery reports a setting it knows."""
        return super().available and self.current_option is not None

    async def async_select_option(self, option: str) -> None:
        """Change the selected option, if the battery currently reports one."""
        if not self.available:
            raise HomeAssistantError(f"The battery does not report {self._attr_name} right now")
        await super().async_select_option(option)
