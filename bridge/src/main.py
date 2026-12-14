import asyncio
import logging
import sys
from contextlib import asynccontextmanager
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from .config import BridgeConfig
from .reconciliation import PositionReconciler
from .moomoo_client import get_moomoo_client
from .routes import health, trade, telnet, kline, agents, market, logs


class FlushingStreamHandler(logging.StreamHandler):
    """StreamHandler that flushes immediately on every log record for real-time container logs."""

    def emit(self, record: logging.LogRecord) -> None:
        super().emit(record)
        self.flush()


def configure_logging() -> None:
    """Routes DEBUG/INFO logs to stdout and WARNING/ERROR/CRITICAL logs to stderr with immediate flush."""
    fmt = logging.Formatter("[%(asctime)s] [%(levelname)s] [BridgeL4] %(message)s")

    stdout_handler = FlushingStreamHandler(sys.stdout)
    stdout_handler.setLevel(logging.DEBUG)
    stdout_handler.addFilter(lambda record: record.levelno < logging.WARNING)
    stdout_handler.setFormatter(fmt)

    stderr_handler = FlushingStreamHandler(sys.stderr)
    stderr_handler.setLevel(logging.WARNING)
    stderr_handler.setFormatter(fmt)

    root_logger = logging.getLogger()
    root_logger.setLevel(logging.INFO)
    root_logger.handlers = [stdout_handler, stderr_handler]


configure_logging()
logger = logging.getLogger(__name__)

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

    async def run_agent_pipeline_loop():
        from datetime import datetime, timedelta, timezone
        from .agent_pipeline import get_agent_pipeline
        await asyncio.sleep(5)
        pipeline = get_agent_pipeline()
        while True:
            interval = BridgeConfig.get_agent_dispatch_interval_seconds()
            try:
                if not BridgeConfig.get_trading_enabled():
                    logger.info("Trading is disabled (trading_enabled=False). Skipping periodic agent pipeline loop.")
                    pipeline.update_dispatch_telemetry(
                        loop_state="disabled",
                        interval_seconds=interval,
                        clear_next_dispatch=True,
                    )
                    await asyncio.sleep(min(interval, 5))
                    continue

                now_utc = datetime.now(timezone.utc)
                pipeline.update_dispatch_telemetry(
                    loop_state="running",
                    interval_seconds=interval,
                    last_dispatch_at=now_utc.isoformat(),
                    clear_next_dispatch=True,
                )
                loop = asyncio.get_running_loop()
                def _run_active_monitoring_cycle():
                    # 1. Evaluate open portfolio positions with Exit Sentinel (SL, TP1 50%, Chandelier Trailing)
                    pipeline.evaluate_portfolio_positions()
                    # 2. Skip L1 agent dispatch outside NY regular trading hours to protect 30-day K-line quota
                    is_open, off_reason = pipeline.is_us_regular_trading_hours()
                    if not is_open:
                        logger.info("[PipelineLoop] Skipping L1 agent dispatch outside trading hours: %s", off_reason)
                        return
                    # 3. Dispatch real Paperclip agent pipeline for Buying (watchlist) & Selling (held positions)
                    disp_res = pipeline.dispatch_pipeline_cycle(include_active_positions=True)
                    if isinstance(disp_res, dict) and disp_res.get("status") == "CYCLE_PENDING_SKIPPED":
                        logger.info(
                            "[PipelineLoop] Skipped new dispatch; active cycle %s still pending.",
                            disp_res.get("active_cycle_id"),
                        )
                await loop.run_in_executor(None, _run_active_monitoring_cycle)
            except Exception as e:
                logger.error("Periodic agent pipeline dispatch error: %s", e)

            cycle_end = datetime.now(timezone.utc)
            while True:
                interval = BridgeConfig.get_agent_dispatch_interval_seconds()
                if not BridgeConfig.get_trading_enabled():
                    pipeline.update_dispatch_telemetry(
                        loop_state="disabled",
                        interval_seconds=interval,
                        clear_next_dispatch=True,
                    )
                    break
                next_at = cycle_end + timedelta(seconds=interval)
                now = datetime.now(timezone.utc)
                if now >= next_at:
                    break
                pipeline.update_dispatch_telemetry(
                    loop_state="sleeping",
                    interval_seconds=interval,
                    next_dispatch_at=next_at.isoformat(),
                )
                remaining = (next_at - now).total_seconds()
                await asyncio.sleep(min(1.0, max(0.1, remaining)))

    heartbeat_task = asyncio.create_task(reconciler.run_heartbeat_loop())
    reconcile_task = asyncio.create_task(reconciler.run_reconciliation_loop())
    kline_cleanup_task = asyncio.create_task(run_kline_cleanup_loop())
    agent_pipeline_task = asyncio.create_task(run_agent_pipeline_loop())

    logger.info("Bridge L4 Service ready on port 8000.")
    yield

    logger.info("Shutting down Bridge L4 Service...")
    reconciler.stop()
    heartbeat_task.cancel()
    reconcile_task.cancel()
    kline_cleanup_task.cancel()
    agent_pipeline_task.cancel()
    try:
        await asyncio.gather(heartbeat_task, reconcile_task, kline_cleanup_task, agent_pipeline_task, return_exceptions=True)
    except Exception:
        pass
    logger.info("Bridge L4 Service shutdown complete.")


app = FastAPI(
    title="US Stock Analyst & Trader - REST Bridge L4",
    version="1.0.0",
    description="Deterministic REST Bridge enforcing 8 Hard Rules and relaying commands to OpenD",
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


if __name__ == "__main__":
    import uvicorn
    uvicorn.run("src.main:app", host="0.0.0.0", port=8000, reload=False)
