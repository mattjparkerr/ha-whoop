"""Unit tests for WHOOP API v2 client and record selection."""

from __future__ import annotations

import asyncio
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


# Ensure aiohttp stub if not installed in local test venv
if "aiohttp" not in sys.modules:
    aiohttp_stub = types.ModuleType("aiohttp")

    class ClientError(Exception):
        pass

    class ClientTimeout:
        def __init__(self, total: int | None = None) -> None:
            self.total = total

    class ClientResponse:
        pass

    class ClientSession:
        pass

    aiohttp_stub.ClientError = ClientError  # type: ignore[attr-defined]
    aiohttp_stub.ClientTimeout = ClientTimeout  # type: ignore[attr-defined]
    aiohttp_stub.ClientResponse = ClientResponse  # type: ignore[attr-defined]
    aiohttp_stub.ClientSession = ClientSession  # type: ignore[attr-defined]
    sys.modules["aiohttp"] = aiohttp_stub

pkg = types.ModuleType("whoop_api_pkg")
pkg.__path__ = [str(ROOT / "custom_components" / "whoop")]
sys.modules["whoop_api_pkg"] = pkg
_load_module("whoop_api_pkg.const", ROOT / "custom_components" / "whoop" / "const.py")
api = _load_module("whoop_api_pkg.api", ROOT / "custom_components" / "whoop" / "api.py")


class _FakeResponse:
    def __init__(self, status: int, payload: dict | None = None, text: str = "") -> None:
        self.status = status
        self._payload = payload or {}
        self._text = text

    async def json(self):
        return self._payload

    async def text(self):
        return self._text


class _FakeOAuthSession:
    def __init__(self, responses: dict[str, _FakeResponse]) -> None:
        self._responses = responses
        self.calls: list[tuple[str, str]] = []

    async def async_request(self, method: str, url: str, **kwargs):
        self.calls.append((method, url))
        for suffix, resp in self._responses.items():
            if url.endswith(suffix):
                return resp
        return _FakeResponse(404, text="not found")


class TestWhoopApiClient(unittest.TestCase):
    """Tests for WhoopApiClient and record selection helpers."""

    def test_select_latest_sleep_skips_naps_by_default(self) -> None:
        records = [
            {"id": "nap-1", "nap": True, "score_state": "SCORED", "score": {"sleep_performance_percentage": 50}},
            {"id": "main-1", "nap": False, "score_state": "SCORED", "score": {"sleep_performance_percentage": 95}},
        ]
        selected = api.select_latest_sleep(records, include_naps=False)
        assert selected is not None
        self.assertEqual(selected["id"], "main-1")

        selected_with_naps = api.select_latest_sleep(records, include_naps=True)
        assert selected_with_naps is not None
        self.assertEqual(selected_with_naps["id"], "nap-1")

    def test_select_latest_scored_skips_pending(self) -> None:
        records = [
            {"cycle_id": 2, "created_at": "2026-12-25T07:00:00Z", "score_state": "PENDING_SCORE"},
            {"cycle_id": 1, "created_at": "2026-12-24T07:00:00Z", "score_state": "SCORED", "score": {"recovery_score": 82}},
        ]
        selected = api.select_latest_scored(records)
        assert selected is not None
        self.assertEqual(selected["cycle_id"], 1)

    def test_select_latest_scored_sorts_oldest_first_input(self) -> None:
        records = [
            {"cycle_id": 1, "created_at": "2026-10-01T07:00:00Z", "score_state": "SCORED", "score": {"recovery_score": 68}},
            {"cycle_id": 2, "created_at": "2026-12-25T07:00:00Z", "score_state": "SCORED", "score": {"recovery_score": 49}},
        ]
        selected = api.select_latest_scored(records)
        assert selected is not None
        self.assertEqual(selected["cycle_id"], 2)
        self.assertEqual(selected["score"]["recovery_score"], 49)

    def test_get_snapshot_fetches_all_v2_endpoints(self) -> None:
        session = _FakeOAuthSession(
            {
                "/user/profile/basic": _FakeResponse(
                    200, {"user_id": 10129, "first_name": "Alex", "last_name": "Smith"}
                ),
                "/recovery": _FakeResponse(
                    200,
                    {
                        "records": [
                            {
                                "cycle_id": 99,
                                "sleep_id": "uuid-1",
                                "score_state": "SCORED",
                                "score": {"recovery_score": 88, "hrv_rmssd_milli": 72.4},
                            }
                        ]
                    },
                ),
                "/activity/sleep": _FakeResponse(
                    200,
                    {
                        "records": [
                            {
                                "id": "uuid-1",
                                "nap": False,
                                "score_state": "SCORED",
                                "score": {"sleep_performance_percentage": 94},
                            }
                        ]
                    },
                ),
                "/cycle": _FakeResponse(
                    200,
                    {
                        "records": [
                            {
                                "id": 99,
                                "score_state": "SCORED",
                                "score": {"strain": 13.4, "kilojoule": 9200.0},
                            }
                        ]
                    },
                ),
            }
        )
        client = api.WhoopApiClient(session)
        snapshot = asyncio.run(client.async_get_snapshot(limit=5))

        self.assertEqual(snapshot.profile["user_id"], 10129)
        assert snapshot.latest_recovery is not None
        self.assertEqual(snapshot.latest_recovery["score"]["recovery_score"], 88)
        assert snapshot.latest_sleep is not None
        self.assertEqual(snapshot.latest_sleep["id"], "uuid-1")
        assert snapshot.latest_cycle is not None
        self.assertEqual(snapshot.latest_cycle["score"]["strain"], 13.4)

    def test_auth_error_on_401(self) -> None:
        session = _FakeOAuthSession(
            {"/user/profile/basic": _FakeResponse(401, text="expired token")}
        )
        client = api.WhoopApiClient(session)
        with self.assertRaises(api.WhoopAuthError):
            asyncio.run(client.async_get_profile())

    def test_paginated_sleeps_follows_next_token(self) -> None:
        class _PagedSession:
            def __init__(self) -> None:
                self.tokens: list[str | None] = []

            async def async_request(self, method: str, url: str, **kwargs):
                params = kwargs.get("params") or {}
                token = params.get("nextToken")
                self.tokens.append(token)
                if token is None:
                    return _FakeResponse(
                        200,
                        {"records": [{"id": "s1"}, {"id": "s2"}], "next_token": "page2"},
                    )
                return _FakeResponse(
                    200,
                    {"records": [{"id": "s3"}], "next_token": None},
                )

        paged = _PagedSession()
        client = api.WhoopApiClient(paged)
        sleeps = asyncio.run(client.async_get_sleeps(limit=25, max_records=10))
        self.assertEqual([s["id"] for s in sleeps], ["s1", "s2", "s3"])
        self.assertEqual(paged.tokens, [None, "page2"])


if __name__ == "__main__":
    unittest.main()
