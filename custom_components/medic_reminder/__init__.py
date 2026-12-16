"""Medic Reminder integration."""
from __future__ import annotations

import logging

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er

from .const import CONF_MED_ID, DOMAIN, PLATFORMS
from .coordinator import MedicReminderCoordinator

_LOGGER = logging.getLogger(__name__)

# unique_id suffixes of the entities created per medication (sensor.py, button.py)
_ENTITY_SUFFIXES = ("days", "purchase_date", "refill")


def _remove_orphaned_entities(
    hass: HomeAssistant, entry: ConfigEntry, coordinator: MedicReminderCoordinator
) -> None:
    """Remove registry entries of medications that no longer exist."""
    valid = {
        f"{entry.entry_id}_{med[CONF_MED_ID]}_{suffix}"
        for med in coordinator.medications
        for suffix in _ENTITY_SUFFIXES
    }
    registry = er.async_get(hass)
    for entity in er.async_entries_for_config_entry(registry, entry.entry_id):
        if entity.unique_id not in valid:
            _LOGGER.info("Removing orphaned entity %s", entity.entity_id)
            registry.async_remove(entity.entity_id)


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    coordinator = MedicReminderCoordinator(hass, entry)
    await coordinator.async_setup()
    await coordinator.async_refresh()

    hass.data.setdefault(DOMAIN, {})[entry.entry_id] = coordinator

    _remove_orphaned_entities(hass, entry, coordinator)
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)

    entry.async_on_unload(entry.add_update_listener(_async_update_listener))
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    coordinator: MedicReminderCoordinator = hass.data[DOMAIN][entry.entry_id]
    await coordinator.async_shutdown()

    unloaded = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unloaded:
        hass.data[DOMAIN].pop(entry.entry_id)
    return unloaded


async def _async_update_listener(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Reload so entities, schedule and listeners match the new options."""
    await hass.config_entries.async_reload(entry.entry_id)
