"""Regression tests for real OHLCV daily bars in L0 via Yahoo v8 chart."""

from __future__ import annotations

from bridge.src.backtest_providers import fetch_yahoo_spark_daily_batch


class _FakeResp:
    def __init__(self, status_code: int, payload: dict):
        self.status_code = status_code
        self._payload = payload

    def json(self):
        return self._payload


class _FakeClient:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    def get(self, url, headers=None, timeout=None):
        self.calls.append(url)
        return self.responses.pop(0)


def test_empty_symbols_returns_empty():
    assert fetch_yahoo_spark_daily_batch([]) == {}


def test_returns_real_ohlcv_and_nonzero_volume():
    payload = {
        "chart": {
            "result": [
                {
                    "timestamp": [1766413800, 1766500200],  # 2025-12-22, 2025-12-23
                    "indicators": {
                        "quote": [
                            {
                                "open": [140.0, 141.5],
                                "high": [145.0, 146.2],
                                "low": [139.0, 140.8],
                                "close": [142.5, 144.9],
                                "volume": [12_345_678, 15_678_900],
                            }
                        ]
                    },
                }
            ]
        }
    }
    client = _FakeClient([_FakeResp(200, payload)])
    out = fetch_yahoo_spark_daily_batch(["US.NVDA"], http_client=client)
    assert "US.NVDA" in out
    assert "/v8/finance/chart/NVDA" in client.calls[0]
    bars = out["US.NVDA"]
    assert len(bars) == 2
    assert bars[0]["volume"] == 12_345_678
    assert bars[0]["high"] > bars[0]["low"]
    assert bars[0]["open"] != bars[0]["close"]


def test_http_429_stops_remaining_fetches():
    client = _FakeClient([_FakeResp(429, {}), _FakeResp(200, {})])
    out = fetch_yahoo_spark_daily_batch(["US.NVDA", "US.AAPL"], http_client=client)
    assert out == {}
    assert len(client.calls) == 1


if __name__ == "__main__":
    fns = [v for k, v in list(globals().items()) if k.startswith("test_") and callable(v)]
    for fn in fns:
        fn()
        print(f"PASS: {fn.__name__}")
    print(f"ALL {len(fns)} L0 REAL OHLCV TESTS PASSED")
