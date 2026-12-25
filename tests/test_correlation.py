"""Unit tests for overnight home temperature vs. WHOOP sleep/recovery correlation."""

from __future__ import annotations

from datetime import datetime, timezone
import importlib.util
from pathlib import Path
import sys
import types
import unittest

ROOT = Path(__file__).resolve().parents[1]


def _load_module(module_name: str, file_path: Path):
    spec = importlib.util.spec_from_file_location(module_name, file_path)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules[module_name] = mod
    spec.loader.exec_module(mod)
    return mod


# Load const & correlation without importing homeassistant
pkg = types.ModuleType("whoop_pkg")
pkg.__path__ = [str(ROOT / "custom_components" / "whoop")]
sys.modules["whoop_pkg"] = pkg
_load_module("whoop_pkg.const", ROOT / "custom_components" / "whoop" / "const.py")
corr = _load_module(
    "whoop_pkg.correlation", ROOT / "custom_components" / "whoop" / "correlation.py"
)


class TestTemperatureCorrelation(unittest.TestCase):
    """Tests for time-weighted temp stats, Pearson r, and optimal temp band."""

    def test_time_weighted_temp_stats_step_function(self) -> None:
        start = datetime(2026, 5, 24, 23, 0, tzinfo=timezone.utc)
        end = datetime(2026, 5, 25, 7, 0, tzinfo=timezone.utc)  # 8 hours

        # 68°F active before sleep for first 6 hours, then 72°F for last 2 hours
        # Weighted avg = (6 * 68 + 2 * 72) / 8 = 69.0
        samples = [
            (datetime(2026, 5, 24, 22, 30, tzinfo=timezone.utc), 68.0),
            (datetime(2026, 5, 25, 5, 0, tzinfo=timezone.utc), 72.0),
        ]
        stats = corr.compute_time_weighted_temp_stats(samples, start, end, unit="°F")
        self.assertIsNotNone(stats)
        assert stats is not None
        self.assertEqual(stats.avg_temp, 69.0)
        self.assertEqual(stats.min_temp, 68.0)
        self.assertEqual(stats.max_temp, 72.0)
        self.assertEqual(stats.sample_count, 2)
        self.assertEqual(stats.unit, "°F")

    def test_time_weighted_temp_stats_empty_returns_none(self) -> None:
        start = datetime(2026, 5, 24, 23, 0, tzinfo=timezone.utc)
        end = datetime(2026, 5, 25, 7, 0, tzinfo=timezone.utc)
        self.assertIsNone(corr.compute_time_weighted_temp_stats([], start, end))

    def test_pearson_negative_correlation_cooler_is_better(self) -> None:
        temps = [65.0, 67.0, 69.0, 72.0, 74.0]
        recoveries = [92.0, 86.0, 75.0, 58.0, 44.0]
        r = corr.pearson_correlation(temps, recoveries)
        self.assertIsNotNone(r)
        assert r is not None
        self.assertLess(r, -0.95)

    def test_pearson_requires_minimum_nights(self) -> None:
        self.assertIsNone(corr.pearson_correlation([66.0, 70.0], [85.0, 60.0]))

    def test_pearson_zero_variance_returns_none(self) -> None:
        self.assertIsNone(corr.pearson_correlation([68.0, 68.0, 68.0], [80.0, 70.0, 90.0]))

    def test_analyze_correlations_and_optimal_band(self) -> None:
        nights = [
            corr.NightlyRecord(
                sleep_id=f"s{i}",
                date=f"2026-05-{10 + i:02d}",
                sleep_start=f"2026-05-{9 + i:02d}T23:00:00Z",
                sleep_end=f"2026-05-{10 + i:02d}T07:00:00Z",
                avg_temp=temp,
                min_temp=temp - 1.0,
                max_temp=temp + 1.0,
                temp_unit="°F",
                sample_count=10,
                recovery_score=rec,
                sleep_performance=slp,
                hrv_rmssd_milli=hrv,
                total_sleep_hours=7.5,
            )
            for i, (temp, rec, slp, hrv) in enumerate(
                [
                    (65.5, 91.0, 96.0, 82.0),
                    (66.5, 88.0, 93.0, 78.0),
                    (69.0, 74.0, 85.0, 65.0),
                    (71.5, 59.0, 78.0, 54.0),
                    (73.5, 45.0, 70.0, 46.0),
                    (67.0, 84.0, 91.0, 75.0),
                ]
            )
        ]

        summary = corr.analyze_correlations(nights)
        self.assertEqual(summary.nights_tracked, 6)
        self.assertEqual(summary.temp_unit, "°F")
        self.assertIsNotNone(summary.temp_recovery_r)
        assert summary.temp_recovery_r is not None
        self.assertLess(summary.temp_recovery_r, -0.95)
        self.assertIn("Cooler room", summary.temp_recovery_interpretation)

        self.assertIsNotNone(summary.optimal_for_recovery)
        assert summary.optimal_for_recovery is not None
        self.assertEqual(summary.optimal_for_recovery.optimal_avg, 66.0)
        self.assertEqual(summary.optimal_for_recovery.range_low, 65.5)
        self.assertEqual(summary.optimal_for_recovery.range_high, 66.5)

    def test_nightly_record_roundtrip(self) -> None:
        rec = corr.NightlyRecord(
            sleep_id="abc-123",
            date="2026-05-25",
            sleep_start="2026-05-24T23:00:00Z",
            sleep_end="2026-05-25T07:00:00Z",
            avg_temp=67.4,
            min_temp=66.1,
            max_temp=68.9,
            temp_unit="°F",
            sample_count=12,
            recovery_score=84.0,
            sleep_performance=92.0,
            hrv_rmssd_milli=74.2,
        )
        restored = corr.NightlyRecord.from_dict(rec.to_dict())
        self.assertEqual(restored, rec)

    def test_hourly_statistics_fallback_stats(self) -> None:
        rows = [
            {"mean": 66.0, "min": 65.2, "max": 66.8},
            {"mean": 67.0, "min": 66.1, "max": 67.9},
            {"mean": 68.0, "min": 67.4, "max": 68.5},
        ]
        stats = corr.compute_hourly_statistics_temp_stats(rows, unit="°F")
        self.assertIsNotNone(stats)
        assert stats is not None
        self.assertEqual(stats.avg_temp, 67.0)
        self.assertEqual(stats.min_temp, 65.2)
        self.assertEqual(stats.max_temp, 68.5)
        self.assertEqual(stats.sample_count, 3)
        self.assertEqual(stats.unit, "°F")


if __name__ == "__main__":
    unittest.main()
