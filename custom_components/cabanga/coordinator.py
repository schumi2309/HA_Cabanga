"""DataUpdateCoordinator pour Cabanga."""
from __future__ import annotations

import logging
from datetime import date, timedelta

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .api import CabangaApiClient, CabangaApiError, CabangaAuthError
from .const import (
    DEFAULT_SCAN_INTERVAL,
    DIARY_DAYS_AFTER,
    DIARY_DAYS_BEFORE,
    DOMAIN,
)

_LOGGER = logging.getLogger(__name__)


def _current_school_year(today: date) -> int:
    """Retourne l'année de début de l'année scolaire en cours.

    Cabanga identifie une année scolaire par son année de début (ex. l'année
    scolaire 2025-2026 est "year=2025"). La bascule est fixée au 24 août
    (date de rentrée observée), pas au 1er septembre : avant cette date, on
    est encore dans l'année scolaire ayant débuté l'année civile précédente.
    """
    rentree = date(today.year, 8, 24)
    if today >= rentree:
        return today.year
    return today.year - 1


class CabangaCoordinator(DataUpdateCoordinator):
    """Récupère périodiquement le journal/devoirs/évaluations pour tous les enfants configurés."""

    def __init__(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        client: CabangaApiClient,
        students: list[dict],
    ) -> None:
        super().__init__(
            hass,
            _LOGGER,
            name=DOMAIN,
            update_interval=DEFAULT_SCAN_INTERVAL,
        )
        self.entry = entry
        self.client = client
        self.students = students  # [{"school_id": "ECOLE1", "id": "11111111", "name": "Prenom1"}, ...]

    async def _async_update_data(self) -> dict:
        today = date.today()
        date_from = today - timedelta(days=DIARY_DAYS_BEFORE)
        date_to = today + timedelta(days=DIARY_DAYS_AFTER)

        result: dict[str, dict] = {}

        try:
            for student in self.students:
                student_id = student["id"]
                school_id = student["school_id"]
                diary = await self.client.async_get_diary(
                    school_id, student_id, date_from, date_to
                )
                evaluations = await self.client.async_get_evaluations(
                    school_id, student_id, _current_school_year(today)
                )
                absences = await self.client.async_get_absences(school_id, student_id)
                early_departures = await self.client.async_get_early_departures(
                    school_id, student_id, _current_school_year(today)
                )
                remarks = await self.client.async_get_remarks(
                    school_id, student_id, _current_school_year(today)
                )
                try:
                    late_arrivals = await self.client.async_get_late_arrivals(
                        school_id, student_id, _current_school_year(today)
                    )
                except CabangaAuthError:
                    raise
                except CabangaApiError as err:
                    # Endpoint bêta non confirmé : ne doit pas casser le reste.
                    _LOGGER.debug("Arrivées tardives indisponibles : %s", err)
                    late_arrivals = []
                agenda = await self.client.async_get_agenda(school_id)
                result[student_id] = {
                    "name": student["name"],
                    "school_id": school_id,
                    "diary": diary,
                    "evaluations": evaluations,
                    "absences": absences,
                    "early_departures": early_departures,
                    "remarks": remarks,
                    "late_arrivals": late_arrivals,
                    "agenda": agenda,
                }
        except CabangaAuthError as err:
            # Signale à HA que cette entrée a besoin d'être ré-authentifiée :
            # déclenche automatiquement une notification + le bouton
            # "Ré-authentifier" sur l'intégration, sans perdre la config
            # existante (élèves, etc.) — voir config_flow.async_step_reauth.
            raise ConfigEntryAuthFailed(
                f"Session Cabanga expirée : {err}"
            ) from err
        except CabangaApiError as err:
            raise UpdateFailed(f"Erreur API Cabanga : {err}") from err

        # Note : la sauvegarde du refresh_token tourné se fait désormais
        # directement dans le client (callback on_token_rotated, cf. __init__),
        # au moment même de la rotation — y compris si le cycle échoue ensuite.
        return result
