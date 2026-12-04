import sys
import threading
import time
import types
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from bridge.src.moomoo_client import MoomooClient, RET_OK, SimulateOnlySecurityError


class _FakeRow(dict):
    pass


class _FakeDataFrame:
    def __init__(self, rows):
        self._rows = [_FakeRow(r) for r in rows]

    @property
    def empty(self):
        return len(self._rows) == 0

    def iterrows(self):
        for idx, row in enumerate(self._rows):
            yield idx, row


def _sample_pos_df(qty=10, price=155.0):
    return _FakeDataFrame([
        {
            "position_id": "POS-1",
            "code": "US.AAPL",
            "stock_name": "Apple Inc.",
            "qty": qty,
            "can_sell_qty": qty,
            "cost_price": 150.0,
            "nominal_price": price,
            "pl_val": (price - 150.0) * qty,
            "pl_ratio": ((price - 150.0) / 150.0) * 100.0,
        }
    ])


class TestOpenDAutoRecoveryBVA(unittest.TestCase):
    def setUp(self):
        self._sdk_patcher = patch("bridge.src.moomoo_client.OpenSecTradeContext", MagicMock())
        self._sdk_patcher.start()

    def tearDown(self):
        self._sdk_patcher.stop()

    def _make_client(self):
        client = MoomooClient(host="127.0.0.1", port=11111, trd_env="SIMULATE", is_encrypt=False)
        client._retry_base_delay_sec = 0.0
        client._retry_jitter_sec = 0.0
        client._positions_cache_ttl = 2.0
        client._reconnect_cooldown_sec = 5.0
        return client

    def test_regression_transient_ret_code_minus_one_recovers_via_retry(self):
        """Regression: ret_code=-1 twice then RET_OK recovers without falling back to stale cache."""
        client = self._make_client()
        client._connected = True
        client._account_id = "3123530"

        mock_ctx = MagicMock()
        mock_ctx.position_list_query.side_effect = [
            (-1, "Network timeout"),
            (-1, "PacketErr.Timeout"),
            (RET_OK, _sample_pos_df(qty=12, price=160.0)),
        ]
        client._trade_ctx = mock_ctx

        positions = client.query_positions()
        meta = client.get_positions_meta()

        self.assertEqual(len(positions), 1)
        self.assertEqual(positions[0]["qty"], 12)
        self.assertEqual(mock_ctx.position_list_query.call_count, 3)
        self.assertFalse(meta["stale"])
        self.assertFalse(meta["is_stale"])
        self.assertIsNone(meta["stale_reason"])
        self.assertIsNotNone(meta["last_good_at"])
        self.assertEqual(meta["consecutive_failures"], 0)

    def test_exhausted_retries_resets_context_and_marks_stale_with_timestamps(self):
        """Exhausting retries resets _trade_ctx, tries auto-recovery, and marks fallback cache stale."""
        client = self._make_client()
        client._connected = True
        client._account_id = "3123530"

        # Seed a good position first
        good_ctx = MagicMock()
        good_ctx.position_list_query.return_value = (RET_OK, _sample_pos_df(qty=5, price=152.0))
        client._trade_ctx = good_ctx
        initial = client.query_positions()
        self.assertEqual(len(initial), 1)
        first_good_at = client.get_positions_meta()["last_good_at"]
        self.assertIsNotNone(first_good_at)

        # Now force failure on all retries + failed reconnect
        bad_ctx = MagicMock()
        bad_ctx.position_list_query.return_value = (-1, "OpenD session broken")
        client._trade_ctx = bad_ctx
        client._positions_cache_ts = 0.0  # bypass TTL

        with patch.object(client, "connect", return_value=False) as mock_connect:
            fallback = client.query_positions()

        meta = client.get_positions_meta()
        self.assertEqual(len(fallback), 1)
        self.assertEqual(fallback[0]["qty"], 5)
        self.assertIsNone(client._trade_ctx)
        bad_ctx.close.assert_called_once()
        mock_connect.assert_called_once()
        self.assertTrue(meta["stale"])
        self.assertTrue(meta["is_stale"])
        self.assertIn("ret_code=-1", meta["stale_reason"])
        self.assertIsNotNone(meta["cached_at"])
        self.assertEqual(meta["last_good_at"], first_good_at)
        self.assertEqual(meta["consecutive_failures"], 1)

    def test_disconnected_state_triggers_auto_reconnect_and_recovers(self):
        """When _connected is False, query_positions triggers connect() and recovers live data."""
        client = self._make_client()
        client._connected = False
        client._last_positions = [{"code": "US.AAPL", "qty": 1}]
        client._positions_stale = True
        client._positions_stale_reason = "Old error"

        mock_ctx = MagicMock()
        mock_ctx.position_list_query.return_value = (RET_OK, _sample_pos_df(qty=20, price=170.0))

        def fake_connect():
            client._connected = True
            client._account_id = "3123530"
            client._last_status = "CONNECTED"
            client._trade_ctx = mock_ctx
            return True

        with patch.object(client, "connect", side_effect=fake_connect) as mock_connect:
            positions = client.query_positions()

        meta = client.get_positions_meta()
        mock_connect.assert_called_once()
        self.assertEqual(len(positions), 1)
        self.assertEqual(positions[0]["qty"], 20)
        self.assertFalse(meta["stale"])
        self.assertFalse(meta["is_stale"])
        self.assertIsNone(meta["stale_reason"])

    def test_stale_state_never_locks_permanently_and_respects_cooldown(self):
        """Stale flag does not suppress subsequent recovery attempts; cooldown prevents reconnect storm."""
        client = self._make_client()
        client._connected = False
        client._reconnect_cooldown_sec = 60.0
        client._last_positions = [{"code": "US.AAPL", "qty": 3}]

        with patch.object(client, "connect", return_value=False) as mock_connect:
            client.query_positions()
            client.query_positions()

        # Cooldown prevents rapid reconnect storm
        self.assertEqual(mock_connect.call_count, 1)
        self.assertTrue(client.get_positions_meta()["stale"])

        # Once cooldown expires, next call attempts reconnect and clears stale
        client._last_reconnect_ts = time.monotonic() - 120.0
        mock_ctx = MagicMock()
        mock_ctx.position_list_query.return_value = (RET_OK, _sample_pos_df(qty=8, price=165.0))

        def fake_connect():
            client._connected = True
            client._trade_ctx = mock_ctx
            return True

        with patch.object(client, "connect", side_effect=fake_connect) as mock_connect2:
            res = client.query_positions()

        self.assertEqual(mock_connect2.call_count, 1)
        self.assertEqual(res[0]["qty"], 8)
        self.assertFalse(client.get_positions_meta()["stale"])

    def test_single_flight_coalesces_concurrent_threads(self):
        """Concurrent query_positions() calls execute only one OpenD position_list_query."""
        client = self._make_client()
        client._connected = True
        client._account_id = "3123530"

        call_counter = {"count": 0}
        barrier = threading.Barrier(5)

        def slow_query(**kwargs):
            call_counter["count"] += 1
            time.sleep(0.08)
            return RET_OK, _sample_pos_df(qty=15, price=158.0)

        mock_ctx = MagicMock()
        mock_ctx.position_list_query.side_effect = slow_query
        client._trade_ctx = mock_ctx

        results = []
        errors = []

        def worker():
            try:
                barrier.wait(timeout=2.0)
                results.append(client.query_positions())
            except Exception as exc:
                errors.append(exc)

        threads = [threading.Thread(target=worker) for _ in range(5)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=5.0)

        self.assertEqual(errors, [])
        self.assertEqual(len(results), 5)
        self.assertEqual(call_counter["count"], 1)
        for r in results:
            self.assertEqual(r[0]["qty"], 15)

    def test_short_ttl_cache_and_force_refresh_bva(self):
        """Calls within TTL reuse fresh cache; force_refresh=True bypasses TTL."""
        client = self._make_client()
        client._connected = True
        client._positions_cache_ttl = 5.0

        mock_ctx = MagicMock()
        mock_ctx.position_list_query.side_effect = [
            (RET_OK, _sample_pos_df(qty=10)),
            (RET_OK, _sample_pos_df(qty=11)),
        ]
        client._trade_ctx = mock_ctx

        r1 = client.query_positions()
        r2 = client.query_positions()
        r3 = client.query_positions(force_refresh=True)

        self.assertEqual(mock_ctx.position_list_query.call_count, 2)
        self.assertEqual(r1[0]["qty"], 10)
        self.assertEqual(r2[0]["qty"], 10)
        self.assertEqual(r3[0]["qty"], 11)

    def test_simulate_only_guard_enforced(self):
        """Non-SIMULATE trd_env raises SimulateOnlySecurityError immediately."""
        client = self._make_client()
        client.trd_env = "REAL"
        with self.assertRaises(SimulateOnlySecurityError):
            client.query_positions()

    def test_retry_opend_call_for_accinfo_query_recovery(self):
        """_retry_opend_call recovers when accinfo_query fails transiently then succeeds."""
        client = self._make_client()
        fn = MagicMock(side_effect=[(-1, "busy"), (RET_OK, "ok_df")])
        ret, data, err = client._retry_opend_call(fn, "accinfo_query")
        self.assertEqual(ret, RET_OK)
        self.assertEqual(data, "ok_df")
        self.assertIsNone(err)
        self.assertEqual(fn.call_count, 2)

    def test_trade_route_exposes_stale_metadata(self):
        """GET /positions route includes stale, is_stale, stale_reason, cached_at, last_good_at."""
        try:
            from bridge.src.routes.trade import get_positions
        except ImportError:
            fastapi_stub = types.ModuleType("fastapi")
            fastapi_stub.APIRouter = lambda *a, **kw: MagicMock(get=lambda *ga, **gkw: (lambda fn: fn), post=lambda *pa, **pkw: (lambda fn: fn))
            fastapi_stub.Depends = lambda x=None: x
            fastapi_stub.HTTPException = Exception
            fastapi_stub.Header = lambda *a, **kw: None
            fastapi_stub.Query = lambda *a, **kw: None
            fastapi_stub.Body = lambda *a, **kw: None
            fastapi_stub.Request = object
            fastapi_stub.Security = lambda x=None: x
            fastapi_stub.status = MagicMock()
            fastapi_sec_stub = types.ModuleType("fastapi.security")
            fastapi_sec_stub.APIKeyHeader = lambda *a, **kw: MagicMock()
            fastapi_sec_stub.HTTPBearer = lambda *a, **kw: MagicMock()
            fastapi_sec_stub.HTTPAuthorizationCredentials = object
            pydantic_stub = types.ModuleType("pydantic")
            pydantic_stub.BaseModel = object
            pydantic_stub.Field = lambda *a, **kw: None
            import tempfile
            with tempfile.TemporaryDirectory() as tmpdir, \
                 patch("bridge.src.config.BridgeConfig.EQUITY_BASELINE_DB", Path(tmpdir) / "eq.db"), \
                 patch.dict(sys.modules, {
                     "fastapi": fastapi_stub,
                     "fastapi.security": fastapi_sec_stub,
                     "pydantic": pydantic_stub,
                 }):
                from bridge.src.routes.trade import get_positions

                mock_client = MagicMock()
                mock_client.query_positions.return_value = []
                mock_client.get_connection_status.return_value = "CONNECTED"
                mock_client.get_positions_meta.return_value = {
                    "stale": True,
                    "is_stale": True,
                    "stale_reason": "OpenD ret_code=-1",
                    "cached_at": "2026-12-04T23:55:00+00:00",
                    "last_good_at": "2026-12-04T23:50:00+00:00",
                }
                mock_pipeline = MagicMock()
                mock_conn = MagicMock()
                mock_pipeline._get_connection.return_value.__enter__.return_value = mock_conn

                with patch("bridge.src.routes.trade.get_moomoo_client", return_value=mock_client), \
                     patch("bridge.src.agent_pipeline.get_agent_pipeline", return_value=mock_pipeline):
                    resp = get_positions(caller="test")

                self.assertTrue(resp["stale"])
                self.assertTrue(resp["is_stale"])
                self.assertEqual(resp["stale_reason"], "OpenD ret_code=-1")
                self.assertEqual(resp["cached_at"], "2026-12-04T23:55:00+00:00")
                self.assertEqual(resp["last_good_at"], "2026-12-04T23:50:00+00:00")
            return

        mock_client = MagicMock()
        mock_client.query_positions.return_value = []
        mock_client.get_connection_status.return_value = "CONNECTED"
        mock_client.get_positions_meta.return_value = {
            "stale": True,
            "is_stale": True,
            "stale_reason": "OpenD ret_code=-1",
            "cached_at": "2026-12-04T23:55:00+00:00",
            "last_good_at": "2026-12-04T23:50:00+00:00",
        }
        mock_pipeline = MagicMock()
        mock_conn = MagicMock()
        mock_pipeline._get_connection.return_value.__enter__.return_value = mock_conn

        with patch("bridge.src.routes.trade.get_moomoo_client", return_value=mock_client), \
             patch("bridge.src.agent_pipeline.get_agent_pipeline", return_value=mock_pipeline):
            resp = get_positions(caller="test")

        self.assertTrue(resp["stale"])
        self.assertTrue(resp["is_stale"])
        self.assertEqual(resp["stale_reason"], "OpenD ret_code=-1")
        self.assertEqual(resp["cached_at"], "2026-12-04T23:55:00+00:00")
        self.assertEqual(resp["last_good_at"], "2026-12-04T23:50:00+00:00")


if __name__ == "__main__":
    unittest.main()
