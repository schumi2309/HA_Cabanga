"""Client API pour Cabanga (login.scolares.be / api.scolares.be)."""
from __future__ import annotations

import base64
import json
import logging
from datetime import date, datetime
from typing import Any, Callable

import aiohttp

from .const import API_BASE_URL, CLIENT_ID, TOKEN_URL

_LOGGER = logging.getLogger(__name__)


class CabangaAuthError(Exception):
    """Levée quand le refresh token est invalide/expiré (nécessite une reconnexion manuelle)."""


class CabangaApiError(Exception):
    """Levée pour toute autre erreur API."""


def _jwt_claims(token: str) -> dict:
    """Décode (sans vérifier la signature) le payload d'un JWT, pour diagnostic.

    Ne renvoie que des métadonnées non sensibles ; ne lève jamais.
    """
    try:
        payload_b64 = token.split(".")[1]
        payload_b64 += "=" * (-len(payload_b64) % 4)
        claims = json.loads(base64.urlsafe_b64decode(payload_b64))
        return claims if isinstance(claims, dict) else {}
    except Exception:  # noqa: BLE001 - diagnostic uniquement
        return {}


def _fmt_ts(ts: Any) -> str:
    try:
        return datetime.fromtimestamp(int(ts)).strftime("%Y-%m-%d %H:%M:%S")
    except Exception:  # noqa: BLE001
        return "?"


async def _keycloak_error(resp: aiohttp.ClientResponse) -> str:
    """Extrait la raison du refus renvoyée par Keycloak (error / error_description)."""
    try:
        text = await resp.text()
    except Exception:  # noqa: BLE001
        return "?"
    try:
        body = json.loads(text)
        error = body.get("error", "?")
        desc = body.get("error_description")
        return f"{error} — {desc}" if desc else str(error)
    except Exception:  # noqa: BLE001
        return text[:200] or "?"


class CabangaApiClient:
    """Petit wrapper autour de l'API Cabanga.

    L'authentification se fait exclusivement via refresh_token (obtenu
    manuellement une première fois, cf. README) car le login initial est
    protégé par un Cloudflare Turnstile impossible à automatiser.
    """

    def __init__(
        self,
        session: aiohttp.ClientSession,
        refresh_token: str,
        on_token_rotated: Callable[[str], None] | None = None,
    ) -> None:
        self._session = session
        self._refresh_token = refresh_token
        self._access_token: str | None = None
        # Appelé immédiatement après chaque rotation du refresh_token, pour que
        # l'appelant le persiste sans attendre la fin d'un cycle complet.
        self._on_token_rotated = on_token_rotated

    @property
    def refresh_token(self) -> str:
        """Retourne le refresh_token courant (peut changer à chaque refresh)."""
        return self._refresh_token

    async def async_refresh_access_token(self) -> None:
        """Échange le refresh_token contre un nouvel access_token.

        Keycloak fait tourner (rotate) le refresh_token à chaque appel : on
        garde donc systématiquement le nouveau pour le prochain cycle.
        """
        data = {
            "grant_type": "refresh_token",
            "client_id": CLIENT_ID,
            "refresh_token": self._refresh_token,
        }
        async with self._session.post(TOKEN_URL, data=data) as resp:
            if resp.status == 400 or resp.status == 401:
                reason = await _keycloak_error(resp)
                old = _jwt_claims(self._refresh_token)
                raise CabangaAuthError(
                    f"Refresh token rejeté (status {resp.status}, raison Keycloak : "
                    f"{reason}) — token émis le {_fmt_ts(old.get('iat'))}, "
                    f"valable jusqu'au {_fmt_ts(old.get('exp'))}, "
                    f"session {str(old.get('sid') or old.get('session_state') or '?')[:8]} — "
                    "il faut probablement en capturer un nouveau manuellement."
                )
            if resp.status != 200:
                text = await resp.text()
                raise CabangaApiError(f"Erreur token refresh ({resp.status}): {text}")
            payload = await resp.json()

        self._access_token = payload["access_token"]
        claims = _jwt_claims(payload.get("refresh_token", ""))
        _LOGGER.info(
            "Token Cabanga renouvelé : access_token %ss, refresh_token %ss "
            "(expire le %s), type %s, session %s, session démarrée le %s",
            payload.get("expires_in", "?"),
            payload.get("refresh_expires_in", "?"),
            _fmt_ts(claims.get("exp")),
            claims.get("typ", "?"),
            str(claims.get("sid") or claims.get("session_state") or "?")[:8],
            _fmt_ts(claims.get("auth_time")) if claims.get("auth_time") else "?",
        )
        # Le refresh_token change à chaque rotation : l'ancien est désormais
        # consommé côté Keycloak. On met à jour la référence locale ET on
        # prévient l'appelant tout de suite, avant toute autre requête qui
        # pourrait échouer et empêcher la sauvegarde.
        new_token = payload.get("refresh_token", self._refresh_token)
        if new_token != self._refresh_token:
            self._refresh_token = new_token
            if self._on_token_rotated is not None:
                try:
                    self._on_token_rotated(new_token)
                except Exception:  # noqa: BLE001 - ne jamais casser le refresh
                    _LOGGER.exception("Échec de la sauvegarde du refresh_token")

    async def _authed_get(self, url: str, params: dict | None = None) -> Any:
        if self._access_token is None:
            await self.async_refresh_access_token()

        headers = {"Authorization": f"Bearer {self._access_token}"}
        async with self._session.get(url, headers=headers, params=params) as resp:
            if resp.status == 401:
                # Access token expiré en cours de route -> on retente une fois
                await self.async_refresh_access_token()
                headers = {"Authorization": f"Bearer {self._access_token}"}
                async with self._session.get(url, headers=headers, params=params) as retry_resp:
                    if retry_resp.status != 200:
                        text = await retry_resp.text()
                        raise CabangaApiError(f"Erreur API ({retry_resp.status}): {text}")
                    return await retry_resp.json()
            if resp.status != 200:
                text = await resp.text()
                raise CabangaApiError(f"Erreur API ({resp.status}): {text}")
            return await resp.json()

    async def async_get_diary(
        self, school_id: str, student_id: str, date_from: date, date_to: date
    ) -> list[dict]:
        """Journal de classe + devoirs pour un élève sur une plage de dates."""
        url = f"{API_BASE_URL}/schools/{school_id}/students/{student_id}/diary"
        params = {
            "from": date_from.isoformat(),
            "to": date_to.isoformat(),
        }
        return await self._authed_get(url, params)

    async def async_get_evaluations(
        self, school_id: str, student_id: str, year: int
    ) -> list[dict]:
        """Évaluations (notes) pour un élève sur une année scolaire donnée."""
        url = f"{API_BASE_URL}/schools/{school_id}/students/{student_id}/evaluations"
        params = {"year": year}
        return await self._authed_get(url, params)

    async def async_get_absences(self, school_id: str, student_id: str) -> list[dict]:
        """Absences légales pour un élève.

        Structure JSON non confirmée à ce jour (jamais observée avec des
        données réelles) : aucun élève testé n'avait d'absence enregistrée.
        L'appelant doit traiter le résultat de façon générique.
        """
        url = f"{API_BASE_URL}/schools/{school_id}/students/{student_id}/legalAbsences"
        return await self._authed_get(url)

    async def async_get_early_departures(
        self, school_id: str, student_id: str, year: int
    ) -> list[dict]:
        """Retours anticipés (sorties avant l'heure) pour un élève."""
        url = f"{API_BASE_URL}/schools/{school_id}/students/{student_id}/earlyDepartures"
        params = {"year": year}
        return await self._authed_get(url, params)

    async def async_get_remarks(
        self, school_id: str, student_id: str, year: int
    ) -> list[dict]:
        """Remarques (notes dans le journal de classe) pour un élève."""
        url = f"{API_BASE_URL}/schools/{school_id}/students/{student_id}/remarks"
        params = {"year": year}
        return await self._authed_get(url, params)

    async def async_get_late_arrivals(
        self, school_id: str, student_id: str, year: int
    ) -> list[dict]:
        """Arrivées tardives pour un élève.

        BÊTA : l'endpoint (`lateArrivals`) est déduit par analogie avec
        `earlyDepartures` et n'a pas encore été confirmé avec des données
        réelles. Si l'appel échoue, l'appelant doit l'ignorer.
        """
        url = f"{API_BASE_URL}/schools/{school_id}/students/{student_id}/lateArrivals"
        params = {"year": year}
        return await self._authed_get(url, params)

    async def async_get_agenda(self, school_id: str) -> list[dict]:
        """Agenda/calendrier scolaire officiel (au niveau école, pas par élève).

        Renvoie l'année complète en un seul appel (pas de pagination/dates
        en paramètre observée) : rentrées, bulletins, conseils de classe,
        réunions de parents, congés pédagogiques, etc.
        """
        url = f"{API_BASE_URL}/schools/{school_id}/agenda/activities"
        return await self._authed_get(url)
