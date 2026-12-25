"""The WHOOP integration for Home Assistant."""

from __future__ import annotations

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryNotReady
from homeassistant.helpers import config_entry_oauth2_flow

from .api import WhoopApiClient
from .const import DOMAIN
from .coordinator import WhoopDataUpdateCoordinator

PLATFORMS: list[Platform] = [Platform.SENSOR]

type WhoopConfigEntry = ConfigEntry[WhoopDataUpdateCoordinator]


async def async_setup_entry(hass: HomeAssistant, entry: WhoopConfigEntry) -> bool:
    """Set up WHOOP from a config entry."""
    try:
        implementation = (
            await config_entry_oauth2_flow.async_get_config_entry_implementation(
                hass, entry
            )
        )
    except ValueError as err:
        raise ConfigEntryNotReady(
            f"OAuth2 implementation unavailable for WHOOP: {err}"
        ) from err

    oauth_session = config_entry_oauth2_flow.OAuth2Session(hass, entry, implementation)
    client = WhoopApiClient(oauth_session)
    coordinator = WhoopDataUpdateCoordinator(hass, entry, client)

    await coordinator.async_config_entry_first_refresh()

    entry.runtime_data = coordinator
    entry.async_on_unload(entry.add_update_listener(_async_options_updated))

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def _async_options_updated(hass: HomeAssistant, entry: WhoopConfigEntry) -> None:
    """Reload integration when options (e.g. temperature sensor or poll interval) change."""
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: WhoopConfigEntry) -> bool:
    """Unload a WHOOP config entry."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
