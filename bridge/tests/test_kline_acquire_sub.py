"""Unit tests for acquire_sub ref_count safety in KlineSubscriptionManager.get_kline."""
import time
import unittest
from unittest.mock import MagicMock

from bridge.src.moomoo_client import SubscriptionManager


class _FakeDataFrame:
    def __init__(self):
        self.empty = True

    def iterrows(self):
        return iter([])


class TestKlineAcquireSub(unittest.TestCase):
    def _make_manager(self):
        client = MagicMock()
        client.get_connection_status.return_value = "CONNECTED"
        ctx = MagicMock()
        ctx.subscribe.return_value = (0, None)
        ctx.get_cur_kline.return_value = (0, _FakeDataFrame())
        client.get_quote_context.return_value = ctx
        return SubscriptionManager(client), ctx

    def test_acquire_sub_false_does_not_increment_ref_count(self):
        mgr, ctx = self._make_manager()
        first = mgr.get_kline("US.NVDA", "15m", num=150, acquire_sub=True)
        self.assertEqual(first["status"], "HEALTHY")
        key = "US.NVDA:15m"
        self.assertEqual(mgr.subscriptions[key]["ref_count"], 1)

        # Simulate pagination fetches: ref_count must stay 1
        old_ts = mgr.subscriptions[key]["last_accessed"] - 5.0
        mgr.subscriptions[key]["last_accessed"] = old_ts
        for limit in (350, 650, 1000):
            res = mgr.get_kline("US.NVDA", "15m", num=limit, acquire_sub=False)
            self.assertEqual(res["status"], "HEALTHY")
            self.assertEqual(mgr.subscriptions[key]["ref_count"], 1)
        self.assertGreater(mgr.subscriptions[key]["last_accessed"], old_ts)
        self.assertEqual(ctx.subscribe.call_count, 1)

        # Single release must drop ref_count to 0 and queue pending_unsub
        mgr.release_subscription("US.NVDA", "15m")
        self.assertEqual(mgr.subscriptions[key]["ref_count"], 0)
        self.assertTrue(mgr.subscriptions[key]["pending_unsub"])

    def test_acquire_sub_false_does_not_clear_pending_unsub_on_zero_ref(self):
        mgr, _ = self._make_manager()
        mgr.get_kline("US.NVDA", "15m", num=150, acquire_sub=True)
        mgr.release_subscription("US.NVDA", "15m")
        key = "US.NVDA:15m"
        self.assertEqual(mgr.subscriptions[key]["ref_count"], 0)
        self.assertTrue(mgr.subscriptions[key]["pending_unsub"])

        mgr.get_kline("US.NVDA", "15m", num=350, acquire_sub=False)
        self.assertEqual(mgr.subscriptions[key]["ref_count"], 0)
        self.assertTrue(mgr.subscriptions[key]["pending_unsub"])

    def test_acquire_sub_true_increments_ref_count(self):
        mgr, _ = self._make_manager()
        mgr.get_kline("US.AAPL", "15m", num=150, acquire_sub=True)
        mgr.get_kline("US.AAPL", "15m", num=150, acquire_sub=True)
        self.assertEqual(mgr.subscriptions["US.AAPL:15m"]["ref_count"], 2)

    def test_acquire_sub_false_on_missing_key_queues_pending_unsub(self):
        mgr, ctx = self._make_manager()
        res = mgr.get_kline("US.TSLA", "15m", num=350, acquire_sub=False)
        self.assertEqual(res["status"], "HEALTHY")
        self.assertFalse(res["sub_acquired"])
        key = "US.TSLA:15m"
        self.assertEqual(mgr.subscriptions[key]["ref_count"], 0)
        self.assertTrue(mgr.subscriptions[key]["pending_unsub"])
        self.assertIsNotNone(mgr.subscriptions[key]["release_time"])
        self.assertEqual(ctx.subscribe.call_count, 1)


if __name__ == "__main__":
    unittest.main()
