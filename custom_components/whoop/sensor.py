"""Sensor platform for the WHOOP integration."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import PERCENTAGE, UnitOfEnergy, UnitOfTemperature, UnitOfTime
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from . import WhoopConfigEntry
from .const import DOMAIN
from .coordinator import WhoopCoordinatorData, WhoopDataUpdateCoordinator

MS_PER_HOUR = 3_600_000.0
MS_PER_MINUTE = 60_000.0


def _ms_to_hours(value: Any) -> float | None:
    if value is None:
        return None
    return round(float(value) / MS_PER_HOUR, 2)


def _ms_to_minutes(value: Any) -> float | None:
    if value is None:
        return None
    return round(float(value) / MS_PER_MINUTE, 1)


def _recovery_score_obj(data: WhoopCoordinatorData) -> dict[str, Any]:
    rec = data.snapshot.latest_recovery or {}
    return rec.get("score") or {}


def _sleep_score_obj(data: WhoopCoordinatorData) -> dict[str, Any]:
    slp = data.snapshot.latest_sleep or {}
    return slp.get("score") or {}


def _sleep_stages(data: WhoopCoordinatorData) -> dict[str, Any]:
    return _sleep_score_obj(data).get("stage_summary") or {}


def _sleep_needed(data: WhoopCoordinatorData) -> dict[str, Any]:
    return _sleep_score_obj(data).get("sleep_needed") or {}


def _cycle_score_obj(data: WhoopCoordinatorData) -> dict[str, Any]:
    cyc = data.snapshot.latest_cycle or {}
    return cyc.get("score") or {}


def _recovery_zone(score: float | None) -> str | None:
    if score is None:
        return None
    if score >= 67:
        return "green"
    if score >= 34:
        return "yellow"
    return "red"


def _total_sleep_hours(data: WhoopCoordinatorData) -> float | None:
    stages = _sleep_stages(data)
    if not stages:
        return None
    light = stages.get("total_light_sleep_time_milli") or 0
    deep = stages.get("total_slow_wave_sleep_time_milli") or 0
    rem = stages.get("total_rem_sleep_time_milli") or 0
    return round((light + deep + rem) / MS_PER_HOUR, 2)


def _total_sleep_needed_hours(data: WhoopCoordinatorData) -> float | None:
    needed = _sleep_needed(data)
    if not needed or needed.get("baseline_milli") is None:
        return None
    total_ms = (
        (needed.get("baseline_milli") or 0)
        + (needed.get("need_from_sleep_debt_milli") or 0)
        + (needed.get("need_from_recent_strain_milli") or 0)
        + (needed.get("need_from_recent_nap_milli") or 0)
    )
    return round(max(0.0, total_ms) / MS_PER_HOUR, 2)


@dataclass(frozen=True, kw_only=True)
class WhoopSensorEntityDescription(SensorEntityDescription):
    """Describes a WHOOP sensor entity."""

    value_fn: Callable[[WhoopCoordinatorData], Any]
    attrs_fn: Callable[[WhoopCoordinatorData], dict[str, Any]] | None = None
    unit_fn: Callable[[WhoopCoordinatorData], str | None] | None = None
    requires_temp_entity: bool = False


SENSOR_DESCRIPTIONS: tuple[WhoopSensorEntityDescription, ...] = (
    # --- Recovery ---
    WhoopSensorEntityDescription(
        key="recovery_score",
        translation_key="recovery_score",
        native_unit_of_measurement=PERCENTAGE,
        state_class=SensorStateClass.MEASUREMENT,
        icon="mdi:heart-pulse",
        value_fn=lambda d: _recovery_score_obj(d).get("recovery_score"),
        attrs_fn=lambda d: {
            "zone": _recovery_zone(_recovery_score_obj(d).get("recovery_score")),
            "score_state": (d.snapshot.latest_recovery or {}).get("score_state"),
            "user_calibrating": _recovery_score_obj(d).get("user_calibrating"),
            "cycle_id": (d.snapshot.latest_recovery or {}).get("cycle_id"),
            "sleep_id": (d.snapshot.latest_recovery or {}).get("sleep_id"),
            "updated_at": (d.snapshot.latest_recovery or {}).get("updated_at"),
        },
    ),
    WhoopSensorEntityDescription(
        key="hrv_rmssd",
        translation_key="hrv_rmssd",
        native_unit_of_measurement="ms",
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=1,
        icon="mdi:waveform",
        value_fn=lambda d: (
            round(float(v), 1)
            if (v := _recovery_score_obj(d).get("hrv_rmssd_milli")) is not None
            else None
        ),
    ),
    WhoopSensorEntityDescription(
        key="resting_heart_rate",
        translation_key="resting_heart_rate",
        native_unit_of_measurement="bpm",
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=0,
        icon="mdi:heart",
        value_fn=lambda d: _recovery_score_obj(d).get("resting_heart_rate"),
    ),
    WhoopSensorEntityDescription(
        key="spo2",
        translation_key="spo2",
        native_unit_of_measurement=PERCENTAGE,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=1,
        icon="mdi:water-percent",
        value_fn=lambda d: (
            round(float(v), 1)
            if (v := _recovery_score_obj(d).get("spo2_percentage")) is not None
            else None
        ),
    ),
    WhoopSensorEntityDescription(
        key="skin_temperature",
        translation_key="skin_temperature",
        device_class=SensorDeviceClass.TEMPERATURE,
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=1,
        icon="mdi:thermometer",
        value_fn=lambda d: (
            round(float(v), 2)
            if (v := _recovery_score_obj(d).get("skin_temp_celsius")) is not None
            else None
        ),
    ),
    # --- Sleep ---
    WhoopSensorEntityDescription(
        key="sleep_performance",
        translation_key="sleep_performance",
        native_unit_of_measurement=PERCENTAGE,
        state_class=SensorStateClass.MEASUREMENT,
        icon="mdi:sleep",
        value_fn=lambda d: _sleep_score_obj(d).get("sleep_performance_percentage"),
        attrs_fn=lambda d: {
            "sleep_id": (d.snapshot.latest_sleep or {}).get("id"),
            "start": (d.snapshot.latest_sleep or {}).get("start"),
            "end": (d.snapshot.latest_sleep or {}).get("end"),
            "nap": (d.snapshot.latest_sleep or {}).get("nap"),
            "score_state": (d.snapshot.latest_sleep or {}).get("score_state"),
            "disturbance_count": _sleep_stages(d).get("disturbance_count"),
            "sleep_cycle_count": _sleep_stages(d).get("sleep_cycle_count"),
        },
    ),
    WhoopSensorEntityDescription(
        key="sleep_efficiency",
        translation_key="sleep_efficiency",
        native_unit_of_measurement=PERCENTAGE,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=1,
        icon="mdi:bed-clock",
        value_fn=lambda d: (
            round(float(v), 1)
            if (v := _sleep_score_obj(d).get("sleep_efficiency_percentage")) is not None
            else None
        ),
    ),
    WhoopSensorEntityDescription(
        key="sleep_consistency",
        translation_key="sleep_consistency",
        native_unit_of_measurement=PERCENTAGE,
        state_class=SensorStateClass.MEASUREMENT,
        icon="mdi:calendar-check",
        value_fn=lambda d: _sleep_score_obj(d).get("sleep_consistency_percentage"),
    ),
    WhoopSensorEntityDescription(
        key="respiratory_rate",
        translation_key="respiratory_rate",
        native_unit_of_measurement="breaths/min",
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=1,
        icon="mdi:lungs",
        value_fn=lambda d: (
            round(float(v), 2)
            if (v := _sleep_score_obj(d).get("respiratory_rate")) is not None
            else None
        ),
    ),
    WhoopSensorEntityDescription(
        key="sleep_duration",
        translation_key="sleep_duration",
        native_unit_of_measurement=UnitOfTime.HOURS,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=2,
        icon="mdi:bed",
        value_fn=_total_sleep_hours,
        attrs_fn=lambda d: {
            "total_in_bed_hours": _ms_to_hours(
                _sleep_stages(d).get("total_in_bed_time_milli")
            ),
            "light_sleep_hours": _ms_to_hours(
                _sleep_stages(d).get("total_light_sleep_time_milli")
            ),
            "deep_sleep_hours": _ms_to_hours(
                _sleep_stages(d).get("total_slow_wave_sleep_time_milli")
            ),
            "rem_sleep_hours": _ms_to_hours(
                _sleep_stages(d).get("total_rem_sleep_time_milli")
            ),
            "awake_minutes": _ms_to_minutes(
                _sleep_stages(d).get("total_awake_time_milli")
            ),
            "disturbance_count": _sleep_stages(d).get("disturbance_count"),
            "sleep_cycle_count": _sleep_stages(d).get("sleep_cycle_count"),
        },
    ),
    WhoopSensorEntityDescription(
        key="light_sleep",
        translation_key="light_sleep",
        native_unit_of_measurement=UnitOfTime.HOURS,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=2,
        icon="mdi:weather-night",
        value_fn=lambda d: _ms_to_hours(
            _sleep_stages(d).get("total_light_sleep_time_milli")
        ),
    ),
    WhoopSensorEntityDescription(
        key="deep_sleep",
        translation_key="deep_sleep",
        native_unit_of_measurement=UnitOfTime.HOURS,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=2,
        icon="mdi:power-sleep",
        value_fn=lambda d: _ms_to_hours(
            _sleep_stages(d).get("total_slow_wave_sleep_time_milli")
        ),
    ),
    WhoopSensorEntityDescription(
        key="rem_sleep",
        translation_key="rem_sleep",
        native_unit_of_measurement=UnitOfTime.HOURS,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=2,
        icon="mdi:brain",
        value_fn=lambda d: _ms_to_hours(
            _sleep_stages(d).get("total_rem_sleep_time_milli")
        ),
    ),
    WhoopSensorEntityDescription(
        key="awake_time",
        translation_key="awake_time",
        native_unit_of_measurement=UnitOfTime.MINUTES,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=0,
        icon="mdi:eye-outline",
        value_fn=lambda d: _ms_to_minutes(
            _sleep_stages(d).get("total_awake_time_milli")
        ),
    ),
    WhoopSensorEntityDescription(
        key="sleep_needed",
        translation_key="sleep_needed",
        native_unit_of_measurement=UnitOfTime.HOURS,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=2,
        icon="mdi:clock-outline",
        value_fn=_total_sleep_needed_hours,
        attrs_fn=lambda d: {
            "baseline_hours": _ms_to_hours(_sleep_needed(d).get("baseline_milli")),
            "debt_hours": _ms_to_hours(
                _sleep_needed(d).get("need_from_sleep_debt_milli")
            ),
            "strain_hours": _ms_to_hours(
                _sleep_needed(d).get("need_from_recent_strain_milli")
            ),
            "nap_offset_hours": _ms_to_hours(
                _sleep_needed(d).get("need_from_recent_nap_milli")
            ),
        },
    ),
    WhoopSensorEntityDescription(
        key="sleep_debt",
        translation_key="sleep_debt",
        native_unit_of_measurement=UnitOfTime.HOURS,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=2,
        icon="mdi:sleep-off",
        value_fn=lambda d: _ms_to_hours(
            _sleep_needed(d).get("need_from_sleep_debt_milli")
        ),
    ),
    # --- Daily Cycle & Strain ---
    WhoopSensorEntityDescription(
        key="day_strain",
        translation_key="day_strain",
        native_unit_of_measurement="strain",
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=1,
        icon="mdi:fire",
        value_fn=lambda d: (
            round(float(v), 2)
            if (v := _cycle_score_obj(d).get("strain")) is not None
            else None
        ),
        attrs_fn=lambda d: {
            "cycle_id": (d.snapshot.latest_cycle or {}).get("id"),
            "start": (d.snapshot.latest_cycle or {}).get("start"),
            "end": (d.snapshot.latest_cycle or {}).get("end"),
            "score_state": (d.snapshot.latest_cycle or {}).get("score_state"),
            "step_count": (d.snapshot.latest_cycle or {}).get("step_count"),
        },
    ),
    WhoopSensorEntityDescription(
        key="energy_burned",
        translation_key="energy_burned",
        device_class=SensorDeviceClass.ENERGY,
        native_unit_of_measurement=UnitOfEnergy.KILO_JOULE,
        state_class=SensorStateClass.TOTAL,
        suggested_display_precision=0,
        icon="mdi:lightning-bolt",
        value_fn=lambda d: (
            round(float(v), 1)
            if (v := _cycle_score_obj(d).get("kilojoule")) is not None
            else None
        ),
        attrs_fn=lambda d: {
            "kcal": (
                round(float(v) / 4.184, 0)
                if (v := _cycle_score_obj(d).get("kilojoule")) is not None
                else None
            ),
        },
    ),
    WhoopSensorEntityDescription(
        key="cycle_avg_heart_rate",
        translation_key="cycle_avg_heart_rate",
        native_unit_of_measurement="bpm",
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=0,
        icon="mdi:heart-outline",
        value_fn=lambda d: _cycle_score_obj(d).get("average_heart_rate"),
    ),
    WhoopSensorEntityDescription(
        key="cycle_max_heart_rate",
        translation_key="cycle_max_heart_rate",
        native_unit_of_measurement="bpm",
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=0,
        icon="mdi:heart-flash",
        value_fn=lambda d: _cycle_score_obj(d).get("max_heart_rate"),
    ),
    # --- Overnight Home Temperature vs. Sleep & Recovery Correlation ---
    WhoopSensorEntityDescription(
        key="sleep_environment_avg_temp",
        translation_key="sleep_environment_avg_temp",
        device_class=SensorDeviceClass.TEMPERATURE,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=1,
        icon="mdi:home-thermometer",
        requires_temp_entity=True,
        value_fn=lambda d: (
            d.correlation.latest_night.avg_temp
            if d.correlation and d.correlation.latest_night
            else None
        ),
        unit_fn=lambda d: d.correlation.temp_unit if d.correlation else None,
        attrs_fn=lambda d: (
            {
                "source_entity": d.temp_entity_id,
                "min_temp": d.correlation.latest_night.min_temp,
                "max_temp": d.correlation.latest_night.max_temp,
                "sample_count": d.correlation.latest_night.sample_count,
                "sleep_date": d.correlation.latest_night.date,
                "sleep_start": d.correlation.latest_night.sleep_start,
                "sleep_end": d.correlation.latest_night.sleep_end,
                "nights_tracked": d.correlation.nights_tracked,
            }
            if d.correlation and d.correlation.latest_night
            else {"source_entity": d.temp_entity_id, "nights_tracked": 0}
        ),
    ),
    WhoopSensorEntityDescription(
        key="temp_recovery_correlation",
        translation_key="temp_recovery_correlation",
        native_unit_of_measurement="r",
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=2,
        icon="mdi:chart-scatter-plot",
        requires_temp_entity=True,
        value_fn=lambda d: d.correlation.temp_recovery_r if d.correlation else None,
        attrs_fn=lambda d: (
            {
                "source_entity": d.temp_entity_id,
                "interpretation": d.correlation.temp_recovery_interpretation,
                "nights_tracked": d.correlation.nights_tracked,
                "temp_hrv_r": d.correlation.temp_hrv_r,
                "optimal_temp": (
                    d.correlation.optimal_for_recovery.optimal_avg
                    if d.correlation.optimal_for_recovery
                    else None
                ),
                "optimal_temp_range": (
                    f"{d.correlation.optimal_for_recovery.range_low}–"
                    f"{d.correlation.optimal_for_recovery.range_high} "
                    f"{d.correlation.temp_unit or ''}".strip()
                    if d.correlation.optimal_for_recovery
                    else None
                ),
                "recent_nights": d.correlation.recent_nights,
            }
            if d.correlation
            else {"source_entity": d.temp_entity_id}
        ),
    ),
    WhoopSensorEntityDescription(
        key="temp_sleep_correlation",
        translation_key="temp_sleep_correlation",
        native_unit_of_measurement="r",
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=2,
        icon="mdi:chart-line",
        requires_temp_entity=True,
        value_fn=lambda d: (
            d.correlation.temp_sleep_performance_r if d.correlation else None
        ),
        attrs_fn=lambda d: (
            {
                "source_entity": d.temp_entity_id,
                "interpretation": d.correlation.temp_sleep_performance_interpretation,
                "nights_tracked": d.correlation.nights_tracked,
                "optimal_temp": (
                    d.correlation.optimal_for_sleep.optimal_avg
                    if d.correlation.optimal_for_sleep
                    else None
                ),
                "optimal_temp_range": (
                    f"{d.correlation.optimal_for_sleep.range_low}–"
                    f"{d.correlation.optimal_for_sleep.range_high} "
                    f"{d.correlation.temp_unit or ''}".strip()
                    if d.correlation.optimal_for_sleep
                    else None
                ),
                "recent_nights": d.correlation.recent_nights,
            }
            if d.correlation
            else {"source_entity": d.temp_entity_id}
        ),
    ),
    WhoopSensorEntityDescription(
        key="optimal_sleep_temp",
        translation_key="optimal_sleep_temp",
        device_class=SensorDeviceClass.TEMPERATURE,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=1,
        icon="mdi:thermometer-check",
        requires_temp_entity=True,
        value_fn=lambda d: (
            d.correlation.optimal_for_recovery.optimal_avg
            if d.correlation and d.correlation.optimal_for_recovery
            else None
        ),
        unit_fn=lambda d: d.correlation.temp_unit if d.correlation else None,
        attrs_fn=lambda d: (
            {
                "source_entity": d.temp_entity_id,
                "nights_tracked": d.correlation.nights_tracked,
                "recovery_range_low": (
                    d.correlation.optimal_for_recovery.range_low
                    if d.correlation.optimal_for_recovery
                    else None
                ),
                "recovery_range_high": (
                    d.correlation.optimal_for_recovery.range_high
                    if d.correlation.optimal_for_recovery
                    else None
                ),
                "top_nights_avg_recovery": (
                    d.correlation.optimal_for_recovery.top_nights_avg_metric
                    if d.correlation.optimal_for_recovery
                    else None
                ),
                "sleep_optimal_avg": (
                    d.correlation.optimal_for_sleep.optimal_avg
                    if d.correlation.optimal_for_sleep
                    else None
                ),
                "sleep_range_low": (
                    d.correlation.optimal_for_sleep.range_low
                    if d.correlation.optimal_for_sleep
                    else None
                ),
                "sleep_range_high": (
                    d.correlation.optimal_for_sleep.range_high
                    if d.correlation.optimal_for_sleep
                    else None
                ),
            }
            if d.correlation
            else {"source_entity": d.temp_entity_id}
        ),
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: WhoopConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up WHOOP sensors from a config entry."""
    coordinator = entry.runtime_data
    has_temp_entity = bool(coordinator.temp_entity_id)

    entities = [
        WhoopSensorEntity(coordinator, entry, description)
        for description in SENSOR_DESCRIPTIONS
        if not description.requires_temp_entity or has_temp_entity
    ]
    async_add_entities(entities)


class WhoopSensorEntity(CoordinatorEntity[WhoopDataUpdateCoordinator], SensorEntity):
    """Representation of a WHOOP sensor."""

    entity_description: WhoopSensorEntityDescription
    _attr_has_entity_name = True

    def __init__(
        self,
        coordinator: WhoopDataUpdateCoordinator,
        entry: WhoopConfigEntry,
        description: WhoopSensorEntityDescription,
    ) -> None:
        """Initialize the WHOOP sensor."""
        super().__init__(coordinator)
        self.entity_description = description

        profile = coordinator.data.snapshot.profile
        user_id = str(profile.get("user_id", entry.unique_id or entry.entry_id))
        first_name = (profile.get("first_name") or "").strip()
        last_name = (profile.get("last_name") or "").strip()
        full_name = f"{first_name} {last_name}".strip() or f"User {user_id}"

        self._attr_unique_id = f"{user_id}_{description.key}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, user_id)},
            name=f"WHOOP ({full_name})",
            manufacturer="WHOOP",
            model="WHOOP API v2",
            entry_type=DeviceEntryType.SERVICE,
        )

    @property
    def native_value(self) -> Any:
        """Return the sensor value."""
        return self.entity_description.value_fn(self.coordinator.data)

    @property
    def native_unit_of_measurement(self) -> str | None:
        """Return the sensor unit, supporting dynamic temperature units."""
        if self.entity_description.unit_fn is not None:
            dynamic_unit = self.entity_description.unit_fn(self.coordinator.data)
            if dynamic_unit:
                return dynamic_unit
        return self.entity_description.native_unit_of_measurement

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        """Return extra state attributes for the sensor."""
        if self.entity_description.attrs_fn is None:
            return None
        return self.entity_description.attrs_fn(self.coordinator.data)
