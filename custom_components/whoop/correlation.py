"""Sleep & Recovery vs. Home Temperature correlation analytics.

Pure-Python module with no Home Assistant dependency so it can be unit-tested
directly and kept fast inside the DataUpdateCoordinator.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import datetime
import math
from typing import Any

from .const import MIN_CORRELATION_NIGHTS


@dataclass(slots=True)
class TempWindowStats:
    """Temperature statistics across a single sleep window."""

    avg_temp: float
    min_temp: float
    max_temp: float
    sample_count: int
    unit: str | None = None


@dataclass(slots=True)
class NightlyRecord:
    """Combined WHOOP sleep/recovery metrics and overnight home temperature."""

    sleep_id: str
    date: str  # YYYY-MM-DD (sleep end date)
    sleep_start: str
    sleep_end: str
    avg_temp: float
    min_temp: float
    max_temp: float
    temp_unit: str | None
    sample_count: int
    recovery_score: float | None = None
    sleep_performance: float | None = None
    sleep_efficiency: float | None = None
    hrv_rmssd_milli: float | None = None
    resting_heart_rate: float | None = None
    deep_sleep_minutes: float | None = None
    rem_sleep_minutes: float | None = None
    total_sleep_hours: float | None = None

    def to_dict(self) -> dict[str, Any]:
        """Serialize to JSON-compatible dict for HA Store."""
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> NightlyRecord:
        """Deserialize from HA Store dict."""
        return cls(
            sleep_id=str(data["sleep_id"]),
            date=str(data["date"]),
            sleep_start=str(data["sleep_start"]),
            sleep_end=str(data["sleep_end"]),
            avg_temp=float(data["avg_temp"]),
            min_temp=float(data["min_temp"]),
            max_temp=float(data["max_temp"]),
            temp_unit=data.get("temp_unit"),
            sample_count=int(data.get("sample_count", 0)),
            recovery_score=_opt_float(data.get("recovery_score")),
            sleep_performance=_opt_float(data.get("sleep_performance")),
            sleep_efficiency=_opt_float(data.get("sleep_efficiency")),
            hrv_rmssd_milli=_opt_float(data.get("hrv_rmssd_milli")),
            resting_heart_rate=_opt_float(data.get("resting_heart_rate")),
            deep_sleep_minutes=_opt_float(data.get("deep_sleep_minutes")),
            rem_sleep_minutes=_opt_float(data.get("rem_sleep_minutes")),
            total_sleep_hours=_opt_float(data.get("total_sleep_hours")),
        )


@dataclass(slots=True)
class OptimalTempBand:
    """Estimated optimal overnight temperature band for a biometric target."""

    optimal_avg: float
    range_low: float
    range_high: float
    top_nights_count: int
    top_nights_avg_metric: float


@dataclass(slots=True)
class CorrelationSummary:
    """Aggregated correlation metrics between overnight home temp and WHOOP."""

    nights_tracked: int
    temp_unit: str | None
    latest_night: NightlyRecord | None
    temp_recovery_r: float | None
    temp_recovery_interpretation: str
    temp_sleep_performance_r: float | None
    temp_sleep_performance_interpretation: str
    temp_hrv_r: float | None
    optimal_for_recovery: OptimalTempBand | None
    optimal_for_sleep: OptimalTempBand | None
    recent_nights: list[dict[str, Any]]


def _opt_float(value: Any) -> float | None:
    if value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def compute_time_weighted_temp_stats(
    samples: list[tuple[datetime, float]],
    window_start: datetime,
    window_end: datetime,
    unit: str | None = None,
) -> TempWindowStats | None:
    """Compute time-weighted avg, min, and max temperature over [window_start, window_end].

    Because Home Assistant Recorder only logs state changes, a step-function
    time-weighted average accurately reflects how long the room spent at each
    temperature during sleep.
    """
    if not samples or window_end <= window_start:
        return None

    ordered = sorted(samples, key=lambda item: item[0])

    # Determine initial state active at window_start
    active_temp: float | None = None
    in_window: list[tuple[datetime, float]] = []

    for ts, temp in ordered:
        if ts <= window_start:
            active_temp = temp
        elif ts < window_end:
            in_window.append((ts, temp))

    # Build piecewise-constant segments covering [window_start, window_end]
    segments: list[tuple[float, float]] = []  # (duration_seconds, temp)
    temps_seen: list[float] = []

    cursor = window_start
    if active_temp is not None:
        temps_seen.append(active_temp)

    for ts, temp in in_window:
        if active_temp is not None:
            dt = (ts - cursor).total_seconds()
            if dt > 0:
                segments.append((dt, active_temp))
        active_temp = temp
        cursor = ts
        temps_seen.append(temp)

    if active_temp is not None:
        dt = (window_end - cursor).total_seconds()
        if dt > 0:
            segments.append((dt, active_temp))

    if not segments or not temps_seen:
        return None

    total_seconds = sum(dur for dur, _ in segments)
    if total_seconds <= 0:
        return None

    weighted_avg = sum(dur * temp for dur, temp in segments) / total_seconds
    return TempWindowStats(
        avg_temp=round(weighted_avg, 2),
        min_temp=round(min(temps_seen), 2),
        max_temp=round(max(temps_seen), 2),
        sample_count=len(temps_seen),
        unit=unit,
    )


def compute_hourly_statistics_temp_stats(
    rows: list[dict[str, Any]],
    unit: str | None = None,
) -> TempWindowStats | None:
    """Compute avg, min, and max temperature from HA long-term hourly statistics rows."""
    means: list[float] = []
    mins: list[float] = []
    maxs: list[float] = []

    for row in rows:
        mean_val = _opt_float(row.get("mean"))
        min_val = _opt_float(row.get("min"))
        max_val = _opt_float(row.get("max"))
        if mean_val is not None:
            means.append(mean_val)
        if min_val is not None:
            mins.append(min_val)
        elif mean_val is not None:
            mins.append(mean_val)
        if max_val is not None:
            maxs.append(max_val)
        elif mean_val is not None:
            maxs.append(mean_val)

    if not means:
        return None

    return TempWindowStats(
        avg_temp=round(sum(means) / len(means), 2),
        min_temp=round(min(mins), 2),
        max_temp=round(max(maxs), 2),
        sample_count=len(means),
        unit=unit,
    )


def pearson_correlation(xs: list[float], ys: list[float]) -> float | None:
    """Compute Pearson correlation coefficient r in [-1.0, 1.0]."""
    n = len(xs)
    if n < MIN_CORRELATION_NIGHTS or n != len(ys):
        return None

    mean_x = sum(xs) / n
    mean_y = sum(ys) / n

    cov = sum((x - mean_x) * (y - mean_y) for x, y in zip(xs, ys))
    var_x = sum((x - mean_x) ** 2 for x in xs)
    var_y = sum((y - mean_y) ** 2 for y in ys)

    denom = math.sqrt(var_x * var_y)
    if denom == 0:
        return None

    r = cov / denom
    # Clamp floating point drift
    return round(max(-1.0, min(1.0, r)), 3)


def interpret_correlation(
    r: float | None,
    *,
    metric_label: str,
    nights_count: int,
) -> str:
    """Return a plain-English interpretation of temperature vs. metric correlation."""
    if nights_count < MIN_CORRELATION_NIGHTS:
        needed = MIN_CORRELATION_NIGHTS - nights_count
        return f"Collecting data ({nights_count}/{MIN_CORRELATION_NIGHTS} nights; need {needed} more)"
    if r is None:
        return "Not enough temperature variation yet to compute correlation"

    abs_r = abs(r)
    if abs_r < 0.2:
        return f"No clear linear link between room temperature and {metric_label}"

    strength = "weak" if abs_r < 0.4 else "moderate" if abs_r < 0.7 else "strong"
    if r < 0:
        return f"Cooler room temperatures show a {strength} link to higher {metric_label}"
    return f"Warmer room temperatures show a {strength} link to higher {metric_label}"


def compute_optimal_temp_band(
    records: list[NightlyRecord],
    metric_attr: str,
) -> OptimalTempBand | None:
    """Estimate optimal overnight temperature from the top third of scored nights."""
    paired = [
        (rec.avg_temp, getattr(rec, metric_attr))
        for rec in records
        if getattr(rec, metric_attr) is not None
    ]
    if len(paired) < MIN_CORRELATION_NIGHTS:
        return None

    paired.sort(key=lambda item: item[1], reverse=True)
    top_k = max(2, math.ceil(len(paired) / 3))
    top_slice = paired[:top_k]

    top_temps = [temp for temp, _ in top_slice]
    top_metrics = [val for _, val in top_slice]

    return OptimalTempBand(
        optimal_avg=round(sum(top_temps) / len(top_temps), 1),
        range_low=round(min(top_temps), 1),
        range_high=round(max(top_temps), 1),
        top_nights_count=len(top_slice),
        top_nights_avg_metric=round(sum(top_metrics) / len(top_metrics), 1),
    )


def analyze_correlations(records: list[NightlyRecord]) -> CorrelationSummary:
    """Compute correlation summary across all stored nightly records."""
    ordered = sorted(records, key=lambda r: r.sleep_end)
    latest = ordered[-1] if ordered else None
    temp_unit = latest.temp_unit if latest else None

    rec_pairs = [
        (r.avg_temp, r.recovery_score)
        for r in ordered
        if r.recovery_score is not None
    ]
    sleep_pairs = [
        (r.avg_temp, r.sleep_performance)
        for r in ordered
        if r.sleep_performance is not None
    ]
    hrv_pairs = [
        (r.avg_temp, r.hrv_rmssd_milli)
        for r in ordered
        if r.hrv_rmssd_milli is not None
    ]

    temp_recovery_r = pearson_correlation(
        [p[0] for p in rec_pairs], [p[1] for p in rec_pairs]
    )
    temp_sleep_r = pearson_correlation(
        [p[0] for p in sleep_pairs], [p[1] for p in sleep_pairs]
    )
    temp_hrv_r = pearson_correlation(
        [p[0] for p in hrv_pairs], [p[1] for p in hrv_pairs]
    )

    recent_summary = [
        {
            "date": r.date,
            "avg_temp": r.avg_temp,
            "min_temp": r.min_temp,
            "max_temp": r.max_temp,
            "recovery_score": r.recovery_score,
            "sleep_performance": r.sleep_performance,
            "hrv_ms": r.hrv_rmssd_milli,
            "total_sleep_h": r.total_sleep_hours,
        }
        for r in ordered[-14:]
    ]

    return CorrelationSummary(
        nights_tracked=len(ordered),
        temp_unit=temp_unit,
        latest_night=latest,
        temp_recovery_r=temp_recovery_r,
        temp_recovery_interpretation=interpret_correlation(
            temp_recovery_r,
            metric_label="recovery",
            nights_count=len(rec_pairs),
        ),
        temp_sleep_performance_r=temp_sleep_r,
        temp_sleep_performance_interpretation=interpret_correlation(
            temp_sleep_r,
            metric_label="sleep performance",
            nights_count=len(sleep_pairs),
        ),
        temp_hrv_r=temp_hrv_r,
        optimal_for_recovery=compute_optimal_temp_band(ordered, "recovery_score"),
        optimal_for_sleep=compute_optimal_temp_band(ordered, "sleep_performance"),
        recent_nights=recent_summary,
    )
