"""Async client for the WHOOP Developer API v2."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Protocol

import aiohttp

from .const import API_BASE_URL, SCORE_STATE_SCORED


class WhoopApiError(Exception):
    """Base exception for WHOOP API errors."""


class WhoopAuthError(WhoopApiError):
    """Raised when WHOOP rejects authentication (401/403)."""


class WhoopRateLimitError(WhoopApiError):
    """Raised when WHOOP rate-limits requests (429)."""


class OAuthRequestSession(Protocol):
    """Protocol matching Home Assistant's OAuth2Session.async_request."""

    async def async_request(
        self, method: str, url: str, **kwargs: Any
    ) -> aiohttp.ClientResponse: ...


@dataclass(slots=True)
class WhoopSnapshot:
    """Normalized snapshot of the latest WHOOP API v2 data."""

    profile: dict[str, Any]
    latest_recovery: dict[str, Any] | None
    latest_sleep: dict[str, Any] | None
    latest_cycle: dict[str, Any] | None
    recoveries: list[dict[str, Any]]
    sleeps: list[dict[str, Any]]
    cycles: list[dict[str, Any]]


async def _parse_response(resp: aiohttp.ClientResponse) -> dict[str, Any]:
    """Validate an HTTP response from WHOOP and decode JSON."""
    if resp.status in (401, 403):
        text = await resp.text()
        raise WhoopAuthError(f"WHOOP auth failed ({resp.status}): {text}")
    if resp.status == 429:
        raise WhoopRateLimitError("WHOOP API rate limit exceeded (429)")
    if resp.status >= 400:
        text = await resp.text()
        raise WhoopApiError(f"WHOOP API error ({resp.status}): {text}")
    return await resp.json()


async def async_fetch_profile_with_token(
    session: aiohttp.ClientSession, access_token: str
) -> dict[str, Any]:
    """Fetch basic user profile directly using an access token (used in config flow)."""
    url = f"{API_BASE_URL}/user/profile/basic"
    headers = {"Authorization": f"Bearer {access_token}"}
    try:
        async with session.get(url, headers=headers, timeout=aiohttp.ClientTimeout(total=15)) as resp:
            return await _parse_response(resp)
    except aiohttp.ClientError as err:
        raise WhoopApiError(f"Connection error fetching WHOOP profile: {err}") from err


def _record_sort_key(record: dict[str, Any]) -> str:
    """Return an ISO-8601 timestamp key for sorting WHOOP records newest-first."""
    return str(
        record.get("end")
        or record.get("created_at")
        or record.get("start")
        or record.get("updated_at")
        or ""
    )


def select_latest_scored(records: list[dict[str, Any]]) -> dict[str, Any] | None:
    """Return the most recent SCORED record, falling back to the newest record."""
    if not records:
        return None
    ordered = sorted(records, key=_record_sort_key, reverse=True)
    for record in ordered:
        if record.get("score_state") == SCORE_STATE_SCORED and record.get("score"):
            return record
    return ordered[0]


def select_latest_sleep(
    records: list[dict[str, Any]], *, include_naps: bool = False
) -> dict[str, Any] | None:
    """Return the most recent scored sleep record (filtering naps unless enabled)."""
    filtered = records if include_naps else [r for r in records if not r.get("nap", False)]
    if not filtered:
        return None
    return select_latest_scored(filtered)


class WhoopApiClient:
    """Async client for WHOOP Developer API v2 backed by HA OAuth2Session."""

    def __init__(self, oauth_session: OAuthRequestSession) -> None:
        """Initialize the WHOOP API client."""
        self._oauth_session = oauth_session

    async def _get(
        self, path: str, params: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        """Perform an authenticated GET request against WHOOP API v2."""
        url = f"{API_BASE_URL}{path}"
        try:
            resp = await self._oauth_session.async_request(
                "GET",
                url,
                params=params,
                timeout=aiohttp.ClientTimeout(total=20),
            )
            return await _parse_response(resp)
        except WhoopApiError:
            raise
        except aiohttp.ClientError as err:
            raise WhoopApiError(f"Network error calling WHOOP {path}: {err}") from err

    async def async_get_profile(self) -> dict[str, Any]:
        """GET /developer/v2/user/profile/basic."""
        return await self._get("/user/profile/basic")

    async def async_get_recoveries(
        self,
        limit: int = 10,
        *,
        start: str | None = None,
        max_records: int | None = None,
    ) -> list[dict[str, Any]]:
        """GET /developer/v2/recovery (supports cursor pagination when max_records is set)."""
        return await self._get_paginated(
            "/recovery", limit=limit, start=start, max_records=max_records
        )

    async def async_get_sleeps(
        self,
        limit: int = 10,
        *,
        start: str | None = None,
        max_records: int | None = None,
    ) -> list[dict[str, Any]]:
        """GET /developer/v2/activity/sleep (supports cursor pagination when max_records is set)."""
        return await self._get_paginated(
            "/activity/sleep", limit=limit, start=start, max_records=max_records
        )

    async def async_get_cycles(self, limit: int = 10) -> list[dict[str, Any]]:
        """GET /developer/v2/cycle."""
        data = await self._get("/cycle", params={"limit": limit})
        return list(data.get("records") or [])

    async def _get_paginated(
        self,
        path: str,
        *,
        limit: int = 10,
        start: str | None = None,
        max_records: int | None = None,
    ) -> list[dict[str, Any]]:
        """Fetch one or multiple pages from a WHOOP v2 collection endpoint."""
        page_limit = min(max(1, limit), 25)
        target_max = max_records if max_records is not None else page_limit
        records: list[dict[str, Any]] = []
        next_token: str | None = None
        max_pages = 20  # Safety cap

        for _ in range(max_pages):
            params: dict[str, Any] = {"limit": page_limit}
            if start:
                params["start"] = start
            if next_token:
                params["nextToken"] = next_token

            data = await self._get(path, params=params)
            batch = list(data.get("records") or [])
            records.extend(batch)

            next_token = data.get("next_token")
            if not next_token or len(records) >= target_max or not batch:
                break

        return records[:target_max]

    async def async_get_snapshot(
        self,
        *,
        limit: int = 10,
        include_naps: bool = False,
        history_start: str | None = None,
        history_max_records: int | None = None,
    ) -> WhoopSnapshot:
        """Fetch profile, recovery, sleep, and cycle data in one batch."""
        profile = await self.async_get_profile()
        recoveries = await self.async_get_recoveries(
            limit=25 if history_max_records else limit,
            start=history_start,
            max_records=history_max_records,
        )
        sleeps = await self.async_get_sleeps(
            limit=25 if history_max_records else limit,
            start=history_start,
            max_records=history_max_records,
        )
        cycles = await self.async_get_cycles(limit=min(limit, 10))

        return WhoopSnapshot(
            profile=profile,
            latest_recovery=select_latest_scored(recoveries),
            latest_sleep=select_latest_sleep(sleeps, include_naps=include_naps),
            latest_cycle=select_latest_scored(cycles),
            recoveries=recoveries,
            sleeps=sleeps,
            cycles=cycles,
        )
