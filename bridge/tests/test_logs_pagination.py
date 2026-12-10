"""
Unit, BVA, and branch coverage tests for Container Logs time-range filtering,
server-side filtering, and cursor pagination (HOM-670).
"""

import struct
import sys
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from fastapi import HTTPException

# Ensure bridge/ is on sys.path
BRIDGE_DIR = Path(__file__).resolve().parents[1]
if str(BRIDGE_DIR) not in sys.path:
    sys.path.insert(0, str(BRIDGE_DIR))

from src.routes.logs import get_container_logs, parse_iso_timestamp  # noqa: E402


def _make_docker_multiplexed_stream(lines):
    """Encodes lines as Docker Engine API multiplexed stdout frames."""
    chunks = []
    for line in lines:
        payload = (line + "\n").encode("utf-8")
        header = struct.pack(">B3sI", 1, b"\x00\x00\x00", len(payload))
        chunks.append(header + payload)
    return b"".join(chunks)


class TestLogsPaginationBVA(unittest.TestCase):
    def _mock_docker_logs(self, lines):
        raw_bytes = _make_docker_multiplexed_stream(lines)
        mock_res = MagicMock()
        mock_res.status = 200
        mock_res.read.return_value = raw_bytes
        mock_conn = MagicMock()
        mock_conn.getresponse.return_value = mock_res
        return mock_conn

    def test_parse_iso_timestamp_bva_and_invalid(self):
        dt, ns = parse_iso_timestamp("2026-12-01T10:00:00.123456789Z", "start_time")
        self.assertEqual(dt.year, 2026)
        self.assertEqual(ns % 1_000_000_000, 123456789)

        with self.assertRaises(HTTPException) as ctx:
            parse_iso_timestamp("not-a-timestamp", "start_time")
        self.assertEqual(ctx.exception.status_code, 400)

        with self.assertRaises(HTTPException) as ctx_empty:
            parse_iso_timestamp("", "end_time")
        self.assertEqual(ctx_empty.exception.status_code, 400)

    def test_start_time_greater_than_end_time_returns_400(self):
        with self.assertRaises(HTTPException) as ctx:
            get_container_logs(
                container="bridge",
                start_time="2026-12-10T12:00:00Z",
                end_time="2026-12-10T11:00:00Z",
                all_time=False,
                limit=300,
                before=None,
                level="ALL",
                search=None,
                agent_tier=None,
                caller="test",
            )
        self.assertEqual(ctx.exception.status_code, 400)

    def test_invalid_container_returns_400(self):
        with self.assertRaises(HTTPException) as ctx:
            get_container_logs(
                container="unknown_container",
                start_time="2026-12-01T00:00:00Z",
                end_time="2026-12-10T00:00:00Z",
                all_time=False,
                limit=300,
                before=None,
                level="ALL",
                search=None,
                agent_tier=None,
                caller="test",
            )
        self.assertEqual(ctx.exception.status_code, 400)

    @patch("src.routes.logs.os.path.exists", return_value=True)
    @patch("src.routes.logs.UnixSocketHTTPConnection")
    def test_sparse_filter_before_limit_and_cursor_pagination(self, mock_conn_cls, _mock_exists):
        # 5 logs: 3 INFO, 2 ERROR (sparse)
        sample_lines = [
            "2026-12-10T10:00:01.000000000Z [INFO] [Tariq] First info",
            "2026-12-10T10:00:02.000000000Z [ERROR] [Tariq] First error",
            "2026-12-10T10:00:03.000000000Z [INFO] [Haziq] Middle info",
            "2026-12-10T10:00:04.000000000Z [ERROR] [Danial] Second error",
            "2026-12-10T10:00:05.000000000Z [ERROR] [Tariq] Third error",
        ]
        mock_conn_cls.return_value = self._mock_docker_logs(sample_lines)

        # Page 1: limit=1, level=ERROR, agent_tier=tariq -> 2 total matches, returns newest (Third error)
        res1 = get_container_logs(
            container="bridge",
            start_time="2026-12-10T10:00:00Z",
            end_time="2026-12-10T10:01:00Z",
            all_time=False,
            limit=1,
            before=None,
            level="ERROR",
            search=None,
            agent_tier="tariq",
            caller="test",
        )
        self.assertEqual(res1["total_matching"], 2)
        self.assertEqual(res1["returned_lines"], 1)
        self.assertTrue(res1["has_more"])
        self.assertEqual(res1["next_cursor"], "2026-12-10T10:00:05.000000000Z")
        self.assertIn("Third error", res1["logs"][0]["message"])

        # Page 2: using before=next_cursor -> returns First error, has_more=False
        mock_conn_cls.return_value = self._mock_docker_logs(sample_lines)
        res2 = get_container_logs(
            container="bridge",
            start_time="2026-12-10T10:00:00Z",
            end_time="2026-12-10T10:01:00Z",
            all_time=False,
            limit=1,
            before=res1["next_cursor"],
            level="ERROR",
            search=None,
            agent_tier="tariq",
            caller="test",
        )
        self.assertEqual(res2["total_matching"], 2)
        self.assertEqual(res2["returned_lines"], 1)
        self.assertFalse(res2["has_more"])
        self.assertIsNone(res2["next_cursor"])
        self.assertIn("First error", res2["logs"][0]["message"])

    @patch("src.routes.logs.os.path.exists", return_value=True)
    @patch("src.routes.logs.UnixSocketHTTPConnection")
    def test_all_time_and_empty_range_branches(self, mock_conn_cls, _mock_exists):
        sample_lines = [
            "2026-12-01T00:00:01.000000000Z [INFO] [Dispatcher] Old log",
        ]
        mock_conn_cls.return_value = self._mock_docker_logs(sample_lines)

        res_all = get_container_logs(
            container="daemon",
            start_time=None,
            end_time="2026-12-10T00:00:00Z",
            all_time=True,
            limit=300,
            before=None,
            level="ALL",
            search=None,
            agent_tier="tariq",  # ignored for non-bridge
            caller="test",
        )
        self.assertIsNone(res_all["start_time"])
        self.assertTrue(res_all["all_time"])
        self.assertEqual(res_all["total_matching"], 1)
        self.assertFalse(res_all["has_more"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
