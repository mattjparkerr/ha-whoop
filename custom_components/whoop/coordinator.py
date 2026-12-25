"""DataUpdateCoordinator for WHOOP with overnight home temperature correlation."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
import logging
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.storage import Store
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .api import WhoopApiClient, WhoopApiError, WhoopAuthError, WhoopSnapshot
from .const import (
    BACKFILL_DAYS,
    CONF_INCLUDE_NAPS,
    CONF_SCAN_INTERVAL,
    CONF_TEMP_ENTITY_ID,
    DEFAULT_SCAN_INTERVAL_MINUTES,
    DOMAIN,
    MAX_STORED_NIGHTS,
    SCORE_STATE_SCORED,
    STORAGE_KEY_PREFIX,
    STORAGE_VERSION,
)
from .correlation import (
    CorrelationSummary,
    NightlyRecord,
    TempWindowStats,
    analyze_correlations,
    compute_hourly_statistics_temp_stats,
    compute_time_weighted_temp_stats,
)

_LOGGER = logging.getLogger(__name__)


@dataclass(slots=True)
class WhoopCoordinatorData:
    """Data exposed by WhoopDataUpdateCoordinator to entities."""

    snapshot: WhoopSnapshot
    correlation: CorrelationSummary | None
    temp_entity_id: str | None


class WhoopDataUpdateCoordinator(DataUpdateCoordinator[WhoopCoordinatorData]):
    """Coordinate WHOOP API polling and overnight temperature correlation."""

    config_entry: ConfigEntry

    def __init__(
        self,
        hass: HomeAssistant,
        config_entry: ConfigEntry,
        client: WhoopApiClient,
    ) -> None:
        """Initialize the coordinator."""
        scan_minutes = config_entry.options.get(
            CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL_MINUTES
        )
        super().__init__(
            hass,
            _LOGGER,
            name=f"{DOMAIN}_{config_entry.entry_id}",
            update_interval=timedelta(minutes=scan_minutes),
            config_entry=config_entry,
        )
        self.client = client
        self._store: Store[dict[str, Any]] = Store(
            hass,
            STORAGE_VERSION,
            f"{STORAGE_KEY_PREFIX}_{config_entry.entry_id}",
        )
        self._history_loaded = False
        self._nightly_records: dict[str, NightlyRecord] = {}
        self._stored_temp_entity_id: str | None = None
        self._backfilled_days: int = 0

    @property
    def temp_entity_id(self) -> str | None:
        """Return the configured bedroom/home temperature entity ID, if any."""
        return self.config_entry.options.get(CONF_TEMP_ENTITY_ID)

    @property
    def include_naps(self) -> bool:
        """Return whether naps are included in the main sleep sensors."""
        return bool(self.config_entry.options.get(CONF_INCLUDE_NAPS, False))

    async def _async_ensure_history_loaded(self) -> None:
        """Load persisted nightly correlation history from HA Store."""
        if self._history_loaded:
            return
        raw = await self._store.async_load()
        if isinstance(raw, dict):
            self._stored_temp_entity_id = raw.get("temp_entity_id")
            self._backfilled_days = int(raw.get("backfilled_days", 0))
            for item in raw.get("records", []):
                try:
                    rec = NightlyRecord.from_dict(item)
                    self._nightly_records[rec.sleep_id] = rec
                except (KeyError, TypeError, ValueError):
                    continue
        self._history_loaded = True

    async def _async_save_history(self) -> None:
        """Persist trimmed nightly correlation history to HA Store."""
        ordered = sorted(
            self._nightly_records.values(), key=lambda r: r.sleep_end
        )[-MAX_STORED_NIGHTS:]
        self._nightly_records = {r.sleep_id: r for r in ordered}
        await self._store.async_save(
            {
                "temp_entity_id": self._stored_temp_entity_id,
                "backfilled_days": self._backfilled_days,
                "records": [r.to_dict() for r in ordered],
            }
        )

    async def _async_query_temp_history(
        self,
        entity_id: str,
        start_dt: datetime,
        end_dt: datetime,
    ) -> tuple[list[tuple[datetime, float]], str | None]:
        """Query Home Assistant Recorder for temperature states during a sleep window."""
        try:
            from homeassistant.components.recorder import get_instance
            from homeassistant.components.recorder.history import (
                state_changes_during_period,
            )
        except ImportError:
            _LOGGER.debug("Recorder component unavailable; skipping temp correlation")
            return [], None

        try:
            recorder = get_instance(self.hass)
        except KeyError:
            _LOGGER.debug("Recorder not initialized; skipping temp correlation")
            return [], None

        try:
            states_map = await recorder.async_add_executor_job(
                state_changes_during_period,
                self.hass,
                start_dt,
                end_dt,
                entity_id,
                False,  # no_attributes=False so we can read unit_of_measurement
                False,  # descending
                None,   # limit
                True,   # include_start_time_state
            )
        except Exception as err:  # noqa: BLE001
            _LOGGER.warning(
                "Failed querying Recorder history for %s: %s", entity_id, err
            )
            return [], None

        states = states_map.get(entity_id, [])
        samples: list[tuple[datetime, float]] = []
        unit: str | None = None

        for state in states:
            if unit is None:
                unit = state.attributes.get("unit_of_measurement")
            try:
                val = float(state.state)
            except (TypeError, ValueError):
                continue
            samples.append((state.last_updated, val))

        if unit is None:
            current_state = self.hass.states.get(entity_id)
            if current_state is not None:
                unit = current_state.attributes.get("unit_of_measurement")

        return samples, unit

    async def _async_query_temp_stats_for_window(
        self,
        entity_id: str,
        start_dt: datetime,
        end_dt: datetime,
    ) -> TempWindowStats | None:
        """Fetch temp stats from short-term Recorder states, falling back to long-term hourly stats."""
        samples, unit = await self._async_query_temp_history(entity_id, start_dt, end_dt)
        stats = compute_time_weighted_temp_stats(samples, start_dt, end_dt, unit=unit)
        if stats is not None:
            return stats

        # Fallback to HA long-term hourly statistics (covers 90+ days / full year)
        try:
            from homeassistant.components.recorder import get_instance
            from homeassistant.components.recorder.statistics import (
                statistics_during_period,
            )
            recorder = get_instance(self.hass)
        except (ImportError, KeyError):
            return None

        try:
            stats_map = await recorder.async_add_executor_job(
                statistics_during_period,
                self.hass,
                start_dt,
                end_dt,
                [entity_id],
                "hour",
                None,
                {"mean", "min", "max"},
            )
        except Exception as err:  # noqa: BLE001
            _LOGGER.warning(
                "Failed querying long-term statistics for %s: %s", entity_id, err
            )
            return None

        rows = stats_map.get(entity_id, [])
        if unit is None:
            current_state = self.hass.states.get(entity_id)
            if current_state is not None:
                unit = current_state.attributes.get("unit_of_measurement")

        return compute_hourly_statistics_temp_stats(rows, unit=unit)

    async def _async_update_temp_correlations(
        self,
        snapshot: WhoopSnapshot,
        temp_entity_id: str,
        *,
        mark_backfilled: bool = False,
    ) -> CorrelationSummary:
        """Correlate recent scored main sleeps with Recorder temperature history."""
        await self._async_ensure_history_loaded()

        # If the user switched to a different temperature sensor, reset cached history
        # and backfill cleanly against the new sensor.
        if (
            self._stored_temp_entity_id is not None
            and self._stored_temp_entity_id != temp_entity_id
        ):
            _LOGGER.info(
                "Temperature sensor changed (%s -> %s); rebuilding correlation history",
                self._stored_temp_entity_id,
                temp_entity_id,
            )
            self._nightly_records.clear()
            self._backfilled_days = 0
        self._stored_temp_entity_id = temp_entity_id

        # Index recoveries by sleep_id for fast pairing
        recovery_by_sleep: dict[str, dict[str, Any]] = {}
        for rec in snapshot.recoveries:
            if rec.get("score_state") == SCORE_STATE_SCORED and rec.get("sleep_id"):
                recovery_by_sleep[str(rec["sleep_id"])] = rec

        changed = False
        for sleep in snapshot.sleeps:
            if sleep.get("nap", False):
                continue
            if sleep.get("score_state") != SCORE_STATE_SCORED or not sleep.get("score"):
                continue

            sleep_id = str(sleep["id"])
            recovery = recovery_by_sleep.get(sleep_id)
            recovery_score_obj = (recovery or {}).get("score") or {}

            existing = self._nightly_records.get(sleep_id)
            # If we already have temperature stats AND recovery for this sleep, skip Recorder query
            if existing is not None and (
                existing.recovery_score is not None or not recovery_score_obj
            ):
                continue

            start_dt = dt_util.parse_datetime(sleep["start"])
            end_dt = dt_util.parse_datetime(sleep["end"])
            if start_dt is None or end_dt is None or end_dt <= start_dt:
                continue

            if existing is not None:
                # We already have the temp stats; just attach newly scored recovery
                existing.recovery_score = recovery_score_obj.get("recovery_score")
                existing.hrv_rmssd_milli = recovery_score_obj.get("hrv_rmssd_milli")
                existing.resting_heart_rate = recovery_score_obj.get("resting_heart_rate")
                changed = True
                continue

            stats = await self._async_query_temp_stats_for_window(
                temp_entity_id, start_dt, end_dt
            )
            if stats is None:
                continue

            score = sleep["score"]
            stages = score.get("stage_summary") or {}
            light_ms = stages.get("total_light_sleep_time_milli") or 0
            deep_ms = stages.get("total_slow_wave_sleep_time_milli") or 0
            rem_ms = stages.get("total_rem_sleep_time_milli") or 0
            total_sleep_h = round((light_ms + deep_ms + rem_ms) / 3_600_000, 2)

            local_end = dt_util.as_local(end_dt)
            self._nightly_records[sleep_id] = NightlyRecord(
                sleep_id=sleep_id,
                date=local_end.date().isoformat(),
                sleep_start=sleep["start"],
                sleep_end=sleep["end"],
                avg_temp=stats.avg_temp,
                min_temp=stats.min_temp,
                max_temp=stats.max_temp,
                temp_unit=stats.unit,
                sample_count=stats.sample_count,
                recovery_score=recovery_score_obj.get("recovery_score"),
                sleep_performance=score.get("sleep_performance_percentage"),
                sleep_efficiency=score.get("sleep_efficiency_percentage"),
                hrv_rmssd_milli=recovery_score_obj.get("hrv_rmssd_milli"),
                resting_heart_rate=recovery_score_obj.get("resting_heart_rate"),
                deep_sleep_minutes=round(deep_ms / 60_000, 1),
                rem_sleep_minutes=round(rem_ms / 60_000, 1),
                total_sleep_hours=total_sleep_h,
            )
            changed = True

        if mark_backfilled and self._backfilled_days < BACKFILL_DAYS:
            self._backfilled_days = BACKFILL_DAYS
            changed = True

        if changed:
            await self._async_save_history()

        return analyze_correlations(list(self._nightly_records.values()))

    async def _async_update_data(self) -> WhoopCoordinatorData:
        """Fetch latest data from WHOOP API v2 and update correlations."""
        temp_entity_id = self.temp_entity_id
        needs_backfill = False

        if temp_entity_id:
            await self._async_ensure_history_loaded()
            sensor_changed = (
                self._stored_temp_entity_id is not None
                and self._stored_temp_entity_id != temp_entity_id
            )
            needs_backfill = sensor_changed or self._backfilled_days < BACKFILL_DAYS

        history_start: str | None = None
        history_max_records: int | None = None
        if needs_backfill:
            start_dt = dt_util.utcnow() - timedelta(days=BACKFILL_DAYS)
            history_start = start_dt.strftime("%Y-%m-%dT%H:%M:%S.000Z")
            history_max_records = BACKFILL_DAYS + 30  # headroom for naps

        try:
            snapshot = await self.client.async_get_snapshot(
                limit=5,
                include_naps=self.include_naps,
                history_start=history_start,
                history_max_records=history_max_records,
            )
        except WhoopAuthError as err:
            raise ConfigEntryAuthFailed(
                "WHOOP authentication expired; please re-authenticate."
            ) from err
        except WhoopApiError as err:
            raise UpdateFailed(f"Error communicating with WHOOP API: {err}") from err

        correlation: CorrelationSummary | None = None
        if temp_entity_id:
            correlation = await self._async_update_temp_correlations(
                snapshot, temp_entity_id, mark_backfilled=needs_backfill
            )

        return WhoopCoordinatorData(
            snapshot=snapshot,
            correlation=correlation,
            temp_entity_id=temp_entity_id,
        )
