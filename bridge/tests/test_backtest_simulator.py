"""Unit, BVA, and anti-lookahead tests for Full System Backtest (Phase 1)."""

from __future__ import annotations

import os
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

from bridge.src.backtest_cache import BacktestKlineCache
from bridge.src.backtest_engine import BacktestConfig
from bridge.src.backtest_providers import (
    _build_paperclip_backtest_description,
    _check_range_complete,
    build_anti_lookahead_prompt,
    build_moomoo_subscribed_fetcher,
    call_paperclip_agent_llm,
    call_stateless_llm,
    filter_news_point_in_time,
    get_active_llm_backend,
    parse_yahoo_chart_payload,
)
from bridge.src.backtest_simulator import (
    MAX_FULL_SYSTEM_SYMBOLS,
    resolve_universe,
    run_full_system_backtest,
)


def _create_source_db(path: Path, *, min_price: float = 5.0, trading_mode: str = "DAY") -> None:
    conn = sqlite3.connect(str(path))
    conn.execute(
        """
        CREATE TABLE screener_config (
            id INTEGER PRIMARY KEY,
            trading_mode TEXT,
            min_price REAL,
            max_price REAL,
            min_rvol REAL
        )
        """
    )
    conn.execute(
        "INSERT INTO screener_config (id, trading_mode, min_price, max_price, min_rvol) VALUES (1, ?, ?, 500.0, 0.0)",
        (trading_mode, min_price),
    )
    conn.commit()
    conn.close()


def test_parse_yahoo_chart_payload_drops_bad_bars():
    payload = {
        "chart": {
            "result": [
                {
                    "timestamp": [1734964200, 1734964500, 1734964800, None],
                    "indicators": {
                        "quote": [
                            {
                                "open": [100.0, None, -5.0, 101.0],
                                "high": [102.0, 101.0, 10.0, 103.0],
                                "low": [99.0, 99.0, 1.0, 100.0],
                                "close": [101.5, 100.5, 8.0, 102.0],
                                "volume": [1000, 500, 200, 300],
                            }
                        ]
                    },
                }
            ]
        }
    }
    bars = parse_yahoo_chart_payload(payload, is_daily=False)
    assert len(bars) == 1
    assert bars[0]["close"] == 101.5
    assert bars[0]["volume"] == 1000
    assert parse_yahoo_chart_payload(None) == []
    assert parse_yahoo_chart_payload({"chart": {"result": []}}) == []


def test_moomoo_subscribed_fetcher_never_calls_history_kline():
    released = []

    class FakeClient:
        def get_cur_kline_with_sub(self, symbol, interval, num):
            return {
                "status": "OK",
                "candles": [
                    {"time": "2026-12-22 09:30:00", "open": 100, "high": 101, "low": 99, "close": 100.5, "volume": 5000}
                ],
            }

        def get_history_kline(self, *args, **kwargs):
            raise AssertionError("MUST NOT call get_history_kline in subscribed-only mode!")

        def release_kline_subscription(self, symbol, interval):
            released.append((symbol, interval))

    fetcher = build_moomoo_subscribed_fetcher(FakeClient())
    resp = fetcher("US.NVDA", "5m", "2026-12-22", "2026-12-22")
    assert resp["status"] == "OK"
    assert len(resp["candles"]) == 1
    assert resp["is_complete"] is True
    assert released == [("US.NVDA", "5m")]

    # Partial range MUST report is_complete=False to prevent cache poisoning
    resp_partial = fetcher("US.NVDA", "5m", "2026-12-01", "2026-12-22")
    assert resp_partial["is_complete"] is False


def test_filter_news_point_in_time_drops_future_and_invalid_timestamps():
    cutoff = datetime(2026, 12, 22, 15, 0, 0, tzinfo=timezone.utc)
    raw = [
        {"title": "Past article", "published_at": "2026-12-22T14:30:00Z"},
        {"title": "Exact cutoff", "published_at": "2026-12-22T15:00:00Z"},
        {"title": "Future article (MUST DROP)", "published_at": "2026-12-22T15:00:01Z"},
        {"title": "Missing timestamp (MUST DROP)", "published_at": ""},
        {"title": "Garbage timestamp (MUST DROP)", "published_at": "not-a-date"},
        {"title": "Future unix ts (MUST DROP)", "datetime": int(datetime(2026, 12, 23, 0, 0, 0, tzinfo=timezone.utc).timestamp())},
    ]
    kept, dropped = filter_news_point_in_time(raw, cutoff)
    titles = [x["title"] for x in kept]
    assert "Past article" in titles
    assert "Exact cutoff" in titles
    assert len(kept) == 2
    assert dropped == 4


def test_llm_prompt_anti_lookahead_and_unconfigured_fail_closed():
    sys_prompt, user_json = build_anti_lookahead_prompt(
        symbol="US.NVDA",
        ny_date="2026-12-22",
        sim_cutoff_iso="2026-12-22T10:00:00-05:00",
        indicators={"price": 140.0, "rvol": 1.8},
        news_items=[{"published_at": "2026-12-22T14:00:00+00:00", "title": "Chip demand rises"}],
    )
    assert "2026-12-22" in sys_prompt
    assert "Ignore" in sys_prompt
    assert "after 2026-12-22T10:00:00-05:00" in sys_prompt
    assert "Chip demand rises" in user_json

    with patch.dict(
        os.environ,
        {
            "BACKTEST_LLM_BASE_URL": "",
            "BACKTEST_LLM_API_KEY": "",
            "BACKTEST_LLM_MODEL": "",
            "PAPERCLIP_API_KEY": "",
        },
        clear=False,
    ):
        assert get_active_llm_backend() == "unconfigured"
        res = call_stateless_llm(
            symbol="US.NVDA",
            ny_date="2026-12-22",
            sim_cutoff_iso="2026-12-22T10:00:00-05:00",
            indicators={"price": 140.0},
            news_items=[],
        )
    assert res["action"] == "SKIP"
    assert res["error"] == "UNCONFIGURED"


def test_resolve_universe_dedupes_and_caps():
    many = [f"SYM{i}" for i in range(40)] + ["sym0", "US.SYM1"]
    uni = resolve_universe(many)
    assert len(uni) == MAX_FULL_SYSTEM_SYMBOLS
    assert uni[0] == "US.SYM0"
    assert len(set(uni)) == len(uni)


def test_run_full_system_backtest_rule4_and_sl_first(tmp_path: Path):
    source_db = tmp_path / "source.sqlite"
    cache_db = tmp_path / "yahoo_cache.sqlite"
    _create_source_db(source_db, min_price=5.0, trading_mode="DAY")

    def fake_fetcher(symbol, interval, start_date, end_date):
        if symbol == "US.PENNY":
            return {
                "status": "OK",
                "is_complete": True,
                "error": None,
                "candles": [
                    {"time": "2026-12-22 09:45:00", "open": 2.0, "high": 2.2, "low": 1.9, "close": 2.1, "volume": 10000},
                ],
            }
        return {
            "status": "OK",
            "is_complete": True,
            "error": None,
            "candles": [
                {"time": "2026-12-22 09:35:00", "open": 100.0, "high": 101.0, "low": 99.5, "close": 100.5, "volume": 1000},
                {"time": "2026-12-22 09:45:00", "open": 100.5, "high": 101.5, "low": 100.2, "close": 101.2, "volume": 1500},
                # Post-cutoff bar hits BOTH SL (99.176) and TP (105.248) -> SL MUST win
                {"time": "2026-12-22 10:05:00", "open": 101.2, "high": 108.0, "low": 98.0, "close": 104.0, "volume": 2000},
            ],
        }

    def fake_news(symbol, from_date, to_date, cutoff_utc):
        return ([{"title": "Good catalyst", "published_at": "2026-12-22T14:00:00+00:00"}], 3)

    cache = BacktestKlineCache(cache_db_path=cache_db, fetcher=fake_fetcher, max_new_fetches=10, allow_fetch=True)
    cfg = BacktestConfig(
        from_date="2026-12-22",
        to_date="2026-12-22",
        source="orders",
        trading_mode="DAY",
        interval="5m",
        sl_pct=0.02,
        tp_pct=0.04,
        starting_equity=10000.0,
    )
    result = run_full_system_backtest(
        source_db,
        cache,
        cfg,
        data_provider="yahoo",
        decision_engine="rule_based",
        include_news=True,
        symbols=["US.PENNY", "US.NVDA"],
        news_fetcher=fake_news,
    )

    assert result["meta"]["engine_mode"] == "full_system"
    assert result["meta"]["data_provider"] == "yahoo"
    assert result["news_audit"]["used_news_count"] == 1
    assert result["news_audit"]["dropped_future_news"] == 3
    # US.PENNY dropped by Rule 4
    penny_log = [d for d in result["decision_log"] if d["symbol"] == "US.PENNY"]
    assert penny_log[0]["stage"] == "L0/RULE4"
    assert penny_log[0]["decision"] == "SKIP"
    # US.NVDA bought and exited STOP_LOSS (pessimistic SL-first precedence)
    assert len(result["trades"]) == 1
    assert result["trades"][0]["symbol"] == "US.NVDA"
    assert result["trades"][0]["exit_reason"] == "STOP_LOSS"
    assert result["trades"][0]["net_pnl"] < 0
    assert result["summary"]["executed_trades"] == 1


def test_check_range_complete_validates_start_and_end_dates():
    assert _check_range_complete([{"time": "2026-12-20"}, {"time": "2026-12-24"}], "2026-12-20", "2026-12-24", is_daily=True) is True
    assert _check_range_complete([{"time": "2026-12-20"}, {"time": "2026-12-22"}], "2026-12-20", "2026-12-24", is_daily=True) is False
    assert _check_range_complete([{"time": "2026-12-21"}, {"time": "2026-12-24"}], "2026-12-20", "2026-12-24", is_daily=True) is False
    assert _check_range_complete([], "2026-12-20", "2026-12-24", is_daily=True) is False


def test_paperclip_backtest_prompt_prohibitions():
    desc = _build_paperclip_backtest_description(
        symbol="US.NVDA",
        ny_date="2026-12-22",
        sim_cutoff_iso="2026-12-22T10:00:00-05:00",
        indicators={"price": 140.0},
        news_items=[{"published_at": "2026-12-22T14:00:00+00:00", "title": "Headline"}],
    )
    assert "/paperclip/bin/trade-cli" in desc
    assert "web search" in desc.lower()
    assert "2026-12-22T10:00:00-05:00" in desc
    assert "READ-ONLY BACKTEST SIMULATION" in desc


def test_paperclip_agent_llm_happy_path_and_cleanup():
    from bridge.src.paperclip_dispatcher import HAZIQ_AGENT_ID

    calls = []

    class FakeResp:
        def __init__(self, status_code, data):
            self.status_code = status_code
            self._data = data
            self.text = "{}"

        def json(self):
            return self._data

    class FakeClient:
        def request(self, method, url, headers=None, timeout=None, json=None):
            calls.append((method, url, json))
            if method == "GET" and f"/api/agents/{HAZIQ_AGENT_ID}" in url:
                return FakeResp(200, {"status": "idle"})
            if method == "POST" and url.endswith("/issues"):
                return FakeResp(201, {"id": "iss-bt-1"})
            if method == "GET" and url.endswith("/comments"):
                return FakeResp(200, {
                    "comments": [
                        {"authorAgentId": "other-agent", "body": '{"action":"SKIP","confidence":1.0,"rationale":"wrong author"}'},
                        {"authorAgentId": HAZIQ_AGENT_ID, "body": '```json\n{"action":"BUY","confidence":0.82,"rationale":"strong setup"}\n```'},
                    ]
                })
            if method == "GET" and url.endswith("/issues/iss-bt-1"):
                return FakeResp(200, {"status": "done"})
            if method == "PATCH" and url.endswith("/issues/iss-bt-1"):
                return FakeResp(200, {"status": "cancelled"})
            raise AssertionError(f"Unexpected call: {method} {url}")

    with patch.dict(
        os.environ,
        {
            "BACKTEST_LLM_BASE_URL": "",
            "BACKTEST_LLM_API_KEY": "",
            "BACKTEST_LLM_MODEL": "",
            "PAPERCLIP_API_URL": "http://paperclip.local",
            "PAPERCLIP_API_KEY": "test-key",
            "PAPERCLIP_COMPANY_ID": "comp-1",
        },
        clear=False,
    ):
        assert get_active_llm_backend() == "paperclip"
        verdict = call_paperclip_agent_llm(
            "US.NVDA",
            "2026-12-22",
            "2026-12-22T10:00:00-05:00",
            {"price": 140.0},
            [],
            http_client=FakeClient(),
            timeout_seconds=5.0,
            poll_interval_seconds=0.01,
            idle_wait_seconds=1.0,
        )
    assert verdict["action"] == "BUY"
    assert verdict["confidence"] == 0.82
    assert not any(m == "PATCH" and u.endswith("/issues/iss-bt-1") for m, u, _ in calls)
    assert any(m == "GET" and u.endswith("/issues/iss-bt-1") for m, u, _ in calls)


def test_paperclip_agent_busy_skips_without_creating_issue():
    calls = []

    class FakeResp:
        def __init__(self, status_code, data):
            self.status_code = status_code
            self._data = data
            self.text = "{}"

        def json(self):
            return self._data

    class FakeClient:
        def request(self, method, url, headers=None, timeout=None, json=None):
            calls.append((method, url))
            return FakeResp(200, {"status": "running"})

    with patch.dict(
        os.environ,
        {
            "PAPERCLIP_API_URL": "http://paperclip.local",
            "PAPERCLIP_API_KEY": "test-key",
            "PAPERCLIP_COMPANY_ID": "comp-1",
        },
        clear=False,
    ):
        verdict = call_paperclip_agent_llm(
            "US.NVDA",
            "2026-12-22",
            "2026-12-22T10:00:00-05:00",
            {},
            [],
            http_client=FakeClient(),
            idle_wait_seconds=0.0,
        )
    assert verdict["action"] == "SKIP"
    assert verdict["error"] == "AGENT_BUSY"
    assert len(calls) == 1  # Only pre-flight GET, never POST issue


def test_paperclip_terminal_status_fails_fast_and_cancels():
    calls = []

    class FakeResp:
        def __init__(self, status_code, data):
            self.status_code = status_code
            self._data = data
            self.text = "{}"

        def json(self):
            return self._data

    class FakeClient:
        def request(self, method, url, headers=None, timeout=None, json=None):
            calls.append((method, url, json))
            if method == "GET" and "/api/agents/" in url:
                return FakeResp(200, {"status": "idle"})
            if method == "POST" and url.endswith("/issues"):
                return FakeResp(201, {"id": "iss-bt-2"})
            if method == "GET" and url.endswith("/comments"):
                return FakeResp(200, [])
            if method == "GET" and url.endswith("/issues/iss-bt-2"):
                return FakeResp(200, {"status": "blocked"})
            if method == "PATCH" and url.endswith("/issues/iss-bt-2"):
                return FakeResp(200, {"status": "cancelled"})
            raise AssertionError(f"Unexpected call: {method} {url}")

    with patch.dict(
        os.environ,
        {
            "PAPERCLIP_API_URL": "http://paperclip.local",
            "PAPERCLIP_API_KEY": "test-key",
            "PAPERCLIP_COMPANY_ID": "comp-1",
        },
        clear=False,
    ):
        verdict = call_paperclip_agent_llm(
            "US.NVDA",
            "2026-12-22",
            "2026-12-22T10:00:00-05:00",
            {},
            [],
            http_client=FakeClient(),
            timeout_seconds=10.0,
            poll_interval_seconds=0.01,
        )
    assert verdict["action"] == "SKIP"
    assert verdict["error"] == "TERMINAL_NO_VERDICT"
    assert any(m == "PATCH" and u.endswith("/issues/iss-bt-2") and b == {"status": "cancelled"} for m, u, b in calls)


def test_paperclip_done_comment_race_retries_and_parses_verdict():
    """Regression for HOM-2473: Paperclip commits done before comment row is visible."""
    from bridge.src.paperclip_dispatcher import HAZIQ_AGENT_ID

    calls = []
    comment_calls = 0

    class FakeResp:
        def __init__(self, status_code, data):
            self.status_code = status_code
            self._data = data
            self.text = "{}"

        def json(self):
            return self._data

    class FakeClient:
        def request(self, method, url, headers=None, timeout=None, json=None):
            nonlocal comment_calls
            calls.append((method, url, json))
            if method == "GET" and "/api/agents/" in url:
                return FakeResp(200, {"status": "idle"})
            if method == "POST" and url.endswith("/issues"):
                return FakeResp(201, {"id": "iss-bt-race"})
            if method == "GET" and url.endswith("/comments"):
                comment_calls += 1
                if comment_calls <= 2:
                    return FakeResp(200, [])
                return FakeResp(
                    200,
                    [
                        {
                            "authorAgentId": HAZIQ_AGENT_ID,
                            "body": (
                                '{"action":"SKIP","confidence":0.78,'
                                '"rationale":"Below VWAP and EMA20 with fading volume."}'
                            ),
                        }
                    ],
                )
            if method == "GET" and url.endswith("/issues/iss-bt-race"):
                return FakeResp(200, {"status": "done"})
            raise AssertionError(f"Unexpected call: {method} {url}")

    with patch.dict(
        os.environ,
        {
            "PAPERCLIP_API_URL": "http://paperclip.local",
            "PAPERCLIP_API_KEY": "test-key",
            "PAPERCLIP_COMPANY_ID": "comp-1",
        },
        clear=False,
    ):
        verdict = call_paperclip_agent_llm(
            "US.ERO",
            "2026-12-31",
            "2026-12-31T09:45:00-05:00",
            {},
            [],
            http_client=FakeClient(),
            timeout_seconds=10.0,
            poll_interval_seconds=0.01,
        )
    assert verdict["action"] == "SKIP"
    assert verdict["confidence"] == 0.78
    assert verdict["error"] is None
    assert "VWAP" in verdict["rationale"]
    assert comment_calls == 3
    assert not any(m == "PATCH" for m, _, _ in calls)


def test_paperclip_done_grace_expiry_cancels_issue():
    import bridge.src.backtest_providers as bp

    calls = []

    class FakeResp:
        def __init__(self, status_code, data):
            self.status_code = status_code
            self._data = data
            self.text = "{}"

        def json(self):
            return self._data

    class FakeClient:
        def request(self, method, url, headers=None, timeout=None, json=None):
            calls.append((method, url, json))
            if method == "GET" and "/api/agents/" in url:
                return FakeResp(200, {"status": "idle"})
            if method == "POST" and url.endswith("/issues"):
                return FakeResp(201, {"id": "iss-bt-done-empty"})
            if method == "GET" and url.endswith("/comments"):
                return FakeResp(200, [])
            if method == "GET" and url.endswith("/issues/iss-bt-done-empty"):
                return FakeResp(200, {"status": "done"})
            if method == "PATCH" and url.endswith("/issues/iss-bt-done-empty"):
                return FakeResp(200, {"status": "cancelled"})
            raise AssertionError(f"Unexpected call: {method} {url}")

    with (
        patch.dict(
            os.environ,
            {
                "PAPERCLIP_API_URL": "http://paperclip.local",
                "PAPERCLIP_API_KEY": "test-key",
                "PAPERCLIP_COMPANY_ID": "comp-1",
            },
            clear=False,
        ),
        patch.object(bp, "PAPERCLIP_TERMINAL_COMMENT_GRACE_SECONDS", 0.05),
        patch.object(bp, "PAPERCLIP_TERMINAL_COMMENT_RETRY_INTERVAL_SECONDS", 0.01),
    ):
        verdict = call_paperclip_agent_llm(
            "US.NVDA",
            "2026-12-31",
            "2026-12-31T09:45:00-05:00",
            {},
            [],
            http_client=FakeClient(),
            timeout_seconds=10.0,
            poll_interval_seconds=0.01,
        )
    assert verdict["action"] == "SKIP"
    assert verdict["error"] == "TERMINAL_NO_VERDICT"
    assert any(m == "PATCH" and u.endswith("/issues/iss-bt-done-empty") and b == {"status": "cancelled"} for m, u, b in calls)
    comment_count = sum(1 for m, u, _ in calls if m == "GET" and u.endswith("/comments"))
    assert comment_count >= 3


def test_paperclip_done_comments_503_retries_and_logs_warning():
    import logging
    import bridge.src.backtest_providers as bp
    from bridge.src.paperclip_dispatcher import HAZIQ_AGENT_ID

    comment_calls = 0

    class FakeResp:
        def __init__(self, status_code, data):
            self.status_code = status_code
            self._data = data
            self.text = "{}"

        def json(self):
            return self._data

    class FakeClient:
        def request(self, method, url, headers=None, timeout=None, json=None):
            nonlocal comment_calls
            if method == "GET" and "/api/agents/" in url:
                return FakeResp(200, {"status": "idle"})
            if method == "POST" and url.endswith("/issues"):
                return FakeResp(201, {"id": "iss-bt-503"})
            if method == "GET" and url.endswith("/comments"):
                comment_calls += 1
                if comment_calls <= 2:
                    return FakeResp(503, {"error": "unavailable"})
                return FakeResp(
                    200,
                    [{"authorAgentId": HAZIQ_AGENT_ID, "body": '{"action":"BUY","confidence":0.82,"rationale":"Clean breakout"}'}],
                )
            if method == "GET" and url.endswith("/issues/iss-bt-503"):
                return FakeResp(200, {"status": "done"})
            raise AssertionError(f"Unexpected call: {method} {url}")

    warnings = []

    class CaptureHandler(logging.Handler):
        def emit(self, record):
            if record.levelno >= logging.WARNING:
                warnings.append(record.getMessage())

    handler = CaptureHandler()
    bp.logger.addHandler(handler)
    try:
        with (
            patch.dict(
                os.environ,
                {
                    "PAPERCLIP_API_URL": "http://paperclip.local",
                    "PAPERCLIP_API_KEY": "test-key",
                    "PAPERCLIP_COMPANY_ID": "comp-1",
                },
                clear=False,
            ),
            patch.object(bp, "PAPERCLIP_TERMINAL_COMMENT_GRACE_SECONDS", 1.0),
            patch.object(bp, "PAPERCLIP_TERMINAL_COMMENT_RETRY_INTERVAL_SECONDS", 0.01),
        ):
            verdict = call_paperclip_agent_llm(
                "US.NVDA",
                "2026-12-31",
                "2026-12-31T09:45:00-05:00",
                {},
                [],
                http_client=FakeClient(),
                timeout_seconds=10.0,
                poll_interval_seconds=0.01,
            )
    finally:
        bp.logger.removeHandler(handler)

    assert verdict["action"] == "BUY"
    assert verdict["confidence"] == 0.82
    assert verdict["error"] is None
    assert comment_calls == 3
    assert any("503" in msg for msg in warnings)


def test_paperclip_done_remaining_deadline_exhausted_no_extra_grace():
    import bridge.src.backtest_providers as bp

    comment_calls = 0
    now = [100.0]

    def fake_monotonic():
        return now[0]

    class FakeResp:
        def __init__(self, status_code, data):
            self.status_code = status_code
            self._data = data
            self.text = "{}"

        def json(self):
            return self._data

    class FakeClient:
        def request(self, method, url, headers=None, timeout=None, json=None):
            nonlocal comment_calls
            if method == "GET" and "/api/agents/" in url:
                return FakeResp(200, {"status": "idle"})
            if method == "POST" and url.endswith("/issues"):
                return FakeResp(201, {"id": "iss-bt-deadline"})
            if method == "GET" and url.endswith("/comments"):
                comment_calls += 1
                return FakeResp(200, [])
            if method == "GET" and url.endswith("/issues/iss-bt-deadline"):
                # Simulate GET /issues/{id} finishing right past global deadline.
                now[0] = 115.0
                return FakeResp(200, {"status": "done"})
            if method == "PATCH" and url.endswith("/issues/iss-bt-deadline"):
                return FakeResp(200, {"status": "cancelled"})
            raise AssertionError(f"Unexpected call: {method} {url}")

    with (
        patch.dict(
            os.environ,
            {
                "PAPERCLIP_API_URL": "http://paperclip.local",
                "PAPERCLIP_API_KEY": "test-key",
                "PAPERCLIP_COMPANY_ID": "comp-1",
            },
            clear=False,
        ),
        patch.object(bp, "PAPERCLIP_TERMINAL_COMMENT_GRACE_SECONDS", 5.0),
        patch.object(bp, "PAPERCLIP_TERMINAL_COMMENT_RETRY_INTERVAL_SECONDS", 0.5),
        patch.object(bp.time, "monotonic", side_effect=fake_monotonic),
    ):
        verdict = call_paperclip_agent_llm(
            "US.NVDA",
            "2026-12-31",
            "2026-12-31T09:45:00-05:00",
            {},
            [],
            http_client=FakeClient(),
            timeout_seconds=10.0,
            poll_interval_seconds=0.01,
        )
    assert verdict["action"] == "SKIP"
    assert verdict["error"] == "TERMINAL_NO_VERDICT"
    assert comment_calls == 2  # 1 loop check + 1 immediate terminal check, 0 extra grace retries


def test_paperclip_done_cancel_during_grace_window():
    import threading
    import bridge.src.backtest_providers as bp

    cancel_event = threading.Event()
    comment_calls = 0

    class FakeResp:
        def __init__(self, status_code, data):
            self.status_code = status_code
            self._data = data
            self.text = "{}"

        def json(self):
            return self._data

    class FakeClient:
        def request(self, method, url, headers=None, timeout=None, json=None):
            nonlocal comment_calls
            if method == "GET" and "/api/agents/" in url:
                return FakeResp(200, {"status": "idle"})
            if method == "POST" and url.endswith("/issues"):
                return FakeResp(201, {"id": "iss-bt-cancel-grace"})
            if method == "GET" and url.endswith("/comments"):
                comment_calls += 1
                if comment_calls == 2:
                    cancel_event.set()
                return FakeResp(200, [])
            if method == "GET" and url.endswith("/issues/iss-bt-cancel-grace"):
                return FakeResp(200, {"status": "done"})
            if method == "PATCH" and url.endswith("/issues/iss-bt-cancel-grace"):
                return FakeResp(200, {"status": "cancelled"})
            raise AssertionError(f"Unexpected call: {method} {url}")

    with (
        patch.dict(
            os.environ,
            {
                "PAPERCLIP_API_URL": "http://paperclip.local",
                "PAPERCLIP_API_KEY": "test-key",
                "PAPERCLIP_COMPANY_ID": "comp-1",
            },
            clear=False,
        ),
        patch.object(bp, "PAPERCLIP_TERMINAL_COMMENT_GRACE_SECONDS", 5.0),
        patch.object(bp, "PAPERCLIP_TERMINAL_COMMENT_RETRY_INTERVAL_SECONDS", 0.5),
    ):
        verdict = call_paperclip_agent_llm(
            "US.NVDA",
            "2026-12-31",
            "2026-12-31T09:45:00-05:00",
            {},
            [],
            http_client=FakeClient(),
            timeout_seconds=10.0,
            poll_interval_seconds=0.01,
            cancel_event=cancel_event,
        )
    assert verdict["action"] == "SKIP"
    assert verdict["error"] == "CANCELLED"
    assert comment_calls == 2


def test_paperclip_blocked_and_cancelled_skip_grace_window():
    import bridge.src.backtest_providers as bp

    for terminal_status in ("blocked", "cancelled"):
        comment_calls = 0

        class FakeResp:
            def __init__(self, status_code, data):
                self.status_code = status_code
                self._data = data
                self.text = "{}"

            def json(self):
                return self._data

        class FakeClient:
            def request(self, method, url, headers=None, timeout=None, json=None):
                nonlocal comment_calls
                if method == "GET" and "/api/agents/" in url:
                    return FakeResp(200, {"status": "idle"})
                if method == "POST" and url.endswith("/issues"):
                    return FakeResp(201, {"id": f"iss-bt-{terminal_status}"})
                if method == "GET" and url.endswith("/comments"):
                    comment_calls += 1
                    return FakeResp(200, [])
                if method == "GET" and url.endswith(f"/issues/iss-bt-{terminal_status}"):
                    return FakeResp(200, {"status": terminal_status})
                if method == "PATCH" and url.endswith(f"/issues/iss-bt-{terminal_status}"):
                    return FakeResp(200, {"status": "cancelled"})
                raise AssertionError(f"Unexpected call: {method} {url}")

        with (
            patch.dict(
                os.environ,
                {
                    "PAPERCLIP_API_URL": "http://paperclip.local",
                    "PAPERCLIP_API_KEY": "test-key",
                    "PAPERCLIP_COMPANY_ID": "comp-1",
                },
                clear=False,
            ),
            patch.object(bp, "PAPERCLIP_TERMINAL_COMMENT_GRACE_SECONDS", 5.0),
            patch.object(bp, "PAPERCLIP_TERMINAL_COMMENT_RETRY_INTERVAL_SECONDS", 0.5),
        ):
            verdict = call_paperclip_agent_llm(
                "US.NVDA",
                "2026-12-31",
                "2026-12-31T09:45:00-05:00",
                {},
                [],
                http_client=FakeClient(),
                timeout_seconds=10.0,
                poll_interval_seconds=0.01,
            )
        assert verdict["action"] == "SKIP"
        assert verdict["error"] == "TERMINAL_NO_VERDICT"
        assert comment_calls == 2, f"Expected 2 comment calls for {terminal_status}, got {comment_calls}"


def test_openai_compat_precedence_over_paperclip():
    with patch.dict(
        os.environ,
        {
            "BACKTEST_LLM_BASE_URL": "https://api.example.com/v1",
            "BACKTEST_LLM_API_KEY": "sk-test",
            "BACKTEST_LLM_MODEL": "test-model",
            "PAPERCLIP_API_URL": "http://paperclip.local",
            "PAPERCLIP_API_KEY": "pc-key",
            "PAPERCLIP_COMPANY_ID": "comp-1",
        },
        clear=False,
    ):
        assert get_active_llm_backend() == "openai_compat"


def test_paperclip_preflight_http_error_and_queued_fail_closed():
    calls = []

    class FakeResp:
        def __init__(self, status_code, data):
            self.status_code = status_code
            self._data = data
            self.text = "{}"

        def json(self):
            return self._data

    class FakeClient:
        def __init__(self, resp):
            self._resp = resp

        def request(self, method, url, headers=None, timeout=None, json=None):
            calls.append((method, url))
            return self._resp

    env = {
        "PAPERCLIP_API_URL": "http://paperclip.local",
        "PAPERCLIP_API_KEY": "test-key",
        "PAPERCLIP_COMPANY_ID": "comp-1",
    }
    with patch.dict(os.environ, env, clear=False):
        v_503 = call_paperclip_agent_llm(
            "US.NVDA",
            "2026-12-22",
            "2026-12-22T10:00:00-05:00",
            {},
            [],
            http_client=FakeClient(FakeResp(503, {})),
            idle_wait_seconds=0.0,
        )
        assert v_503["action"] == "SKIP"
        assert v_503["error"] == "PREFLIGHT_HTTP_503"

        v_queued = call_paperclip_agent_llm(
            "US.NVDA",
            "2026-12-22",
            "2026-12-22T10:00:00-05:00",
            {},
            [],
            http_client=FakeClient(FakeResp(200, {"status": "queued"})),
            idle_wait_seconds=0.0,
        )
        assert v_queued["action"] == "SKIP"
        assert v_queued["error"] == "AGENT_BUSY"
    assert len(calls) == 2  # Never POSTs an issue


def test_paperclip_timeout_cancels_issue_and_nan_confidence_safe():
    from bridge.src.backtest_providers import _extract_verdict_json

    nan_verdict = _extract_verdict_json('{"action":"BUY","confidence":"NaN","rationale":"edge"}')
    assert nan_verdict is not None
    assert nan_verdict["confidence"] == 0.0
    inf_verdict = _extract_verdict_json('{"action":"BUY","confidence":"Infinity","rationale":"edge"}')
    assert inf_verdict is not None
    assert inf_verdict["confidence"] == 0.0
    bool_verdict = _extract_verdict_json('{"action":"BUY","confidence":true,"rationale":"edge"}')
    assert bool_verdict is not None
    assert bool_verdict["confidence"] == 0.0

    calls = []

    class FakeResp:
        def __init__(self, status_code, data):
            self.status_code = status_code
            self._data = data
            self.text = "{}"

        def json(self):
            return self._data

    class FakeClient:
        def request(self, method, url, headers=None, timeout=None, json=None):
            calls.append((method, url, json))
            if method == "GET" and "/api/agents/" in url:
                return FakeResp(200, {"status": "idle"})
            if method == "POST" and url.endswith("/issues"):
                return FakeResp(201, {"id": "iss-bt-timeout"})
            if method == "GET" and url.endswith("/comments"):
                return FakeResp(200, [])
            if method == "GET" and url.endswith("/issues/iss-bt-timeout"):
                return FakeResp(200, {"status": "in_progress"})
            if method == "PATCH" and url.endswith("/issues/iss-bt-timeout"):
                return FakeResp(200, {"status": "cancelled"})
            raise AssertionError(f"Unexpected call: {method} {url}")

    with patch.dict(
        os.environ,
        {
            "PAPERCLIP_API_URL": "http://paperclip.local",
            "PAPERCLIP_API_KEY": "test-key",
            "PAPERCLIP_COMPANY_ID": "comp-1",
        },
        clear=False,
    ):
        verdict = call_paperclip_agent_llm(
            "US.NVDA",
            "2026-12-22",
            "2026-12-22T10:00:00-05:00",
            {},
            [],
            http_client=FakeClient(),
            timeout_seconds=1.0,
            poll_interval_seconds=0.3,
        )
    assert verdict["action"] == "SKIP"
    assert verdict["error"] == "TIMEOUT"
    assert any(m == "PATCH" and u.endswith("/issues/iss-bt-timeout") and b == {"status": "cancelled"} for m, u, b in calls)


def test_decision_log_keeps_all_repeated_skip_rows_and_matches_summary(tmp_path: Path):
    """Regression: repeated per-tick SKIP rows must not be deduplicated out of decision_log."""
    source_db = tmp_path / "full_log.sqlite"
    cache_db = tmp_path / "full_log_cache.sqlite"
    _create_source_db(source_db, min_price=5.0, trading_mode="DAY")

    def fake_fetcher(symbol, interval, start_date, end_date):
        return {
            "status": "OK",
            "is_complete": True,
            "error": None,
            "candles": [
                {"time": "2026-12-22 09:45:00", "open": 2.0, "high": 2.1, "low": 1.9, "close": 2.05, "volume": 1000},
                {"time": "2026-12-22 09:55:00", "open": 2.05, "high": 2.2, "low": 2.0, "close": 2.15, "volume": 1200},
                {"time": "2026-12-22 10:05:00", "open": 2.15, "high": 2.3, "low": 2.1, "close": 2.25, "volume": 1400},
                {"time": "2026-12-22 10:15:00", "open": 2.25, "high": 2.4, "low": 2.2, "close": 2.35, "volume": 1600},
            ],
        }

    cache = BacktestKlineCache(cache_db_path=cache_db, fetcher=fake_fetcher, max_new_fetches=5, allow_fetch=True)
    cfg = BacktestConfig(
        from_date="2026-12-22",
        to_date="2026-12-22",
        source="orders",
        trading_mode="DAY",
        interval="5m",
        entry_start="09:45:00",
        entry_cutoff="10:15:00",
        eod_cutoff="10:25:00",
        scan_interval_seconds=600,
    )
    out = run_full_system_backtest(
        source_db,
        cache,
        cfg,
        data_provider="moomoo_subscribed",
        decision_engine="rule_based",
        symbols=["US.PENNY"],
    )
    penny_skips = [
        r for r in out["decision_log"]
        if r["symbol"] == "US.PENNY" and r["decision"] == "SKIP"
    ]
    assert len(penny_skips) == 3
    assert penny_skips[0]["sim_time"] != penny_skips[-1]["sim_time"]
    raw_skip_rows = sum(1 for r in out["decision_log"] if r["decision"] == "SKIP")
    assert out["summary"]["filtered_out"] == raw_skip_rows
    assert out["meta"]["skip_counts_by_reason"].get("PRICE_LOW", 0) == 3
    assert out["meta"]["raw_skip_total"] == 3
    assert out["meta"]["raw_no_data_total"] == 0
    assert out["meta"]["decision_log_truncated"] is False


def test_paperclip_preflight_and_post_verdict_wait_for_agent_idle():
    """Regression: sequential calls wait through running->idle instead of skipping AGENT_BUSY."""
    from bridge.src.paperclip_dispatcher import HAZIQ_AGENT_ID

    calls = []
    agent_states = iter(["running", "running", "idle", "running", "idle"])

    class FakeResp:
        def __init__(self, status_code, data):
            self.status_code = status_code
            self._data = data
            self.text = "{}"

        def json(self):
            return self._data

    class FakeClient:
        def request(self, method, url, headers=None, timeout=None, json=None):
            calls.append((method, url, json))
            if method == "GET" and f"/api/agents/{HAZIQ_AGENT_ID}" in url:
                return FakeResp(200, {"status": next(agent_states)})
            if method == "POST" and url.endswith("/issues"):
                return FakeResp(201, {"id": "iss-bt-wait"})
            if method == "GET" and url.endswith("/comments"):
                return FakeResp(200, [{"authorAgentId": HAZIQ_AGENT_ID, "body": '{"action":"SKIP","confidence":0.5,"rationale":"ok"}'}])
            if method == "GET" and url.endswith("/issues/iss-bt-wait"):
                return FakeResp(200, {"status": "done"})
            raise AssertionError(f"Unexpected call: {method} {url}")

    env = {
        "PAPERCLIP_API_URL": "http://paperclip.local",
        "PAPERCLIP_API_KEY": "test-key",
        "PAPERCLIP_COMPANY_ID": "comp-1",
    }
    with patch.dict(os.environ, env, clear=False):
        verdict = call_paperclip_agent_llm(
            "US.NVDA",
            "2026-12-22",
            "2026-12-22T10:00:00-05:00",
            {},
            [],
            http_client=FakeClient(),
            timeout_seconds=5.0,
            poll_interval_seconds=0.01,
            idle_wait_seconds=1.0,
        )
    assert verdict["action"] == "SKIP"
    assert "error" not in verdict or verdict["error"] is None
    assert sum(1 for m, u, _ in calls if m == "GET" and f"/api/agents/{HAZIQ_AGENT_ID}" in u) == 5
    assert not any(m == "PATCH" for m, _, _ in calls)


def test_paperclip_post_verdict_timeout_and_http_error_return_verdict():
    from bridge.src.paperclip_dispatcher import HAZIQ_AGENT_ID

    for post_mode in ("timeout", "http_503"):
        calls = []
        agent_hits = 0

        class FakeResp:
            def __init__(self, status_code, data):
                self.status_code = status_code
                self._data = data
                self.text = "{}"

            def json(self):
                return self._data

        class FakeClient:
            def request(self, method, url, headers=None, timeout=None, json=None):
                nonlocal agent_hits
                calls.append((method, url, json))
                if method == "GET" and f"/api/agents/{HAZIQ_AGENT_ID}" in url:
                    agent_hits += 1
                    if agent_hits == 1:
                        return FakeResp(200, {"status": "idle"})
                    if post_mode == "http_503":
                        return FakeResp(503, {})
                    return FakeResp(200, {"status": "running"})
                if method == "POST" and url.endswith("/issues"):
                    return FakeResp(201, {"id": "iss-bt-post"})
                if method == "GET" and url.endswith("/comments"):
                    return FakeResp(200, [{"authorAgentId": HAZIQ_AGENT_ID, "body": '{"action":"BUY","confidence":0.9,"rationale":"keep"}'}])
                if method == "GET" and url.endswith("/issues/iss-bt-post"):
                    return FakeResp(200, {"status": "in_progress"})
                if method == "PATCH" and url.endswith("/issues/iss-bt-post"):
                    return FakeResp(200, {"status": "cancelled"})
                raise AssertionError(f"Unexpected call: {method} {url}")

        env = {
            "PAPERCLIP_API_URL": "http://paperclip.local",
            "PAPERCLIP_API_KEY": "test-key",
            "PAPERCLIP_COMPANY_ID": "comp-1",
        }
        with patch.dict(os.environ, env, clear=False):
            verdict = call_paperclip_agent_llm(
                "US.NVDA",
                "2026-12-22",
                "2026-12-22T10:00:00-05:00",
                {},
                [],
                http_client=FakeClient(),
                timeout_seconds=5.0,
                poll_interval_seconds=0.01,
                idle_wait_seconds=0.05,
            )
        assert verdict["action"] == "BUY"
        assert verdict["confidence"] == 0.9
        # Non-terminal issue must still be cancelled to avoid leaking open [BACKTEST] issues.
        assert any(m == "PATCH" and u.endswith("/issues/iss-bt-post") and b == {"status": "cancelled"} for m, u, b in calls)


def test_paperclip_refetch_error_skips_cancel_on_verdict():
    from bridge.src.paperclip_dispatcher import HAZIQ_AGENT_ID

    calls = []

    class FakeResp:
        def __init__(self, status_code, data):
            self.status_code = status_code
            self._data = data
            self.text = "{}"

        def json(self):
            return self._data

    class FakeClient:
        def request(self, method, url, headers=None, timeout=None, json=None):
            calls.append((method, url, json))
            if method == "GET" and f"/api/agents/{HAZIQ_AGENT_ID}" in url:
                return FakeResp(200, {"status": "idle"})
            if method == "POST" and url.endswith("/issues"):
                return FakeResp(201, {"id": "iss-bt-refetch"})
            if method == "GET" and url.endswith("/comments"):
                return FakeResp(200, [{"authorAgentId": HAZIQ_AGENT_ID, "body": '{"action":"SKIP","confidence":0.4,"rationale":"ok"}'}])
            if method == "GET" and url.endswith("/issues/iss-bt-refetch"):
                return FakeResp(503, {})
            raise AssertionError(f"Unexpected call: {method} {url}")

    env = {
        "PAPERCLIP_API_URL": "http://paperclip.local",
        "PAPERCLIP_API_KEY": "test-key",
        "PAPERCLIP_COMPANY_ID": "comp-1",
    }
    with patch.dict(os.environ, env, clear=False):
        verdict = call_paperclip_agent_llm(
            "US.NVDA",
            "2026-12-22",
            "2026-12-22T10:00:00-05:00",
            {},
            [],
            http_client=FakeClient(),
            timeout_seconds=5.0,
            poll_interval_seconds=0.01,
            idle_wait_seconds=0.0,
        )
    assert verdict["action"] == "SKIP"
    assert not any(m == "PATCH" for m, _, _ in calls)


def test_paperclip_idle_wait_env_override_and_bva():
    from bridge.src.backtest_providers import PAPERCLIP_BACKTEST_IDLE_WAIT_SECONDS, _resolve_idle_wait_seconds

    with patch.dict(os.environ, {"PAPERCLIP_BACKTEST_IDLE_WAIT_SECONDS": "4.25"}, clear=False):
        assert _resolve_idle_wait_seconds(None) == 4.25
    with patch.dict(os.environ, {"PAPERCLIP_BACKTEST_IDLE_WAIT_SECONDS": "not-a-number"}, clear=False):
        assert _resolve_idle_wait_seconds(None) == PAPERCLIP_BACKTEST_IDLE_WAIT_SECONDS
    with patch.dict(os.environ, {"PAPERCLIP_BACKTEST_IDLE_WAIT_SECONDS": "-5"}, clear=False):
        assert _resolve_idle_wait_seconds(None) == 0.0
    with patch.dict(os.environ, {"PAPERCLIP_BACKTEST_IDLE_WAIT_SECONDS": "NaN"}, clear=False):
        assert _resolve_idle_wait_seconds(None) == 0.0
    with patch.dict(os.environ, {"PAPERCLIP_BACKTEST_IDLE_WAIT_SECONDS": "inf"}, clear=False):
        assert _resolve_idle_wait_seconds(None) == PAPERCLIP_BACKTEST_IDLE_WAIT_SECONDS
    with patch.dict(os.environ, {"PAPERCLIP_BACKTEST_IDLE_WAIT_SECONDS": "-inf"}, clear=False):
        assert _resolve_idle_wait_seconds(None) == 0.0
    with patch.dict(os.environ, {"PAPERCLIP_BACKTEST_IDLE_WAIT_SECONDS": "1e308"}, clear=False):
        assert _resolve_idle_wait_seconds(None) == 120.0
    assert _resolve_idle_wait_seconds(0.0) == 0.0
    assert _resolve_idle_wait_seconds(True) == PAPERCLIP_BACKTEST_IDLE_WAIT_SECONDS
    assert _resolve_idle_wait_seconds(False) == PAPERCLIP_BACKTEST_IDLE_WAIT_SECONDS

    # Verify call_paperclip_agent_llm honors env override end-to-end when idle_wait_seconds=None.
    from bridge.src.paperclip_dispatcher import HAZIQ_AGENT_ID

    env = {
        "PAPERCLIP_API_URL": "http://paperclip.local",
        "PAPERCLIP_API_KEY": "test-key",
        "PAPERCLIP_COMPANY_ID": "comp-1",
        "PAPERCLIP_BACKTEST_IDLE_WAIT_SECONDS": "0",
    }

    class FakeResp:
        def __init__(self, status_code, data):
            self.status_code = status_code
            self._data = data
            self.text = "{}"

        def json(self):
            return self._data

    seen_calls = []

    class FakeClient:
        def request(self, method, url, headers=None, timeout=None, json=None):
            seen_calls.append((method, url))
            return FakeResp(200, {"status": "running"})

    with patch.dict(os.environ, env, clear=False):
        verdict = call_paperclip_agent_llm(
            "US.NVDA",
            "2026-12-22",
            "2026-12-22T10:00:00-05:00",
            {},
            [],
            http_client=FakeClient(),
            poll_interval_seconds=0.01,
        )
    assert verdict["error"] == "AGENT_BUSY"
    assert len(seen_calls) == 1 and f"/api/agents/{HAZIQ_AGENT_ID}" in seen_calls[0][1]

    # Verify malformed/missing/non-string/unknown agent status fails closed instead of proceeding as idle.
    for bad_payload in ([], {}, {"status": None}, {"status": ""}, {"status": True}, {"status": 123}, {"status": ["running"]}, {"status": "error"}, {"status": "starting"}):
        class BadClient:
            def request(self, method, url, headers=None, timeout=None, json=None):
                return FakeResp(200, bad_payload)

        with patch.dict(os.environ, env, clear=False):
            v_bad = call_paperclip_agent_llm(
                "US.NVDA", "2026-12-22", "2026-12-22T10:00:00-05:00", {}, [], http_client=BadClient()
            )
        assert v_bad["action"] == "SKIP"
        assert v_bad["error"] == "INVALID_AGENT_STATUS"


def test_paperclip_backend_meta_unlimited_calls(tmp_path: Path):
    source_db = tmp_path / "source.sqlite"
    cache_db = tmp_path / "yahoo_cache.sqlite"
    _create_source_db(source_db, min_price=5.0, trading_mode="DAY")

    def fake_fetcher(symbol, interval, start_date, end_date):
        return {
            "status": "OK",
            "is_complete": True,
            "error": None,
            "candles": [
                {"time": "2026-12-22 09:45:00", "open": 100.0, "high": 101.0, "low": 99.5, "close": 100.5, "volume": 1000},
                {"time": "2026-12-22 10:05:00", "open": 100.5, "high": 101.5, "low": 100.0, "close": 101.0, "volume": 1200},
            ],
        }

    cache = BacktestKlineCache(cache_db_path=cache_db, fetcher=fake_fetcher, max_new_fetches=10, allow_fetch=True)
    cfg = BacktestConfig(
        from_date="2026-12-22",
        to_date="2026-12-22",
        source="orders",
        trading_mode="DAY",
        interval="5m",
        sl_pct=0.02,
        tp_pct=0.04,
        starting_equity=10000.0,
    )
    symbols = [f"US.SYM{i}" for i in range(7)]
    with patch.dict(
        os.environ,
        {
            "BACKTEST_LLM_BASE_URL": "",
            "BACKTEST_LLM_API_KEY": "",
            "BACKTEST_LLM_MODEL": "",
            "PAPERCLIP_API_URL": "http://paperclip.local",
            "PAPERCLIP_API_KEY": "test-key",
            "PAPERCLIP_COMPANY_ID": "comp-1",
        },
        clear=False,
    ), patch("bridge.src.backtest_simulator.call_stateless_llm", return_value={"action": "SKIP", "confidence": 0.0, "rationale": "ok"}):
        result = run_full_system_backtest(
            source_db,
            cache,
            cfg,
            data_provider="yahoo",
            decision_engine="llm",
            symbols=symbols,
        )
    assert result["meta"]["llm_backend"] == "paperclip"
    assert result["meta"]["llm_call_cap"] is None
    assert result["meta"]["sim_mode"] == "continuous_intraday"
    # 7 symbols * 2 bars inside Rule 6 window = 14 calls (> old cap of 5)
    assert result["meta"]["llm_calls_used"] == 14


def test_yahoo_spark_parser_and_broad_l0_funnel():
    from bridge.src.backtest_providers import parse_yahoo_spark_payload
    from bridge.src.backtest_simulator import screen_broad_universe_l0

    spark_payload = {
        "spark": {
            "result": [
                {
                    "symbol": "NVDA",
                    "response": [
                        {
                            "timestamp": [1734705000, 1734964200],  # 2024-12-20, 2024-12-23
                            "indicators": {
                                "quote": [
                                    {
                                        "open": [130.0, 132.0],
                                        "high": [135.0, 140.0],
                                        "low": [129.0, 131.0],
                                        "close": [134.0, 139.0],
                                        "volume": [1000, 3000],
                                    }
                                ]
                            },
                        }
                    ],
                },
                {
                    "symbol": "BAD",
                    "response": [
                        {
                            "timestamp": [1734964200],
                            "indicators": {"quote": [{"close": [float("nan")], "volume": [100]}]},
                        }
                    ],
                },
            ]
        }
    }
    parsed = parse_yahoo_spark_payload(spark_payload)
    assert "US.NVDA" in parsed
    assert len(parsed["US.NVDA"]) == 2
    assert "US.BAD" not in parsed

    # Strict < as_of_date anti-leak test: future bar on 2024-12-25 MUST be ignored
    daily = {
        "US.PENNY": [{"date": "2024-12-23", "open": 2.0, "high": 2.5, "low": 1.9, "close": 2.2, "volume": 50000}],
        "US.QUIET": [
            {"date": "2024-12-22", "open": 50.0, "high": 50.5, "low": 49.5, "close": 50.0, "volume": 1000},
            {"date": "2024-12-23", "open": 50.0, "high": 50.2, "low": 49.8, "close": 50.1, "volume": 1000},
        ],
        "US.ACTIVE": [
            {"date": "2024-12-22", "open": 100.0, "high": 101.0, "low": 99.0, "close": 100.0, "volume": 1000},
            {"date": "2024-12-23", "open": 100.0, "high": 110.0, "low": 99.0, "close": 108.0, "volume": 5000},
        ],
        "US.FUTUREONLY": [
            {"date": "2024-12-25", "open": 100.0, "high": 150.0, "low": 99.0, "close": 145.0, "volume": 99999},
        ],
    }
    selected, counts = screen_broad_universe_l0(
        daily,
        as_of_date="2024-12-24",
        min_price=5.0,
        max_price=500.0,
        min_rvol=0.0,
        top_n=2,
    )
    assert counts["pool_size"] == 4
    assert counts["stage2_quality_passed"] == 2  # PENNY & FUTUREONLY excluded
    assert selected == ["US.ACTIVE", "US.QUIET"]
    assert "US.FUTUREONLY" not in selected

    # Dynamic spark range selection & NaN close / unsorted bar handling
    from bridge.src.backtest_simulator import _resolve_spark_range
    from datetime import timedelta
    today = datetime.now(timezone.utc).date()
    assert _resolve_spark_range((today - timedelta(days=5)).strftime("%Y-%m-%d")) == "1mo"
    assert _resolve_spark_range((today - timedelta(days=45)).strftime("%Y-%m-%d")) == "3mo"
    assert _resolve_spark_range((today - timedelta(days=120)).strftime("%Y-%m-%d")) == "6mo"
    assert _resolve_spark_range((today - timedelta(days=240)).strftime("%Y-%m-%d")) == "1y"

    unsorted_nan = {
        "US.NANCLOSE": [{"date": "2024-12-23", "open": 10.0, "high": 11.0, "low": 9.0, "close": float("nan"), "volume": 1000}],
        "US.EMPTYDATE": [{"date": "", "open": 20.0, "high": 21.0, "low": 19.0, "close": 20.5, "volume": 1000}],
        "US.UNSORTED": [
            {"date": "2024-12-23", "open": 100.0, "high": 105.0, "low": 99.0, "close": 104.0, "volume": float("nan")},
            {"date": "2024-12-22", "open": 95.0, "high": 99.0, "low": 94.0, "close": 98.0, "volume": 1000},
        ],
    }
    unsorted_sel, nan_counts = screen_broad_universe_l0(unsorted_nan, as_of_date="2024-12-24", min_price=5.0, max_price=500.0)
    assert nan_counts["stage2_quality_passed"] == 1
    assert unsorted_sel == ["US.UNSORTED"]


def test_yahoo_screener_spark_429_and_db_symbols(tmp_path: Path):
    from bridge.src.backtest_providers import fetch_yahoo_screener_symbols, fetch_yahoo_spark_daily_batch
    from bridge.src.backtest_simulator import load_historical_db_symbols

    # 1. fetch_yahoo_screener_symbols filters out non-alpha tickers & stops on 429
    calls = []

    class FakeResp:
        def __init__(self, code, data):
            self.status_code = code
            self._data = data

        def json(self):
            return self._data

    class ScreenerClient:
        def get(self, url, headers=None, timeout=None):
            calls.append(url)
            if "most_actives" in url:
                return FakeResp(200, {"finance": {"result": [{"quotes": [{"symbol": "NVDA"}, {"symbol": "BRK-B"}, {"symbol": "^GSPC"}, {"symbol": "AMD"}]}]}})
            return FakeResp(429, {})

    scr = fetch_yahoo_screener_symbols(count_per_screener=10, http_client=ScreenerClient())
    assert scr == ["US.NVDA", "US.AMD"]

    # 2. fetch_yahoo_spark_daily_batch stops immediately on 429
    spark_calls = []

    class Spark429Client:
        def get(self, url, headers=None, timeout=None):
            spark_calls.append(url)
            return FakeResp(429, {})

    res = fetch_yahoo_spark_daily_batch([f"S{i}" for i in range(45)], batch_size=20, delay_seconds=0.0, http_client=Spark429Client())
    assert res == {}
    assert len(spark_calls) == 1

    # 3. load_historical_db_symbols reads safely even if only one table exists
    db = tmp_path / "hist.sqlite"
    conn = sqlite3.connect(str(db))
    conn.execute("CREATE TABLE paper_orders (symbol TEXT)")
    conn.execute("INSERT INTO paper_orders VALUES ('US.PLTR'), ('nvda'), ('')")
    conn.commit()
    conn.close()
    assert load_historical_db_symbols(db) == ["US.PLTR", "US.NVDA"]

    # 4. End-to-end meta.l0_funnel fallback flag & pool_size == len(pool)
    cache_db = tmp_path / "cache.sqlite"
    cache = BacktestKlineCache(cache_db_path=cache_db, fetcher=lambda *a: {"status": "OK", "candles": [], "is_complete": False}, max_new_fetches=0, allow_fetch=False)
    cfg = BacktestConfig(from_date="2026-12-22", to_date="2026-12-22", source="orders", trading_mode="DAY", interval="5m")
    out = run_full_system_backtest(
        db,
        cache,
        cfg,
        data_provider="yahoo",
        broad_pool_fetcher=lambda: ["US.AMD", "US.TSLA"],
        spark_fetcher=lambda pool: {},
    )
    funnel = out["meta"]["l0_funnel"]
    assert funnel["fallback_used"] is False
    assert funnel["l0_data_source"] == "no_l0_data"
    assert funnel["spark_returned"] == 0
    assert funnel["pool_size"] >= 3
    assert funnel["sources"]["seed_defaults"] == 0
    assert funnel["stage4_kline_selected"] == 0
    assert out["meta"]["symbols_scanned"] == []
    assert any("NO_L0_DATA_FOR_DATE" in str(r.get("reason") or "") for r in out["decision_log"])


def test_kline_cache_force_refresh_bypasses_hit_falls_back_and_respects_budget(tmp_path: Path):
    cache_db = tmp_path / "refresh_cache.sqlite"
    seed_cache = BacktestKlineCache(cache_db_path=cache_db, allow_fetch=False)
    seed_cache.store_bars(
        "US.NVDA",
        "5m",
        [{"time": "2026-12-22 09:35:00", "open": 100.0, "high": 101.0, "low": 99.5, "close": 100.5, "volume": 1000}],
        "2026-12-22",
        "2026-12-22",
        is_complete=True,
    )

    # 1. force_refresh=True bypasses cache hit and returns fresh data
    calls = []

    def fresh_fetcher(sym, interval, s, e):
        calls.append((sym, interval, s, e))
        return {
            "status": "OK",
            "is_complete": True,
            "error": None,
            "candles": [
                {"time": "2026-12-22 09:35:00", "open": 105.0, "high": 106.0, "low": 104.5, "close": 105.5, "volume": 2000}
            ],
        }

    fresh_cache = BacktestKlineCache(
        cache_db_path=cache_db,
        fetcher=fresh_fetcher,
        max_new_fetches=5,
        allow_fetch=True,
        force_refresh=True,
    )
    bars = fresh_cache.get_bars("US.NVDA", "5m", "2026-12-22", "2026-12-22")
    assert len(calls) == 1
    assert bars[0]["close"] == 105.5

    # 2. force_refresh=True falls back to cached bars when fetcher fails
    err_cache = BacktestKlineCache(
        cache_db_path=cache_db,
        fetcher=lambda *a: {"status": "ERROR", "candles": [], "is_complete": False, "error": "boom"},
        max_new_fetches=5,
        allow_fetch=True,
        force_refresh=True,
    )
    bars_err = err_cache.get_bars("US.NVDA", "5m", "2026-12-22", "2026-12-22")
    assert len(bars_err) == 1
    assert bars_err[0]["close"] == 105.5

    # 3. force_refresh=True with max_new_fetches=0 skips fetcher and returns cached bars
    budget_calls = []

    def should_not_call(*a):
        budget_calls.append(a)
        return {"status": "OK", "candles": [], "is_complete": True, "error": None}

    capped_cache = BacktestKlineCache(
        cache_db_path=cache_db,
        fetcher=should_not_call,
        max_new_fetches=0,
        allow_fetch=True,
        force_refresh=True,
    )
    bars_capped = capped_cache.get_bars("US.NVDA", "5m", "2026-12-22", "2026-12-22")
    assert budget_calls == []
    assert bars_capped[0]["close"] == 105.5

    # 4. Non-boolean force_refresh MUST fail loudly with ValueError
    for bad_val in ("false", "true", 1, 0, None):
        try:
            BacktestKlineCache(cache_db_path=cache_db, force_refresh=bad_val)
            raise AssertionError(f"Expected ValueError for force_refresh={bad_val!r}")
        except ValueError:
            pass


def test_store_kline_fetch_policy_yahoo_fresh_and_moomoo_off_on(tmp_path: Path):
    from bridge.src.backtest_store import BacktestRunStore

    source_db = tmp_path / "source.sqlite"
    cache_db = tmp_path / "cache.sqlite"
    runs_db = tmp_path / "runs.sqlite"
    _create_source_db(source_db, min_price=5.0, trading_mode="DAY")

    class FakeClient:
        def get_cur_kline_with_sub(self, symbol, interval, num):
            return {"status": "OK", "candles": []}

        def get_history_kline(self, symbol, interval, num, start_date, end_date):
            return {"status": "OK", "candles": [], "is_complete": True}

        def get_kline_quota(self):
            return {"status": "HEALTHY", "connected": True, "remain_quota": 100}

    store = BacktestRunStore(
        runs_db_path=runs_db,
        source_db_path=source_db,
        cache_db_path=cache_db,
        client_provider=lambda: FakeClient(),
        recover_stale=False,
    )
    try:
        cfg = BacktestConfig(from_date="2026-12-22", to_date="2026-12-22", source="orders", trading_mode="DAY", interval="5m")

        # 1. Yahoo full_system forces allow_fetch=True and force_refresh=True in serialized params
        with patch.object(store._executor, "submit") as mock_submit:
            submitted_yahoo = store.submit_run(
                cfg,
                allow_fetch=False,
                max_new_fetches=5,
                engine_mode="full_system",
                data_provider="yahoo",
                symbols=["US.NVDA"],
            )
            assert submitted_yahoo["params"]["allow_fetch"] is True
            assert submitted_yahoo["params"]["force_refresh"] is True
            assert mock_submit.call_args.args[3] is True  # eff_allow_fetch forwarded to _execute_job

        # 2. Moomoo OFF calls build_moomoo_subscribed_fetcher (never build_opend_fetcher)
        conn = store._connect()
        with conn:
            conn.execute(
                "INSERT INTO backtest_runs (run_id, status, params_json, caller, created_at) VALUES (?, 'PENDING', '{}', '', '2026-12-22T00:00:00Z')",
                ("bt-test-off",),
            )
            conn.execute(
                "INSERT INTO backtest_runs (run_id, status, params_json, caller, created_at) VALUES (?, 'PENDING', '{}', '', '2026-12-22T00:00:00Z')",
                ("bt-test-on",),
            )
            conn.execute(
                "INSERT INTO backtest_runs (run_id, status, params_json, caller, created_at) VALUES (?, 'PENDING', '{}', '', '2026-12-22T00:00:00Z')",
                ("bt-test-yahoo",),
            )
        conn.close()

        called = []
        with patch("bridge.src.backtest_providers.build_moomoo_subscribed_fetcher") as mock_sub, \
             patch("bridge.src.backtest_store.build_opend_fetcher") as mock_opend, \
             patch("bridge.src.backtest_simulator.run_full_system_backtest") as mock_sim:
            mock_sub.return_value = lambda *a: {"status": "OK", "candles": [], "is_complete": True}
            mock_sim.side_effect = lambda src, cache, c, **kw: called.append(
                ("moomoo_off", cache.allow_fetch, cache.force_refresh)
            ) or {"summary": {}, "meta": {}}
            store._execute_job(
                "bt-test-off",
                cfg,
                allow_fetch=False,
                max_new_fetches=5,
                engine_mode="full_system",
                data_provider="moomoo_subscribed",
                symbols=["US.NVDA"],
            )
            assert mock_sub.called
            assert not mock_opend.called
            assert called == [("moomoo_off", True, False)]

        # 3. Moomoo ON calls build_opend_fetcher (never build_moomoo_subscribed_fetcher)
        called.clear()
        with patch("bridge.src.backtest_providers.build_moomoo_subscribed_fetcher") as mock_sub, \
             patch("bridge.src.backtest_store.build_opend_fetcher") as mock_opend, \
             patch("bridge.src.backtest_simulator.run_full_system_backtest") as mock_sim:
            mock_opend.return_value = lambda *a: {"status": "OK", "candles": [], "is_complete": True}
            mock_sim.side_effect = lambda src, cache, c, **kw: called.append(
                ("moomoo_on", cache.allow_fetch, cache.force_refresh)
            ) or {"summary": {}, "meta": {}}
            store._execute_job(
                "bt-test-on",
                cfg,
                allow_fetch=True,
                max_new_fetches=5,
                engine_mode="full_system",
                data_provider="moomoo_subscribed",
                symbols=["US.NVDA"],
            )
            assert mock_opend.called
            assert not mock_sub.called
            assert called == [("moomoo_on", True, False)]

        # 4. Yahoo _execute_job calls build_yahoo_fetcher with allow_fetch=True, force_refresh=True
        called.clear()
        with patch("bridge.src.backtest_providers.build_yahoo_fetcher") as mock_yahoo, \
             patch("bridge.src.backtest_simulator.run_full_system_backtest") as mock_sim:
            mock_yahoo.return_value = lambda *a: {"status": "OK", "candles": [], "is_complete": True}
            mock_sim.side_effect = lambda src, cache, c, **kw: called.append(
                ("yahoo_exec", cache.allow_fetch, cache.force_refresh)
            ) or {"summary": {}, "meta": {}}
            store._execute_job(
                "bt-test-yahoo",
                cfg,
                allow_fetch=True,
                max_new_fetches=5,
                engine_mode="full_system",
                data_provider="yahoo",
                symbols=["US.NVDA"],
            )
            assert mock_yahoo.called
            assert called == [("yahoo_exec", True, True)]
    finally:
        store.shutdown(wait=True, cancel_futures=False)


def test_broad_l0_funnel_runs_for_moomoo_when_symbols_omitted(tmp_path: Path):
    source_db = tmp_path / "moomoo_l0.sqlite"
    cache_db = tmp_path / "moomoo_cache.sqlite"
    _create_source_db(source_db, min_price=5.0, trading_mode="DAY")

    spark_seen = []
    kline_seen = []

    def fake_spark(pool):
        spark_seen.extend(pool)
        return {
            "US.AMD": [
                {"date": "2026-12-19", "open": 120.0, "high": 125.0, "low": 119.0, "close": 124.0, "volume": 50000},
                {"date": "2026-12-21", "open": 124.0, "high": 130.0, "low": 123.0, "close": 129.0, "volume": 120000},
            ],
            "US.PENNY": [
                {"date": "2026-12-21", "open": 2.0, "high": 2.2, "low": 1.9, "close": 2.1, "volume": 500000},
            ],
        }

    def fake_kline(sym, interval, s, e):
        kline_seen.append(sym)
        return {"status": "OK", "candles": [], "is_complete": False, "error": None}

    cache = BacktestKlineCache(cache_db_path=cache_db, fetcher=fake_kline, max_new_fetches=5, allow_fetch=True)
    cfg = BacktestConfig(from_date="2026-12-22", to_date="2026-12-22", source="orders", trading_mode="DAY", interval="5m")
    out = run_full_system_backtest(
        source_db,
        cache,
        cfg,
        data_provider="moomoo_subscribed",
        broad_pool_fetcher=lambda: ["US.AMD", "US.PENNY"],
        spark_fetcher=fake_spark,
    )
    assert "US.AMD" in spark_seen
    assert "US.PENNY" in spark_seen
    # Only L0 survivor enters L1 K-line fetch
    assert kline_seen == ["US.AMD"]
    assert out["meta"]["l0_funnel"] is not None
    assert out["meta"]["l0_funnel"]["stage4_kline_selected"] == 1
    assert out["meta"]["l0_funnel"]["fallback_used"] is False


def test_continuous_loop_late_setup_reentry_cooldown_and_unique_refs(tmp_path: Path):
    source_db = tmp_path / "loop.sqlite"
    cache_db = tmp_path / "loop_cache.sqlite"
    _create_source_db(source_db, min_price=5.0, trading_mode="DAY")

    def fake_fetcher(symbol, interval, start_date, end_date):
        return {
            "status": "OK",
            "is_complete": True,
            "error": None,
            "candles": [
                # Early bars weak/low RVOL (outside 09:35 Rule 6 buffer, 09:45 weak), late breakout at 11:30 NY
                {"time": "2026-12-22 09:35:00", "open": 100.5, "high": 100.8, "low": 99.8, "close": 100.2, "volume": 5000},
                {"time": "2026-12-22 09:45:00", "open": 100.0, "high": 100.2, "low": 99.8, "close": 99.9, "volume": 1000},
                {"time": "2026-12-22 11:30:00", "open": 100.0, "high": 102.0, "low": 99.9, "close": 101.5, "volume": 6000},
                # Hits TP (+4% = 105.56) at 11:35 -> exits and starts 30m cooldown
                {"time": "2026-12-22 11:35:00", "open": 101.5, "high": 107.0, "low": 101.2, "close": 106.0, "volume": 4000},
                # Inside 30m cooldown (11:50) -> MUST NOT re-enter
                {"time": "2026-12-22 11:50:00", "open": 106.0, "high": 107.0, "low": 105.5, "close": 106.5, "volume": 5000},
                # Stabilize SMA closer so 12:10 breakout is not overextended (> 3% anti-chase)
                {"time": "2026-12-22 12:00:00", "open": 106.2, "high": 106.8, "low": 105.8, "close": 106.2, "volume": 4000},
                {"time": "2026-12-22 12:05:00", "open": 106.2, "high": 106.6, "low": 105.9, "close": 106.3, "volume": 4000},
                # After 30m cooldown (12:10) -> MUST re-enter with unique ref_id
                {"time": "2026-12-22 12:10:00", "open": 106.3, "high": 107.5, "low": 106.2, "close": 107.2, "volume": 10000},
                # EOD cutoff bar
                {"time": "2026-12-22 15:50:00", "open": 108.0, "high": 108.5, "low": 107.5, "close": 108.2, "volume": 2000},
            ],
        }

    cache = BacktestKlineCache(cache_db_path=cache_db, fetcher=fake_fetcher, max_new_fetches=5, allow_fetch=True)
    cfg = BacktestConfig(
        from_date="2026-12-22",
        to_date="2026-12-22",
        source="orders",
        trading_mode="DAY",
        interval="5m",
        sl_pct=0.02,
        tp_pct=0.04,
        starting_equity=10000.0,
        mode_exit_enforcement_enabled=True,
    )
    out = run_full_system_backtest(source_db, cache, cfg, data_provider="yahoo", decision_engine="rule_based", symbols=["US.NVDA"])
    trades = out["trades"]
    assert len(trades) == 2
    assert trades[0]["exit_reason"] == "TAKE_PROFIT"
    assert "11:30:00" in trades[0]["entry_time"]
    assert "12:10:00" in trades[1]["entry_time"]
    assert trades[1]["exit_reason"] == "EOD_CUTOFF"
    assert trades[0]["ref_id"] != trades[1]["ref_id"]
    assert all("sim_time" in row for row in out["decision_log"])


def test_continuous_loop_free_cash_guard_and_swing_mark_to_market(tmp_path: Path):
    source_db = tmp_path / "cash.sqlite"
    cache_db = tmp_path / "cash_cache.sqlite"
    _create_source_db(source_db, min_price=5.0, trading_mode="SWING")

    def fake_fetcher(symbol, interval, start_date, end_date):
        if symbol == "US.AAA":
            # Only present on day 1 (missing on day 2 to test SWING last_seen_bar fallback)
            return {
                "status": "OK",
                "is_complete": True,
                "error": None,
                "candles": [
                    {"time": "2026-12-22 10:00:00", "open": 400.0, "high": 405.0, "low": 399.0, "close": 404.0, "volume": 5000},
                ],
            }
        return {
            "status": "OK",
            "is_complete": True,
            "error": None,
            "candles": [
                {"time": "2026-12-22 10:05:00", "open": 450.0, "high": 455.0, "low": 449.0, "close": 452.0, "volume": 5000},
                {"time": "2026-12-23 10:00:00", "open": 452.0, "high": 454.0, "low": 450.0, "close": 453.0, "volume": 5000},
            ],
        }

    cache = BacktestKlineCache(cache_db_path=cache_db, fetcher=fake_fetcher, max_new_fetches=5, allow_fetch=True)
    cfg = BacktestConfig(
        from_date="2026-12-22",
        to_date="2026-12-23",
        source="orders",
        trading_mode="SWING",
        interval="5m",
        sl_pct=0.05,
        tp_pct=0.10,
        starting_equity=500.0,
    )
    out = run_full_system_backtest(
        source_db,
        cache,
        cfg,
        data_provider="yahoo",
        decision_engine="llm",
        symbols=["US.AAA", "US.BBB"],
        llm_caller=lambda **kw: {"action": "BUY", "confidence": 0.9, "rationale": "ok"},
    )
    # AAA consumes $404 out of $500 -> BBB ($452) MUST be blocked by free_cash guard
    assert len(out["trades"]) == 1
    assert out["trades"][0]["symbol"] == "US.AAA"
    assert out["trades"][0]["exit_reason"] == "MARK_TO_MARKET"
    assert "2026-12-22" in out["trades"][0]["exit_time"]
    assert any(r["stage"] == "L4/RULE1" for r in out["decision_log"])


def test_continuous_loop_intraday_news_visibility_and_dedup(tmp_path: Path):
    source_db = tmp_path / "news.sqlite"
    cache_db = tmp_path / "news_cache.sqlite"
    _create_source_db(source_db, min_price=5.0, trading_mode="DAY")

    def fake_fetcher(symbol, interval, start_date, end_date):
        return {
            "status": "OK",
            "is_complete": True,
            "error": None,
            "candles": [
                {"time": "2026-12-22 10:00:00", "open": 100.0, "high": 101.0, "low": 99.5, "close": 100.5, "volume": 1000},
                {"time": "2026-12-22 11:00:00", "open": 100.5, "high": 101.5, "low": 100.0, "close": 101.0, "volume": 1200},
            ],
        }

    # Published at 10:30 NY (15:30 UTC) -> MUST be hidden at 10:00 NY, visible at 11:00 NY
    raw_articles = [
        {"title": "Mid-day breakout news", "published_at": "2026-12-22T15:30:00Z"},
    ]
    seen_counts = []

    def spy_llm(**kw):
        seen_counts.append(len(kw["news_items"]))
        return {"action": "SKIP", "confidence": 0.0, "rationale": "check"}

    cache = BacktestKlineCache(cache_db_path=cache_db, fetcher=fake_fetcher, max_new_fetches=5, allow_fetch=True)
    cfg = BacktestConfig(from_date="2026-12-22", to_date="2026-12-22", source="orders", trading_mode="DAY", interval="5m")
    with patch("bridge.src.backtest_simulator.fetch_raw_news_range", return_value=raw_articles) as mock_raw:
        out = run_full_system_backtest(
            source_db,
            cache,
            cfg,
            data_provider="yahoo",
            decision_engine="llm",
            include_news=True,
            symbols=["US.NVDA"],
            llm_caller=spy_llm,
        )
    assert mock_raw.call_count == 1  # cached raw range once per (ny_date, sym)
    assert seen_counts == [0, 1]
    assert out["news_audit"]["used_news_count"] == 1
    assert out["news_audit"]["dropped_future_news"] == 1


def test_continuous_loop_skip_compaction_and_nan_confidence_sanitized(tmp_path: Path):
    source_db = tmp_path / "compact.sqlite"
    cache_db = tmp_path / "compact_cache.sqlite"
    _create_source_db(source_db, min_price=5.0, trading_mode="DAY")

    # Price < $5 changes every bar; dedup_key MUST emit only 1 L0/RULE4 SKIP row per day/symbol.
    def fake_fetcher(symbol, interval, start_date, end_date):
        if symbol == "US.PENNY":
            return {
                "status": "OK",
                "is_complete": True,
                "error": None,
                "candles": [
                    {"time": "2026-12-22 10:00:00", "open": 2.0, "high": 2.1, "low": 1.9, "close": 2.05, "volume": 1000},
                    {"time": "2026-12-22 10:05:00", "open": 2.05, "high": 2.2, "low": 2.0, "close": 2.15, "volume": 1200},
                    {"time": "2026-12-22 10:10:00", "open": 2.15, "high": 2.3, "low": 2.1, "close": 2.25, "volume": 1400},
                ],
            }
        return {
            "status": "OK",
            "is_complete": True,
            "error": None,
            "candles": [
                {"time": "2026-12-22 10:00:00", "open": 100.0, "high": 101.0, "low": 99.5, "close": 100.5, "volume": 1000},
                {"time": "2026-12-22 10:05:00", "open": 100.5, "high": 101.5, "low": 100.0, "close": 101.0, "volume": 1200},
            ],
        }

    cache = BacktestKlineCache(cache_db_path=cache_db, fetcher=fake_fetcher, max_new_fetches=5, allow_fetch=True)
    cfg = BacktestConfig(from_date="2026-12-22", to_date="2026-12-22", source="orders", trading_mode="DAY", interval="5m")
    out = run_full_system_backtest(
        source_db,
        cache,
        cfg,
        data_provider="yahoo",
        decision_engine="llm",
        symbols=["US.PENNY", "US.NVDA"],
        llm_caller=lambda **kw: {"action": "SKIP", "confidence": float("nan"), "rationale": "skip"},
    )
    penny_skips = [r for r in out["decision_log"] if r["symbol"] == "US.PENNY"]
    nvda_skips = [r for r in out["decision_log"] if r["symbol"] == "US.NVDA"]
    assert len(penny_skips) == 1
    assert len(nvda_skips) == 1
    assert nvda_skips[0]["confidence"] == 0.0


def test_live_parity_scan_interval_throttles_entries_not_exits(tmp_path: Path):
    source_db = tmp_path / "scan.sqlite"
    conn = sqlite3.connect(str(source_db))
    conn.execute(
        """
        CREATE TABLE screener_config (
            id INTEGER PRIMARY KEY,
            trading_mode TEXT,
            min_price REAL,
            max_price REAL,
            min_rvol REAL,
            max_rvol REAL,
            min_volume REAL,
            max_buying_power REAL,
            scan_interval_seconds INTEGER,
            allow_scale_in INTEGER
        )
        """
    )
    conn.execute(
        "INSERT INTO screener_config VALUES (1, 'DAY', 5.0, 500.0, 0.0, NULL, 0.0, NULL, 600, 0)"
    )
    conn.commit()
    conn.close()

    def fake_fetcher(sym, interval, s, e):
        return {
            "status": "OK",
            "is_complete": True,
            "error": None,
            "candles": [
                # 10:00 scan runs -> BUY
                {"time": "2026-12-22 10:00:00", "open": 100.0, "high": 100.5, "low": 99.8, "close": 100.2, "volume": 1000},
                # 10:05 non-scan tick -> exit sentinel STILL fires STOP_LOSS!
                {"time": "2026-12-22 10:05:00", "open": 97.0, "high": 97.5, "low": 95.0, "close": 96.0, "volume": 2000},
                # 10:10 scan tick (600s elapsed) -> NVDA is in 30m cooldown, MSFT is scanned
                {"time": "2026-12-22 10:10:00", "open": 96.0, "high": 96.5, "low": 95.5, "close": 96.2, "volume": 1500},
            ],
        }

    scan_times = []

    def spy_llm(**kw):
        scan_times.append((kw["symbol"], kw["sim_cutoff_iso"]))
        return {"action": "BUY" if kw["symbol"] == "US.NVDA" else "SKIP", "confidence": 0.9, "rationale": "ok"}

    cache = BacktestKlineCache(cache_db_path=tmp_path / "scan_cache.sqlite", fetcher=fake_fetcher, max_new_fetches=5, allow_fetch=True)
    cfg = BacktestConfig(from_date="2026-12-22", to_date="2026-12-22", source="orders", trading_mode="DAY", interval="5m", sl_pct=0.02, tp_pct=0.04)
    out = run_full_system_backtest(source_db, cache, cfg, data_provider="yahoo", decision_engine="llm", symbols=["US.NVDA", "US.MSFT"], llm_caller=spy_llm)
    assert out["meta"]["screener_config_used"]["scan_interval_seconds"] == 600
    # 10:00 scans both NVDA & MSFT; 10:05 throttled (exit still fires); 10:10 scans MSFT (NVDA in cooldown)
    assert [t[1][11:19] for t in scan_times] == ["10:00:00", "10:00:00", "10:10:00"]
    assert scan_times[2][0] == "US.MSFT"
    assert len(out["trades"]) == 1
    assert out["trades"][0]["exit_reason"] == "STOP_LOSS"
    assert "10:05:00" in out["trades"][0]["exit_time"]


def test_live_parity_max_bp_max_rvol_min_volume_and_legacy_defaults(tmp_path: Path):
    from bridge.src.backtest_simulator import load_active_screener_config, screen_broad_universe_l0

    # 1. Legacy schema missing new columns loads safe defaults
    legacy_db = tmp_path / "legacy.sqlite"
    _create_source_db(legacy_db, min_price=5.0, trading_mode="DAY")
    lcfg = load_active_screener_config(legacy_db)
    assert lcfg["scan_interval_seconds"] == 300
    assert lcfg["max_rvol"] is None
    assert lcfg["max_buying_power"] is None
    assert lcfg["min_volume"] == 0.0
    assert lcfg["allow_scale_in"] is True

    # 2. min_volume ADV20 filter in screen_broad_universe_l0
    daily_map = {
        "US.LIQUID": [
            {"date": "2026-12-19", "open": 50, "high": 52, "low": 49, "close": 51, "volume": 2_000_000},
            {"date": "2026-12-21", "open": 51, "high": 53, "low": 50, "close": 52, "volume": 2_200_000},
        ],
        "US.THIN": [
            {"date": "2026-12-19", "open": 50, "high": 52, "low": 49, "close": 51, "volume": 50_000},
            {"date": "2026-12-21", "open": 51, "high": 53, "low": 50, "close": 52, "volume": 60_000},
        ],
    }
    selected, _ = screen_broad_universe_l0(daily_map, as_of_date="2026-12-22", min_price=5.0, max_price=500.0, min_volume=500_000)
    assert selected == ["US.LIQUID"]

    # 3. Portfolio-wide max_buying_power ($500 cap with $400 open blocks $200 trade) + max_rvol
    cfg_db = tmp_path / "bp.sqlite"
    conn = sqlite3.connect(str(cfg_db))
    conn.execute(
        """
        CREATE TABLE screener_config (
            id INTEGER PRIMARY KEY, trading_mode TEXT, min_price REAL, max_price REAL,
            min_rvol REAL, max_rvol REAL, min_volume REAL, max_buying_power REAL,
            scan_interval_seconds INTEGER, allow_scale_in INTEGER
        )
        """
    )
    conn.execute("INSERT INTO screener_config VALUES (1, 'DAY', 5.0, 500.0, 0.0, 3.0, 0.0, 500.0, 300, 0)")
    conn.commit()
    conn.close()

    def bp_fetcher(sym, interval, s, e):
        if sym == "US.AAA":
            return {"status": "OK", "is_complete": True, "error": None, "candles": [{"time": "2026-12-22 10:00:00", "open": 400.0, "high": 402.0, "low": 399.0, "close": 400.0, "volume": 1000}]}
        if sym == "US.HOT":
            return {"status": "OK", "is_complete": True, "error": None, "candles": [
                {"time": "2026-12-22 09:35:00", "open": 20.0, "high": 20.5, "low": 19.8, "close": 20.0, "volume": 1000},
                {"time": "2026-12-22 10:00:00", "open": 20.0, "high": 21.0, "low": 19.9, "close": 20.5, "volume": 5000},  # 5x > max_rvol 3x
            ]}
        return {"status": "OK", "is_complete": True, "error": None, "candles": [{"time": "2026-12-22 10:00:00", "open": 200.0, "high": 202.0, "low": 199.0, "close": 200.0, "volume": 1000}]}

    cache = BacktestKlineCache(cache_db_path=tmp_path / "bp_cache.sqlite", fetcher=bp_fetcher, max_new_fetches=5, allow_fetch=True)
    cfg = BacktestConfig(from_date="2026-12-22", to_date="2026-12-22", source="orders", trading_mode="DAY", interval="5m", starting_equity=10000.0)
    out = run_full_system_backtest(
        cfg_db,
        cache,
        cfg,
        data_provider="yahoo",
        decision_engine="llm",
        symbols=["US.AAA", "US.BBB", "US.HOT"],
        llm_caller=lambda **kw: {"action": "BUY", "confidence": 0.9, "rationale": "ok"},
    )
    assert [t["symbol"] for t in out["trades"]] == ["US.AAA"]
    assert any(r["symbol"] == "US.BBB" and r["stage"] == "L4/RULE1" for r in out["decision_log"])
    assert any(r["symbol"] == "US.HOT" and "max 3.00x" in r["reason"] for r in out["decision_log"])

    # 4. Daily mode also enforces max_rvol
    def daily_fetcher(sym, interval, s, e):
        return {"status": "OK", "is_complete": True, "error": None, "candles": [
            {"time": "2026-12-19", "open": 20.0, "high": 20.5, "low": 19.8, "close": 20.0, "volume": 1000},
            {"time": "2026-12-21", "open": 20.0, "high": 21.0, "low": 19.9, "close": 20.5, "volume": 5000},  # 5x > max_rvol 3x
        ]}

    daily_cache = BacktestKlineCache(cache_db_path=tmp_path / "daily_cache.sqlite", fetcher=daily_fetcher, max_new_fetches=5, allow_fetch=True)
    daily_cfg = BacktestConfig(from_date="2026-12-22", to_date="2026-12-22", source="orders", trading_mode="SWING", interval="day")
    out_daily = run_full_system_backtest(
        cfg_db,
        daily_cache,
        daily_cfg,
        data_provider="yahoo",
        decision_engine="llm",
        symbols=["US.HOT"],
        llm_caller=lambda **kw: {"action": "BUY", "confidence": 0.9, "rationale": "ok"},
    )
    assert out_daily["trades"] == []
    assert any("max 3.00x" in r["reason"] for r in out_daily["decision_log"])

    # 5. scan_interval_seconds='inf' does NOT abort loading the rest of screener_config
    inf_db = tmp_path / "inf.sqlite"
    ic = sqlite3.connect(str(inf_db))
    ic.execute(
        """
        CREATE TABLE screener_config (
            id INTEGER PRIMARY KEY, trading_mode TEXT, min_price REAL, max_price REAL,
            min_rvol REAL, max_rvol REAL, min_volume REAL, max_buying_power REAL,
            scan_interval_seconds TEXT, allow_scale_in INTEGER
        )
        """
    )
    ic.execute("INSERT INTO screener_config VALUES (1, 'SWING', 12.0, 250.0, 1.5, 4.0, 100000.0, 750.0, 'inf', 1)")
    ic.commit()
    ic.close()
    icfg = load_active_screener_config(inf_db)
    assert icfg["scan_interval_seconds"] == 300
    assert icfg["trading_mode"] == "SWING"
    assert icfg["min_price"] == 12.0
    assert icfg["max_buying_power"] == 750.0
    assert icfg["allow_scale_in"] is True

    # 6. Production wiring: agent_activity.sqlite lacks screener_config, separate screener_config.sqlite is used
    activity_db = tmp_path / "agent_activity.sqlite"
    ac = sqlite3.connect(str(activity_db))
    ac.execute("CREATE TABLE paper_orders (symbol TEXT)")
    ac.commit()
    ac.close()
    sep_out = run_full_system_backtest(
        activity_db,
        daily_cache,
        daily_cfg,
        screener_db_path=inf_db,
        data_provider="yahoo",
        decision_engine="llm",
        symbols=["US.HOT"],
        llm_caller=lambda **kw: {"action": "SKIP", "confidence": 0.0, "rationale": "ok"},
    )
    assert sep_out["meta"]["screener_config_used"]["max_buying_power"] == 750.0
    assert sep_out["meta"]["screener_config_used"]["min_price"] == 12.0
    assert sep_out["meta"]["screener_config_used"]["allow_scale_in"] is True


def test_smarter_rule_based_sentiment_antichase_and_wick():
    from datetime import datetime
    from bridge.src.backtest_simulator import _compute_pre_cutoff_indicators, _compute_rsi, _score_rule_based

    strong = {
        "trend_up": True,
        "above_vwap": True,
        "rsi_14": 58.0,
        "pct_change_pct": 1.2,
        "broke_prev_high": True,
        "body_bullish": True,
        "higher_low": True,
        "rvol": 2.0,
        "ext_from_sma_slow_pct": 1.1,
        "upper_wick_ratio": 0.15,
    }
    # 1. Strong breakout passes BUY with rich audit tags
    act, score, reason = _score_rule_based(strong, [], 0.0)
    assert act == "BUY"
    assert score >= 0.65
    assert "vwap+" in reason
    assert "rsi58" in reason
    assert "hl" in reason

    # 2. Negative news vetoes BUY (including expanded lexicon)
    for bad_title, expected_tok in [
        ("Company announces secondary offering", "offering"),
        ("DOJ issues subpoena to firm", "subpoena"),
        ("Board announces guidance cut", "guidance cut"),
        ("CFO resigned unexpectedly", "cfo resigned"),
        ("Auto maker announces product recall", "product recall"),
    ]:
        act_neg, score_neg, reason_neg = _score_rule_based(strong, [{"title": bad_title}], 0.0)
        assert act_neg == "SKIP", f"expected veto for {bad_title!r}"
        assert score_neg == 0.0
        assert expected_tok in reason_neg

    # 3. Word-boundary control: "sector" and "second" MUST NOT trigger "sec" veto
    act_wb, _, _ = _score_rule_based(strong, [{"title": "Strong sector rotation in second quarter"}], 0.0)
    assert act_wb == "BUY"

    # 4. Positive news boosts borderline setup into BUY (including expanded positive lexicon)
    border = {**strong, "above_vwap": None, "rsi_14": None, "broke_prev_high": False, "higher_low": False, "rvol": 1.3}  # 0.20+0.10+0.10 = 0.40 -> +0.15 = 0.55
    border_near = {**strong, "above_vwap": None, "rsi_14": None, "broke_prev_high": True, "higher_low": True, "rvol": 1.3}  # 0.20+0.10+0.10+0.10+0.10 = 0.60 < 0.65
    assert _score_rule_based(border, [], 0.0)[0] == "SKIP"
    assert _score_rule_based(border_near, [], 0.0)[0] == "SKIP"
    for good_title in ("Q4 earnings beat estimates", "Firm signs strategic partnership", "Analyst raises outlook to outperform"):
        assert _score_rule_based(border_near, [{"title": good_title}], 0.0)[0] == "BUY", f"expected BUY for {good_title!r}"

    # 5. Exact 0.65 IEEE-754 boundary (0.20 + 0.15 + 0.10 + 0.10 + 0.10 = 0.6499999999999999 unrounded)
    exact_65 = {**strong, "rsi_14": None, "rvol": 1.0}
    act_65, sc_65, _ = _score_rule_based(exact_65, [], 0.0)
    assert act_65 == "BUY" and sc_65 == 0.65

    # 6. Anti-chase (> 3%), upper-wick (> 0.55), isolated below VWAP, overbought/weak RSI
    assert _score_rule_based({**strong, "ext_from_sma_slow_pct": 4.5, "rsi_14": 78.0}, [], 0.0)[0] == "SKIP"
    assert _score_rule_based({**strong, "upper_wick_ratio": 0.70, "above_vwap": False}, [], 0.0)[0] == "SKIP"
    _, s_vwap_neg, r_vwap_neg = _score_rule_based({**strong, "above_vwap": False}, [], 0.0)
    assert "vwap-" in r_vwap_neg and s_vwap_neg < score
    _, s_ob, r_ob = _score_rule_based({**strong, "rsi_14": 80.0}, [], 0.0)
    assert "rsi_ob" in r_ob and s_ob < score
    _, s_wk, r_wk = _score_rule_based({**strong, "rsi_14": 32.0}, [], 0.0)
    assert "rsi_wk" in r_wk and s_wk < score
    # bool / NaN / explicit None must be safely treated as neutral (no crash)
    assert _score_rule_based({**strong, "rsi_14": True}, [], 0.0)[0] == "BUY"
    assert _score_rule_based({**strong, "rsi_14": float("nan")}, [], 0.0)[0] == "BUY"
    assert _score_rule_based({**strong, "pct_change_pct": None, "rvol": None, "ext_from_sma_slow_pct": None, "upper_wick_ratio": None}, [], 0.0)[0] == "BUY"

    # 7. _compute_rsi BVA (< 15, exact 15, Wilder len >= 16, flat, all gains, all losses, invalid period, bool/NaN/Overflow)
    assert _compute_rsi([100.0] * 14, 14) is None
    assert _compute_rsi([100.0] * 15, 14) == 50.0
    assert _compute_rsi([100.0 + i for i in range(15)], 14) == 100.0
    assert _compute_rsi([100.0 - i for i in range(15)], 14) == 0.0
    wilder_rsi = _compute_rsi([100.0 + i * 0.5 + (0.4 if i % 2 == 0 else -0.2) for i in range(20)], 14)
    assert wilder_rsi is not None and 50.0 < wilder_rsi < 100.0
    assert _compute_rsi([100.0] * 20, 0) is None
    assert _compute_rsi([100.0] * 10 + [True, float("nan"), float("inf"), 10**400] + [101.0] * 4, 14) is None

    # 8. _compute_pre_cutoff_indicators VWAP daily vs intraday + higher_low invalid prev low guard
    t0 = datetime(2026, 12, 22, 10, 0)
    t1 = datetime(2026, 12, 22, 10, 15)
    b0_bad = {"open": 100.0, "high": 101.0, "low": 0.0, "close": 100.5, "volume": 1000}
    b0_nan = {"open": 100.0, "high": float("nan"), "low": 99.0, "close": 100.0, "volume": 1000}
    b1 = {"open": 100.5, "high": 103.0, "low": 100.2, "close": 102.5, "volume": 2000}
    ind_bad_low = _compute_pre_cutoff_indicators([(t0, b0_bad), (t1, b1)], b1, is_daily=False)
    assert ind_bad_low["higher_low"] is False  # invalid 0.0 prev low MUST NOT award higher_low
    ind_daily = _compute_pre_cutoff_indicators([(t0, b0_nan), (t1, b1)], b1, is_daily=True)
    assert ind_daily["vwap"] is None and ind_daily["above_vwap"] is None
    ind_nan_vwap = _compute_pre_cutoff_indicators([(t0, b0_nan), (t1, b1)], b1, is_daily=False)
    assert ind_nan_vwap["vwap"] is not None and ind_nan_vwap["above_vwap"] is True

    # 9. Live settings overrides: mode_exit_enforcement_enabled, allow_scale_in, max_buying_power, scan_interval_seconds
def test_live_settings_overrides_and_scale_in(tmp_path: Path):
    from bridge.src.backtest_simulator import load_active_screener_config

    src_db = tmp_path / "src.sqlite"
    scr_db = tmp_path / "screener_config.sqlite"
    cache_db = tmp_path / "cache.sqlite"
    sqlite3.connect(src_db).close()
    sconn = sqlite3.connect(scr_db)
    sconn.execute(
        """
        CREATE TABLE screener_config (
            id INTEGER PRIMARY KEY, trading_mode TEXT, min_price REAL, max_price REAL,
            min_rvol REAL, max_rvol REAL, min_volume REAL, max_buying_power REAL,
            scan_interval_seconds INTEGER, allow_scale_in INTEGER, mode_exit_enforcement_enabled INTEGER
        )
        """
    )
    sconn.execute(
        "INSERT INTO screener_config VALUES (1, 'DAY', 5.0, 500.0, 0.0, NULL, 0.0, 200000.0, 600, 0, 1)"
    )
    sconn.commit()
    sconn.close()

    loaded = load_active_screener_config(scr_db)
    assert loaded["mode_exit_enforcement_enabled"] is True
    assert loaded["allow_scale_in"] is False
    assert loaded["max_buying_power"] == 200000.0
    assert loaded["scan_interval_seconds"] == 600

    # Build 15m intraday bars with strong uptrend + volume across two days
    # Entry fires early on day 1; day 1 never hits SL/TP; day 2 hits TP
    bars = [
        {"time": "2026-12-22 09:45:00", "open": 100.0, "high": 101.0, "low": 99.8, "close": 100.8, "volume": 1000},
        {"time": "2026-12-22 10:00:00", "open": 100.8, "high": 101.5, "low": 100.5, "close": 101.4, "volume": 2000},
        {"time": "2026-12-22 10:15:00", "open": 101.4, "high": 102.0, "low": 101.2, "close": 101.9, "volume": 2500},
        {"time": "2026-12-22 15:50:00", "open": 101.5, "high": 102.0, "low": 101.0, "close": 101.5, "volume": 1000},
        {"time": "2026-12-23 10:00:00", "open": 102.0, "high": 115.0, "low": 101.5, "close": 114.0, "volume": 3000},
    ]
    sim_cache = BacktestKlineCache(
        cache_db,
        fetcher=lambda s, i, st, en: {"status": "OK", "is_complete": True, "candles": bars},
        allow_fetch=True,
        max_new_fetches=5,
    )

    # Override mode_exit_enforcement_enabled=False -> holds overnight to TP
    # Override allow_scale_in=True -> scales in on second BUY signal
    # Override max_buying_power=5000.0 and scan_interval_seconds=900
    cfg_override = BacktestConfig(
        from_date="2026-12-22",
        to_date="2026-12-23",
        trading_mode="DAY",
        interval="15m",
        sl_pct=0.05,
        tp_pct=0.10,
        starting_equity=100000.0,
        mode_exit_enforcement_enabled=False,
        allow_scale_in=True,
        max_buying_power=5000.0,
        scan_interval_seconds=900,
    )
    res = run_full_system_backtest(
        src_db,
        sim_cache,
        cfg_override,
        screener_db_path=scr_db,
        symbols=["US.NVDA"],
        decision_engine="llm",
        llm_caller=lambda **kw: {"action": "BUY", "confidence": 0.9, "rationale": "test buy"},
    )
    assert res["meta"]["mode_exit_enforcement_enabled"] is False
    assert res["meta"]["allow_scale_in"] is True
    assert res["meta"]["max_buying_power"] == 5000.0
    assert res["meta"]["scan_interval_seconds"] == 900
    assert res["meta"]["screener_config_used"]["scan_interval_seconds"] == 900
    assert any(d.get("stage") == "SCALE_IN" for d in res["decision_log"])
    assert len(res["trades"]) >= 2
    assert all(t["exit_reason"] == "TAKE_PROFIT" for t in res["trades"])
    # Each lot preserves its own entry price, fee, interest, and MFE/MAE; total notional stays capped by $5,000
    assert sum(t["quantity"] * t["entry_price"] for t in res["trades"]) <= 5500.0
    assert len({t["ref_id"] for t in res["trades"]}) == len(res["trades"])

    # Missing DB fallback aligns with live defaults: allow_scale_in=True, mode_exit_enforcement_enabled=False
    missing_defaults = load_active_screener_config(tmp_path / "does_not_exist.sqlite")
    assert missing_defaults["allow_scale_in"] is True
    assert missing_defaults["mode_exit_enforcement_enabled"] is False
    assert missing_defaults["max_candidates_per_lane"] == 5


def test_dual_lane_l0_max_candidates_per_lane_and_max_rvol(tmp_path: Path):
    from bridge.src.backtest_simulator import load_active_screener_config, screen_broad_universe_l0

    def _make_bars(close, vol_prev, vol_last, high_mult=1.02, low_mult=0.98, prev_close=None):
        pc = prev_close if prev_close is not None else close
        bars = [
            {"date": f"2026-12-{d:02d}", "open": pc, "high": pc * 1.01, "low": pc * 0.99, "close": pc, "volume": vol_prev}
            for d in range(1, 21)
        ]
        bars.append(
            {
                "date": "2026-12-21",
                "open": close,
                "high": close * high_mult,
                "low": close * low_mult,
                "close": close,
                "volume": vol_last,
            }
        )
        return bars

    # Construct symbols covering Rule 4 floor, max_rvol exclusion, and dual-lane diversity
    daily = {
        "US.PENNY": _make_bars(3.5, 500_000, 1_000_000),  # excluded by Rule 4 ($5 floor even if min_price=1.0)
        "US.SPIKE": _make_bars(50.0, 500_000, 10_000_000),  # rvol = 20.0 -> excluded when max_rvol=10.0
    }
    # 12 momentum-strong symbols + 12 wide-range setup symbols
    for i in range(12):
        daily[f"US.MOM{i:02d}"] = _make_bars(50.0, 500_000, 2_000_000 + i * 50_000, high_mult=1.01, low_mult=0.99, prev_close=40.0)
        daily[f"US.SET{i:02d}"] = _make_bars(50.0, 500_000, 800_000, high_mult=1.12 + i * 0.005, low_mult=0.90, prev_close=49.8)

    sel_cap1, cnt1 = screen_broad_universe_l0(
        daily, as_of_date="2026-12-22", min_price=1.0, max_price=500.0, max_rvol=10.0, max_candidates_per_lane=1, trading_mode="DAY"
    )
    assert "US.PENNY" not in sel_cap1
    assert "US.SPIKE" not in sel_cap1
    assert len(sel_cap1) == len(set(sel_cap1))
    assert 1 <= len(sel_cap1) <= 2
    assert cnt1["max_candidates_per_lane"] == 1

    sel_cap10, cnt10 = screen_broad_universe_l0(
        daily, as_of_date="2026-12-22", min_price=5.0, max_price=500.0, max_rvol=10.0, max_candidates_per_lane=10, trading_mode="DAY"
    )
    assert "US.PENNY" not in sel_cap10
    assert "US.SPIKE" not in sel_cap10
    assert len(sel_cap10) == len(set(sel_cap10))
    assert 10 < len(sel_cap10) <= 20
    assert cnt10["momentum_lane_count"] == 10
    assert cnt10["setup_lane_count"] == 10

    # Dynamic override precedence inside run_full_system_backtest
    scr_db = tmp_path / "scr_lane.sqlite"
    conn = sqlite3.connect(str(scr_db))
    conn.execute(
        """
        CREATE TABLE screener_config (
            id INTEGER PRIMARY KEY, trading_mode TEXT, min_price REAL, max_price REAL,
            min_rvol REAL, max_rvol REAL, min_volume REAL, max_candidates_per_lane INTEGER
        )
        """
    )
    conn.execute("INSERT INTO screener_config VALUES (1, 'DAY', 2.0, 500.0, 0.5, 20.0, 100000.0, 5)")
    conn.commit()
    conn.close()
    assert load_active_screener_config(scr_db)["min_price"] == 5.0  # Rule 4 floor clamp

    cache = BacktestKlineCache(tmp_path / "lane_cache.sqlite", fetcher=lambda *a: {"status": "OK", "is_complete": True, "candles": []}, allow_fetch=True, max_new_fetches=None)
    cfg = BacktestConfig(
        from_date="2026-12-22",
        to_date="2026-12-22",
        trading_mode="DAY",
        interval="15m",
        min_price=12.5,
        min_volume=500_000.0,
        max_rvol=10.0,
        max_candidates_per_lane=7,
    )
    out = run_full_system_backtest(
        scr_db,
        cache,
        cfg,
        screener_db_path=scr_db,
        broad_pool_fetcher=lambda: list(daily.keys()),
        spark_fetcher=lambda pool: daily,
    )
    used = out["meta"]["screener_config_used"]
    assert used["min_price"] == 12.5
    assert used["min_volume"] == 500_000.0
    assert used["max_rvol"] == 10.0
    assert used["max_candidates_per_lane"] == 7
    assert "US.SPIKE" not in out["meta"]["symbols_scanned"]
    assert "US.PENNY" not in out["meta"]["symbols_scanned"]

    # Partial override conflict: live min_rvol=0.5, override max_rvol=0.3 -> ValueError
    cfg_conflict = BacktestConfig(
        from_date="2026-12-22",
        to_date="2026-12-22",
        trading_mode="DAY",
        interval="15m",
        max_rvol=0.3,
    )
    try:
        run_full_system_backtest(
            scr_db,
            cache,
            cfg_conflict,
            screener_db_path=scr_db,
            broad_pool_fetcher=lambda: list(daily.keys()),
            spark_fetcher=lambda pool: daily,
        )
        raise AssertionError("Expected ValueError for eff_min_rvol > eff_max_rvol")
    except ValueError as exc:
        assert "max_rvol" in str(exc)

    # Direct call validation: bool/NaN rejected in screen_broad_universe_l0
    for bad_kw in (
        {"max_rvol": True},
        {"max_rvol": float("nan")},
        {"max_candidates_per_lane": True},
        {"max_candidates_per_lane": 0},
        {"max_candidates_per_lane": 21},
    ):
        try:
            screen_broad_universe_l0(daily, as_of_date="2026-12-22", min_price=5.0, max_price=500.0, **bad_kw)
            raise AssertionError(f"Expected ValueError for {bad_kw}")
        except ValueError:
            pass

    # Widened max_price is persisted inside screener_config_used
    cfg_high_px = BacktestConfig(from_date="2026-12-22", to_date="2026-12-22", trading_mode="DAY", interval="15m", min_price=600.0)
    out_high_px = run_full_system_backtest(
        scr_db, cache, cfg_high_px, screener_db_path=scr_db,
        broad_pool_fetcher=lambda: list(daily.keys()), spark_fetcher=lambda pool: daily,
    )
    assert out_high_px["meta"]["screener_config_used"]["max_price"] == 10_000.0
