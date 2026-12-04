import math
import socket
import sys
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

import pandas as pd

sys.path.insert(0, str(Path(__file__).parent.parent))

from bridge.src.moomoo_client import MoomooClient, SimulateOnlySecurityError


class TestBalanceSwitchRegressionBVA(unittest.TestCase):
    """
    Regression & BVA tests for HOM-475:
    - refresh_cache=True passed in connect() and switch_account()
    - switch_account() fails closed when accinfo_query returns empty/error
    - buying_power (power) mapped and NaN/Inf guarded
    - SIMULATE vs REAL security guard enforced
    """

    def setUp(self):
        self.client = MoomooClient(host="127.0.0.1", port=11111, trd_env="SIMULATE", is_encrypt=False)

    def test_regression_switch_account_fails_closed_on_empty_accinfo(self):
        """
        Regression (SDLC #8):
        Old switch_account() had an `if matched:` fallback that updated _account_id
        and returned True even when accinfo_query failed or returned empty, leaving
        stale balances from the previous account under the new acc_id.
        """
        self.client._connected = True
        self.client._account_id = "1001"
        self.client._cash_balance = 50000.0
        self.client._total_equity = 100000.0
        self.client._buying_power = 45000.0
        self.client._available_accounts = [
            {"account_id": "1001", "trd_env": "SIMULATE", "sim_acc_type": "Stock", "card_num": "C1"},
            {"account_id": "3123530", "trd_env": "SIMULATE", "sim_acc_type": "Stock", "card_num": "C2"},
        ]

        mock_ctx = MagicMock()
        mock_ctx.accinfo_query.return_value = (0, pd.DataFrame())
        with patch("bridge.src.moomoo_client.OpenSecTradeContext", return_value=mock_ctx), \
             patch("bridge.src.moomoo_client.TrdEnv", MagicMock()), \
             patch("bridge.src.moomoo_client.TrdMarket", MagicMock()):
            success, msg = self.client.switch_account("3123530")

        self.assertFalse(success)
        self.assertIn("Failed querying account financial info", msg)
        self.assertEqual(self.client._account_id, "1001")
        self.assertEqual(self.client._cash_balance, 50000.0)
        self.assertEqual(self.client._total_equity, 100000.0)
        self.assertEqual(self.client._buying_power, 45000.0)

    def test_switch_account_passes_refresh_cache_and_updates_buying_power(self):
        """switch_account() passes refresh_cache=True and updates cash, total_equity, and buying_power."""
        self.client._connected = True
        self.client._account_id = "1001"
        self.client._available_accounts = [
            {"account_id": "3123530", "trd_env": "SIMULATE", "sim_acc_type": "Stock", "card_num": "C2"},
        ]

        mock_ctx = MagicMock()
        mock_ctx.accinfo_query.return_value = (
            0,
            pd.DataFrame([{"cash": 12345.67, "total_assets": 23456.78, "power": 18000.50}]),
        )
        mock_trd_env = MagicMock()
        mock_trd_env.SIMULATE = "SIMULATE"
        with patch("bridge.src.moomoo_client.OpenSecTradeContext", return_value=mock_ctx), \
             patch("bridge.src.moomoo_client.TrdEnv", mock_trd_env), \
             patch("bridge.src.moomoo_client.TrdMarket", MagicMock()):
            success, _ = self.client.switch_account("3123530")

        self.assertTrue(success)
        mock_ctx.accinfo_query.assert_called_once_with(
            trd_env="SIMULATE",
            acc_id=3123530,
            currency="USD",
            refresh_cache=True,
        )
        info = self.client.get_account_info()
        self.assertEqual(info["account_id"], "3123530")
        self.assertEqual(info["cash_balance"], 12345.67)
        self.assertEqual(info["total_equity"], 23456.78)
        self.assertEqual(info["buying_power"], 18000.5)

    def test_connect_passes_refresh_cache_true(self):
        """connect() passes refresh_cache=True to accinfo_query()."""
        mock_ctx = MagicMock()
        mock_status = MagicMock()
        mock_status.READY = "READY"
        mock_ctx._status = "READY"
        mock_ctx.get_acc_list.return_value = (
            0,
            pd.DataFrame([{"acc_id": "3123530", "trd_env": "SIMULATE", "sim_acc_type": "Stock", "card_num": "C2"}]),
        )
        mock_ctx.accinfo_query.return_value = (
            0,
            pd.DataFrame([{"cash": 999.12, "total_assets": 1500.34, "power": 999.12}]),
        )
        mock_trd_env = MagicMock()
        mock_trd_env.SIMULATE = "SIMULATE"
        mock_trd_env.REAL = "REAL"

        with patch("socket.create_connection", return_value=MagicMock()), \
             patch("bridge.src.moomoo_client.OpenSecTradeContext", return_value=mock_ctx), \
             patch("bridge.src.moomoo_client.ContextStatus", mock_status), \
             patch("bridge.src.moomoo_client.TrdEnv", mock_trd_env), \
             patch("bridge.src.moomoo_client.TrdMarket", MagicMock()):
            ok = self.client.connect()

        self.assertTrue(ok)
        mock_ctx.accinfo_query.assert_called_once_with(
            trd_env="SIMULATE",
            acc_id=3123530,
            currency="USD",
            refresh_cache=True,
        )
        self.assertEqual(self.client._buying_power, 999.12)

    def test_bva_extract_account_balances_zero_nan_missing_power(self):
        """BVA: zero balances are preserved; NaN/Inf rejected; missing power yields None."""
        df_zero = pd.DataFrame([{"cash": 0.0, "total_assets": 0.0, "power": 0.0}])
        self.assertEqual(MoomooClient._extract_account_balances(df_zero), (0.0, 0.0, 0.0))

        df_no_power = pd.DataFrame([{"cash": 100.0, "total_assets": 200.0}])
        self.assertEqual(MoomooClient._extract_account_balances(df_no_power), (100.0, 200.0, None))

        df_nan = pd.DataFrame([{"cash": float("nan"), "total_assets": 200.0, "power": 100.0}])
        self.assertIsNone(MoomooClient._extract_account_balances(df_nan))

        df_inf = pd.DataFrame([{"cash": 100.0, "total_assets": float("inf"), "power": 100.0}])
        self.assertIsNone(MoomooClient._extract_account_balances(df_inf))

        self.assertIsNone(MoomooClient._extract_account_balances(None))
        self.assertIsNone(MoomooClient._extract_account_balances(pd.DataFrame()))

    def test_simulate_only_and_real_account_guard(self):
        """Security: REAL trd_env init and switch_account to REAL account are strictly rejected."""
        with self.assertRaises(SimulateOnlySecurityError):
            MoomooClient(host="127.0.0.1", port=11111, trd_env="REAL")

        self.client._connected = True
        self.client._available_accounts = [
            {"account_id": "999999", "trd_env": "REAL", "sim_acc_type": "", "card_num": "R1"},
        ]
        success, msg = self.client.switch_account("999999")
        self.assertFalse(success)
        self.assertIn("REAL trading account is strictly prohibited", msg)


if __name__ == "__main__":
    unittest.main()
