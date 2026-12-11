import asyncio
import sys
import types
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pandas as pd

# Ensure bridge/src is importable as `src.*`
BRIDGE_DIR = Path(__file__).resolve().parents[1]
if str(BRIDGE_DIR) not in sys.path:
    sys.path.insert(0, str(BRIDGE_DIR))

from src import moomoo_client as mc_mod
from src.moomoo_client import MoomooClient
from src.routes import health as health_routes
from src.routes import telnet as telnet_routes


class _FakeContextStatus:
    START = "START"
    CONNECT = "CONNECT"
    READY = "READY"
    CLOSED = "CLOSED"


class _FakeManager:
    def __init__(self, idle=False, otp=False):
        self._idle = idle
        self._otp = otp

    def is_idle_mode(self):
        return self._idle

    def is_waiting_otp(self):
        return self._otp


def _make_acc_df():
    return pd.DataFrame([
        {
            "acc_id": "101578176",
            "trd_env": "SIMULATE",
            "sim_acc_type": "STOCK",
            "card_num": "1234",
        }
    ])


def _make_accinfo_df():
    return pd.DataFrame([
        {
            "cash": 50000.0,
            "total_assets": 55000.0,
            "power": 50000.0,
        }
    ])


class TestHom712WaitLoginStatus(unittest.TestCase):
    def setUp(self):
        self.client = MoomooClient(host="127.0.0.1", port=11111, trd_env="SIMULATE", is_encrypt=False)
        self.client._retry_base_delay_sec = 0.0
        self.client._retry_jitter_sec = 0.0
        self.client.set_opend_manager(_FakeManager(idle=False, otp=False))

    def test_regression_transitional_status_becomes_ready_returns_connected(self):
        """
        Regression (HOM-712): When OpenSecTradeContext._status starts in START/CONNECT
        and transitions to READY shortly after init, connect() must wait briefly and
        return CONNECTED instead of immediately latching WAIT_LOGIN.
        """
        client = self.client

        class TransitionalCtx:
            def __init__(self, **kwargs):
                self._reads = 0
                self.closed = False

            @property
            def _status(self):
                self._reads += 1
                return _FakeContextStatus.START if self._reads == 1 else _FakeContextStatus.READY

            def get_acc_list(self):
                return mc_mod.RET_OK, _make_acc_df()

            def accinfo_query(self, **kwargs):
                return mc_mod.RET_OK, _make_accinfo_df()

            def close(self):
                self.closed = True

        with patch.object(mc_mod, "OpenSecTradeContext", TransitionalCtx), \
             patch.object(mc_mod, "ContextStatus", _FakeContextStatus), \
             patch.object(mc_mod, "TrdEnv", types.SimpleNamespace(SIMULATE="SIMULATE", REAL="REAL")), \
             patch.object(mc_mod, "TrdMarket", types.SimpleNamespace(US="US")), \
             patch("socket.create_connection") as mock_sock:
            mock_sock.return_value.__enter__ = lambda s: s
            mock_sock.return_value.__exit__ = lambda s, *a: None

            ok = client.connect(force=True)
            self.assertTrue(ok, "Expected connect() to succeed once transitional ctx becomes READY")
            self.assertEqual(client.get_connection_status(), "CONNECTED")

    def test_regression_init_connect_failure_reports_connect_error_not_wait_login(self):
        """
        Regression (HOM-712): When OpenSecTradeContext fails InitConnect (e.g. RSA mismatch
        leaving _status != READY and get_acc_list failing with non-login error), status must
        be CONNECT_ERROR, never WAIT_LOGIN.
        """
        client = self.client

        class BrokenInitCtx:
            def __init__(self, **kwargs):
                self._status = _FakeContextStatus.START

            def get_acc_list(self):
                return -1, "init connect fail: Ciphertext too large"

            def close(self):
                pass

        with patch.object(mc_mod, "OpenSecTradeContext", BrokenInitCtx), \
             patch.object(mc_mod, "ContextStatus", _FakeContextStatus), \
             patch.object(mc_mod, "TrdEnv", types.SimpleNamespace(SIMULATE="SIMULATE", REAL="REAL")), \
             patch.object(mc_mod, "TrdMarket", types.SimpleNamespace(US="US")), \
             patch("socket.create_connection") as mock_sock:
            mock_sock.return_value.__enter__ = lambda s: s
            mock_sock.return_value.__exit__ = lambda s, *a: None

            ok = client.connect(force=True)
            self.assertFalse(ok)
            self.assertEqual(client.get_connection_status(), "CONNECT_ERROR")

    def test_regression_unreachable_socket_after_wait_login_returns_disconnected(self):
        """
        Regression (HOM-712): get_connection_status() must still probe the TCP socket even
        if _last_status was WAIT_LOGIN, returning DISCONNECTED if OpenD is unreachable.
        """
        self.client._connected = False
        self.client._last_status = "WAIT_LOGIN"

        with patch("socket.create_connection", side_effect=ConnectionRefusedError("refused")):
            self.assertEqual(self.client.get_connection_status(), "DISCONNECTED")

    def test_regression_sign_in_session_warms_moomoo_client_to_connected(self):
        """
        Regression (HOM-712): After telnet login_interactive returns CONNECTED, sign_in_session
        must warm MoomooClient.connect(force=True) so /status immediately sees CONNECTED.
        """
        fake_client = MagicMock()
        fake_client.connect.return_value = True
        fake_client.get_connection_status.return_value = "CONNECTED"

        payload = telnet_routes.SignInRequest(login_account="101578176", password="secret")

        with patch.object(telnet_routes, "get_moomoo_client", return_value=fake_client), \
             patch.object(telnet_routes.telnet_client, "logout_session", new=AsyncMock(return_value=(True, "ok"))), \
             patch.object(telnet_routes.telnet_client, "login_interactive", new=AsyncMock(return_value=("CONNECTED", "Login successful"))), \
             patch.object(telnet_routes.opend_manager, "clean_session_data", return_value=True), \
             patch.object(telnet_routes.opend_manager, "update_login_config", return_value=(True, "ok")), \
             patch.object(telnet_routes.opend_manager, "restart_opend_container", return_value=(True, "restarted")):
            res = asyncio.run(telnet_routes.sign_in_session(payload=payload, caller="test"))

        self.assertEqual(res["status"], "CONNECTED")
        fake_client.close.assert_called_once()
        fake_client.connect.assert_called_with(force=True)

    def test_bva_idle_mode_returns_idle(self):
        self.client.set_opend_manager(_FakeManager(idle=True, otp=False))
        self.assertEqual(self.client.get_connection_status(), "IDLE")

    def test_bva_unauthenticated_get_acc_list_returns_wait_login_and_wait_otp(self):
        class UnauthCtx:
            def __init__(self, **kwargs):
                self._status = _FakeContextStatus.READY

            def get_acc_list(self):
                return -1, "User not logged in"

            def close(self):
                pass

        with patch.object(mc_mod, "OpenSecTradeContext", UnauthCtx), \
             patch.object(mc_mod, "ContextStatus", _FakeContextStatus), \
             patch.object(mc_mod, "TrdEnv", types.SimpleNamespace(SIMULATE="SIMULATE", REAL="REAL")), \
             patch.object(mc_mod, "TrdMarket", types.SimpleNamespace(US="US")), \
             patch("socket.create_connection") as mock_sock:
            mock_sock.return_value.__enter__ = lambda s: s
            mock_sock.return_value.__exit__ = lambda s, *a: None

            self.assertFalse(self.client.connect(force=True))
            self.assertEqual(self.client.get_connection_status(), "WAIT_LOGIN")

            self.client.set_opend_manager(_FakeManager(idle=False, otp=True))
            self.assertEqual(self.client.get_connection_status(), "WAIT_OTP")

    def test_health_status_probes_connect_once(self):
        """health.get_status() must not trigger redundant double connect() calls."""
        mock_client = MagicMock()
        mock_client.connect.return_value = False
        mock_client.get_account_info.return_value = {
            "status": "WAIT_LOGIN",
            "env": "SIMULATE",
            "account_id": "N/A",
            "cash_balance": None,
            "total_equity": None,
            "buying_power": None,
            "available_accounts": [],
        }
        mock_client.get_us_market_status.return_value = {"raw_state": "CLOSED", "label": "Closed", "category": "closed", "is_open": False}

        with patch.object(health_routes, "get_moomoo_client", return_value=mock_client):
            res = health_routes.get_status(caller="test")

        self.assertEqual(res["opend_status"], "WAIT_LOGIN")
        self.assertEqual(mock_client.connect.call_count, 1)


if __name__ == "__main__":
    unittest.main()
