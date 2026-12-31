import asyncio
import logging
import sys
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from typing import Any, Optional
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from .config import BridgeConfig
from .persistent_logs import SanitizingRotatingFileHandler, UTCRFC3339Formatter
from .reconciliation import PositionReconciler
from .moomoo_client import get_moomoo_client
from .routes import health, trade, telnet, kline, agents, market, logs, backtest


class FlushingStreamHandler(logging.StreamHandler):
    """StreamHandler that flushes immediately on every log record for real-time container logs."""

    def emit(self, record: logging.LogRecord) -> None:
        super().emit(record)
        self.flush()


def configure_logging() -> None:
    """Routes DEBUG/INFO to stdout, WARNING+ to stderr, and all levels to a rotated persistent file."""
    fmt = logging.Formatter("[%(asctime)s] [%(levelname)s] [BridgeL4] %(message)s")

    stdout_handler = FlushingStreamHandler(sys.stdout)
    stdout_handler.setLevel(logging.DEBUG)
    stdout_handler.addFilter(lambda record: record.levelno < logging.WARNING)
    stdout_handler.setFormatter(fmt)

    stderr_handler = FlushingStreamHandler(sys.stderr)
    stderr_handler.setLevel(logging.WARNING)
    stderr_handler.setFormatter(fmt)

    handlers: list[logging.Handler] = [stdout_handler, stderr_handler]

    try:
        BridgeConfig.BRIDGE_LOG_DIR.mkdir(parents=True, exist_ok=True)
        file_handler = SanitizingRotatingFileHandler(
            filename=str(BridgeConfig.BRIDGE_LOG_FILE),
            maxBytes=BridgeConfig.BRIDGE_LOG_MAX_BYTES,
            backupCount=BridgeConfig.BRIDGE_LOG_BACKUP_COUNT,
            encoding="utf-8",
        )
        file_handler.setLevel(logging.INFO)
        file_handler.setFormatter(UTCRFC3339Formatter())
        handlers.append(file_handler)
    except (OSError, PermissionError) as exc:
        sys.stderr.write(
            f"[WARNING] [BridgeL4] Persistent file logging disabled ({BridgeConfig.BRIDGE_LOG_FILE}): {exc}\n"
        )
        sys.stderr.flush()

    root_logger = logging.getLogger()
    for existing in list(root_logger.handlers):
        if isinstance(existing, logging.FileHandler):
            existing.close()
    root_logger.setLevel(logging.INFO)
    root_logger.handlers = handlers
    # Prevent httpx/httpcore INFO logs from recording URLs with secret tokens (e.g. Telegram bot URL).
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)


configure_logging()
logger = logging.getLogger(__name__)


def _should_skip_deferred_dispatch(
    current_gen_at: Optional[str],
    now_utc: datetime,
    deferred_gen_at: Optional[str],
    deferred_until_utc: Optional[datetime],
) -> bool:
    if not current_gen_at or not deferred_gen_at or deferred_until_utc is None:
        return False
    return current_gen_at == deferred_gen_at and now_utc < deferred_until_utc


def _update_deferral_state(
    disp_res: Any,
    current_gen_at: str,
    last_dispatched_generated_at: Optional[str],
    deferred_gen_at: Optional[str],
    deferred_until_utc: Optional[datetime],
) -> tuple[Optional[str], Optional[str], Optional[datetime]]:
    if isinstance(disp_res, dict) and disp_res.get("status") in (
        "CYCLE_PENDING_SKIPPED",
        "DISPATCH_FAILED",
        "IN_PROGRESS_SKIPPED",
    ):
        return last_dispatched_generated_at, deferred_gen_at, deferred_until_utc

    try:
        dispatched_count = int(disp_res.get("candidates_dispatched", 0) or 0) if isinstance(disp_res, dict) else 0
    except (TypeError, ValueError):
        dispatched_count = 0

    if (
        isinstance(disp_res, dict)
        and disp_res.get("buy_window_deferred") is True
        and dispatched_count == 0
    ):
        retry_raw = disp_res.get("buy_window_retry_at")
        if isinstance(retry_raw, str) and retry_raw.strip():
            try:
                parsed_retry = datetime.fromisoformat(retry_raw.strip().replace("Z", "+00:00"))
                if parsed_retry.tzinfo is None:
                    parsed_retry = parsed_retry.replace(tzinfo=timezone.utc)
                else:
                    parsed_retry = parsed_retry.astimezone(timezone.utc)
                return last_dispatched_generated_at, current_gen_at, parsed_retry
            except ValueError:
                logger.warning(
                    "[PipelineLoop] Malformed buy_window_retry_at=%r; advancing watchlist timestamp to avoid spin-loop.",
                    retry_raw,
                )
        else:
            logger.warning(
                "[PipelineLoop] Missing buy_window_retry_at on deferred dispatch; advancing watchlist timestamp to avoid spin-loop."
            )
    return current_gen_at, None, None

reconciler = PositionReconciler(
    status_file=BridgeConfig.SENTINEL_STATUS_PATH,
    check_interval=60,
    heartbeat_interval=5
)


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Lifecycle manager: validates credentials, starts background reconciliation and sentinel heartbeat."""
    logger.info("Validating Bridge L4 configuration and secrets...")
    BridgeConfig.validate_secrets()
    BridgeConfig.ensure_data_dir()

    logger.info("Initializing Bridge L4 background services...")
    reconciler.start()

    async def run_kline_cleanup_loop():
        moomoo_client = get_moomoo_client()
        while True:
            try:
                moomoo_client.subscription_manager.cleanup_expired_subscriptions()
            except Exception as e:
                logger.error("K-line subscription cleanup loop error: %s", e)
            await asyncio.sleep(15)

    def _read_watchlist_generated_at() -> Optional[str]:
        import json
        try:
            if BridgeConfig.WATCHLIST_PATH.exists():
                data = json.loads(BridgeConfig.WATCHLIST_PATH.read_text(encoding="utf-8"))
                gen = data.get("generated_at")
                return str(gen) if gen else None
        except Exception:
            return None
        return None

    async def run_agent_pipeline_loop():
        from datetime import datetime, timedelta, timezone
        from .agent_pipeline import get_agent_pipeline
        await asyncio.sleep(5)
        pipeline = get_agent_pipeline()
        last_dispatched_generated_at: Optional[str] = None
        deferred_gen_at: Optional[str] = None
        deferred_until_utc: Optional[datetime] = None
        last_l4_eval_at: Optional[datetime] = None
        while True:
            scan_interval = BridgeConfig.get_scan_interval_seconds()
            try:
                if not BridgeConfig.get_trading_enabled():
                    logger.info("Trading is disabled (trading_enabled=False). Skipping periodic agent pipeline loop.")
                    pipeline.update_dispatch_telemetry(
                        loop_state="disabled",
                        interval_seconds=scan_interval,
                        clear_next_dispatch=True,
                    )
                    await asyncio.sleep(5)
                    continue

                now_utc = datetime.now(timezone.utc)
                loop = asyncio.get_running_loop()

                # 1. L4 Exit Sentinel runs every 60s to protect open positions (SL, TP1, Chandelier)
                if last_l4_eval_at is None or (now_utc - last_l4_eval_at).total_seconds() >= 60:
                    await loop.run_in_executor(None, pipeline.evaluate_portfolio_positions)
                    last_l4_eval_at = datetime.now(timezone.utc)

                # 1b. Reconcile any stalled active cycle (e.g. L1 SKIPPED_RUNNING) without waiting for a new watchlist
                reconcile_res = None
                is_open_clock, _ = pipeline.is_us_regular_trading_hours(check_broker_status=False)
                if is_open_clock:
                    reconcile_res = await loop.run_in_executor(
                        None, lambda: pipeline.reconcile_active_cycle(cooldown_seconds=15.0)
                    )
                    if (
                        isinstance(reconcile_res, dict)
                        and reconcile_res.get("status") == "CYCLE_PENDING_SKIPPED"
                        and (
                            reconcile_res.get("reconciled_l1_agents")
                            or reconcile_res.get("reconciled_l2_handoff")
                            or reconcile_res.get("reconciled_l3_handoff")
                        )
                    ):
                        logger.info(
                            "[PipelineLoop] Reconciled active cycle=%s (agents=%s l2=%s l3=%s).",
                            reconcile_res.get("active_cycle_id"),
                            reconcile_res.get("reconciled_l1_agents"),
                            reconcile_res.get("reconciled_l2_handoff"),
                            reconcile_res.get("reconciled_l3_handoff"),
                        )

                reconcile_blocking = isinstance(reconcile_res, dict) and (
                    reconcile_res.get("status") in ("CYCLE_PENDING_SKIPPED", "IN_PROGRESS_SKIPPED")
                    or (
                        reconcile_res.get("status") == "COOLDOWN_SKIPPED"
                        and bool(reconcile_res.get("active_cycle_pending"))
                    )
                )

                # 2. Event-driven L1->L3 dispatch whenever L0 writes a new watchlist.json (generated_at changes)
                current_gen_at = _read_watchlist_generated_at()
                if current_gen_at and current_gen_at != last_dispatched_generated_at and not reconcile_blocking:
                    if _should_skip_deferred_dispatch(current_gen_at, now_utc, deferred_gen_at, deferred_until_utc):
                        pass
                    else:
                        is_open, off_reason = pipeline.is_us_regular_trading_hours()
                        if not is_open:
                            logger.info("[PipelineLoop] Skipping L1 agent dispatch outside trading hours: %s", off_reason)
                            last_dispatched_generated_at = current_gen_at
                            deferred_gen_at = None
                            deferred_until_utc = None
                        else:
                            pipeline.update_dispatch_telemetry(
                                loop_state="running",
                                interval_seconds=scan_interval,
                                last_dispatch_at=now_utc.isoformat(),
                                clear_next_dispatch=True,
                            )
                            disp_res = await loop.run_in_executor(
                                None, lambda: pipeline.dispatch_pipeline_cycle(include_active_positions=True)
                            )
                            prev_last = last_dispatched_generated_at
                            last_dispatched_generated_at, deferred_gen_at, deferred_until_utc = _update_deferral_state(
                                disp_res=disp_res,
                                current_gen_at=current_gen_at,
                                last_dispatched_generated_at=last_dispatched_generated_at,
                                deferred_gen_at=deferred_gen_at,
                                deferred_until_utc=deferred_until_utc,
                            )
                            if isinstance(disp_res, dict) and disp_res.get("status") in (
                                "CYCLE_PENDING_SKIPPED",
                                "DISPATCH_FAILED",
                                "IN_PROGRESS_SKIPPED",
                            ):
                                logger.info(
                                    "[PipelineLoop] Retaining watchlist timestamp; dispatch status=%s cycle=%s.",
                                    disp_res.get("status"),
                                    disp_res.get("active_cycle_id") or disp_res.get("cycle_id"),
                                )
                            elif last_dispatched_generated_at == prev_last and deferred_until_utc is not None:
                                logger.info(
                                    "[PipelineLoop] Deferring BUY dispatch for watchlist %s until %s.",
                                    current_gen_at,
                                    deferred_until_utc.isoformat(),
                                )

                # Update countdown telemetry based on active deferral target or watchlist.generated_at + scan_interval
                next_at_iso = None
                if current_gen_at and deferred_gen_at == current_gen_at and deferred_until_utc is not None:
                    if deferred_until_utc > datetime.now(timezone.utc):
                        next_at_iso = deferred_until_utc.isoformat()
                elif current_gen_at:
                    try:
                        gen_dt = datetime.fromisoformat(current_gen_at.replace("Z", "+00:00"))
                        next_dt = gen_dt + timedelta(seconds=scan_interval)
                        if next_dt > datetime.now(timezone.utc):
                            next_at_iso = next_dt.isoformat()
                    except Exception:
                        pass
                pipeline.update_dispatch_telemetry(
                    loop_state="sleeping",
                    interval_seconds=scan_interval,
                    next_dispatch_at=next_at_iso,
                    clear_next_dispatch=(next_at_iso is None),
                )
            except Exception as e:
                logger.error("Event-driven agent pipeline loop error: %s", e)

            await asyncio.sleep(5)

    async def run_retention_loop():
        """Runs scheduled off-hours data retention cleanup at most once per UTC day."""
        last_run_date = None
        while True:
            try:
                from .config import BridgeConfig
                from .agent_pipeline import get_agent_pipeline
                from datetime import datetime, timezone
                policy = BridgeConfig.get_retention_policy()
                now_utc = datetime.now(timezone.utc)
                today_str = now_utc.strftime("%Y-%m-%d")
                if policy.get("retention_enabled") and last_run_date != today_str:
                    pipeline = get_agent_pipeline()
                    is_open, _ = pipeline.is_us_regular_trading_hours(check_broker_status=False)
                    if not is_open:
                        result = await asyncio.to_thread(pipeline.run_retention_cleanup, None, True)
                        last_run_date = today_str
                        logger.info(
                            "[Retention] Scheduled off-hours cleanup done: delib=%d cycles=%d backups=%d vacuum=%s",
                            result["deleted"]["deliberations"],
                            result["deleted"]["cycles"],
                            result["deleted"]["backup_files"],
                            result["vacuum_status"],
                        )
            except Exception as e:
                logger.error("Scheduled data retention loop error: %s", e)
            await asyncio.sleep(3600)

    async def run_retrospective_loop():
        """Generates post-session retrospective on weekdays at >= 16:05 America/New_York (05:05 MYT std)."""
        last_generated_date: Optional[str] = None
        while True:
            try:
                from datetime import datetime, timezone
                from zoneinfo import ZoneInfo
                from .agent_pipeline import get_agent_pipeline
                ny_now = datetime.now(timezone.utc).astimezone(ZoneInfo("America/New_York"))
                ny_date_str = ny_now.date().isoformat()
                if (
                    ny_now.weekday() < 5
                    and (ny_now.hour, ny_now.minute) >= (16, 5)
                    and last_generated_date != ny_date_str
                ):
                    pipeline = get_agent_pipeline()
                    record = await asyncio.to_thread(pipeline.generate_session_retrospective, ny_date_str)
                    last_generated_date = ny_date_str
                    logger.info(
                        "[Retrospective] Auto-generated %s: orders=%d gross=$%.2f fees=$%.2f net=$%.2f fee_drag=%.2f%%",
                        ny_date_str,
                        record.get("orders_count", 0),
                        record.get("gross_pnl", 0.0),
                        record.get("est_fees", 0.0),
                        record.get("net_pnl", 0.0),
                        record.get("fee_drag_pct", 0.0),
                    )
            except Exception as e:
                logger.error("Scheduled retrospective loop error: %s", e)
            await asyncio.sleep(60)

    heartbeat_task = asyncio.create_task(reconciler.run_heartbeat_loop())
    reconcile_task = asyncio.create_task(reconciler.run_reconciliation_loop())
    kline_cleanup_task = asyncio.create_task(run_kline_cleanup_loop())
    agent_pipeline_task = asyncio.create_task(run_agent_pipeline_loop())
    retention_task = asyncio.create_task(run_retention_loop())
    retrospective_task = asyncio.create_task(run_retrospective_loop())

    app.state.background_tasks = {
        "heartbeat": heartbeat_task,
        "reconcile": reconcile_task,
        "kline_cleanup": kline_cleanup_task,
        "agent_pipeline": agent_pipeline_task,
        "retention": retention_task,
        "retrospective": retrospective_task,
    }
    app.state.ready = True

    logger.info("Bridge L4 Service ready on port 8000.")
    yield

    app.state.ready = False
    logger.info("Shutting down Bridge L4 Service...")
    try:
        from .backtest_store import shutdown_backtest_store
        shutdown_backtest_store()
    except Exception as exc:
        logger.warning("Failed to shut down backtest store cleanly: %s", exc)
    reconciler.stop()
    heartbeat_task.cancel()
    reconcile_task.cancel()
    kline_cleanup_task.cancel()
    agent_pipeline_task.cancel()
    retention_task.cancel()
    retrospective_task.cancel()
    try:
        await asyncio.gather(
            heartbeat_task, reconcile_task, kline_cleanup_task, agent_pipeline_task, retention_task, retrospective_task,
            return_exceptions=True,
        )
    except Exception:
        pass
    logger.info("Bridge L4 Service shutdown complete.")


app = FastAPI(
    title="US Stock Analyst & Trader - REST Bridge L4",
    version="1.0.0",
    description="Deterministic REST Bridge enforcing Danial Risk Audit checks and relaying commands to OpenD",
    lifespan=lifespan
)

# Secure CORS configuration: Restrict to explicit origins without permissive wildcard credentials
app.add_middleware(
    CORSMiddleware,
    allow_origins=["https://stock-trader.beta.julietmike.net"],
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "DELETE", "OPTIONS"],
    allow_headers=["*"],
)

app.include_router(health.router)
app.include_router(trade.router)
app.include_router(telnet.router)
app.include_router(kline.router)
app.include_router(agents.router)
app.include_router(market.router)
app.include_router(logs.router)
app.include_router(backtest.router)


if __name__ == "__main__":
    import uvicorn
    uvicorn.run("src.main:app", host="0.0.0.0", port=8000, reload=False)
