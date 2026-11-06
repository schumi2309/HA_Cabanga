"""Intégration Cabanga pour Home Assistant."""
from __future__ import annotations

import logging

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .api import CabangaApiClient
from .const import CONF_REFRESH_TOKEN, CONF_STUDENTS, DOMAIN
from .coordinator import CabangaCoordinator

_LOGGER = logging.getLogger(__name__)

PLATFORMS = ["sensor"]


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Initialise l'intégration à partir d'une config entry."""
    session = async_get_clientsession(hass)

    def _persist_refresh_token(new_token: str) -> None:
        """Sauvegarde immédiatement le refresh_token après chaque rotation.

        Sans ça, si une requête échoue après la rotation, le nouveau token
        n'existe qu'en mémoire et le prochain redémarrage de HA repart avec
        un token déjà consommé (-> 400 et ré-authentification forcée).
        """
        if entry.data.get(CONF_REFRESH_TOKEN) == new_token:
            return
        new_data = dict(entry.data)
        new_data[CONF_REFRESH_TOKEN] = new_token
        hass.config_entries.async_update_entry(entry, data=new_data)
        _LOGGER.debug("Refresh token Cabanga mis à jour et sauvegardé")

    client = CabangaApiClient(
        session,
        entry.data[CONF_REFRESH_TOKEN],
        on_token_rotated=_persist_refresh_token,
    )

    coordinator = CabangaCoordinator(
        hass,
        entry,
        client,
        entry.data[CONF_STUDENTS],
    )
    await coordinator.async_config_entry_first_refresh()

    hass.data.setdefault(DOMAIN, {})
    hass.data[DOMAIN][entry.entry_id] = coordinator

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Décharge une config entry."""
    unload_ok = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unload_ok:
        hass.data[DOMAIN].pop(entry.entry_id)
    return unload_ok
