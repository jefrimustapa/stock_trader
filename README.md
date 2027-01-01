# US Stock Analyst & Trader (STOCK-TRADER)

US market stock screening system (L0 Screener), agent communication bridge (MCP Bridge), and operations dashboard integrated with Moomoo OpenAPI broker.

---

> [!IMPORTANT]
> **Official Source of Truth Document**:
> Refer to [BLUEPRINT.md](BLUEPRINT.md) as the core reference document for overall system architecture, agent hierarchy and responsibilities (L0 Screener, L1 Tariq, L1 Nawwar, L2 Haziq, L3 Danial, L4 Exit Sentinel), Moomoo OpenAPI quota orchestration, database, and API specifications.
>
> All branch-specific implementation plans are archived in [`plan/`](plan/).

---

## 1. System Architecture Overview

The system consists of core components orchestrated via Docker Compose:

1. **Moomoo OpenD Gateway (`moomoo-opend`)**:
   - Container `stock_moomoo_opend`.
   - Handles Moomoo OpenAPI broker gateway connections.
   - Binary protocol on port 11111, Telnet on port 22222.
   - Fully isolated inside internal `stock_network`.
   - No ports exposed to the public host.

2. **L0 Screener Daemon (`screener-daemon`)**:
   - Container `stock_screener_daemon`.
   - Runs automated Python stock screening engine.
   - Dual-lane screening: MOMENTUM and SETUP.
   - Includes hard quota tracker (`quota_tracker.py`).
   - Tracks Moomoo limit: 100 symbols per 30-day rolling window.
   - Supports dynamic hot-read of filter config and `scan_interval_seconds` (60–3600s, default 300s) from SQLite WAL (`screener_config.sqlite`).

3. **MCP Bridge (`mcp-bridge`)**:
   - Container `stock_mcp_bridge` (FastAPI / FastMCP).
   - Provides integration interface and analysis tools for agent team (Tariq, Nawwar, Haziq, Danial).
   - Event-driven L1–L3 dispatch triggered immediately when L0 writes a new `watchlist.json` (`generated_at` change), while L4 Exit Sentinel runs every 60s.
   - Pre-L1 `DAY` entry window gate: automatic `DAY` `BUY` watchlist candidates are skipped before L1 whenever NY time is outside the verified Rule 6 window (`[09:45, 14:45) NY` full-day, `[09:45, 11:50) NY` half-day); held-position (`SELL`/exit) monitoring and `SWING` mode continue normally. If no held positions are dispatched before `09:45 NY`, the bridge defers the watchlist until `09:45:00 NY` without 5s OpenD re-polling, and `screener-daemon` caps its sleep during `[09:30, 09:45) NY` (weekdays, non-holiday, `DAY` mode) to wake right at `09:45:00 NY`.
   - Live position lifecycles in `agent_activity.sqlite` (`paper_orders` & `exit_sentinel_watermarks`) are linked by nullable `position_episode_id` (`EP-<UTC>-<6hex>`), keeping TP1/Chandelier state isolated per open episode while falling back cleanly to chronological replay for legacy `NULL` rows.
   - Bound exclusively to host loopback (`127.0.0.1:8005`).
   - Ensures secure Paperclip agent communication.
   - Persists sanitized application logs to `shared_data/logs/bridge.log` (`RotatingFileHandler`, default `BRIDGE_LOG_MAX_BYTES=10485760` × `BRIDGE_LOG_BACKUP_COUNT=10`, max ~110 MB including active file) so **All Time** bridge logs survive container recreations; `/api/v1/system/logs` reads persisted logs first and falls back to Docker Engine API when unavailable or empty.

4. **Trading Dashboard (`trading-dashboard`)**:
   - Visual web dashboard built with React, Vite, and Express.js.
   - Real-time quotes monitoring, quota status, watchlist, and L0 screener configuration.
   - Standardizes timestamps across pages and Telegram alerts to dual DST-safe time: `YYYY-MM-DD HH:mm MYT | YYYY-MM-DD HH:mm NY` (`:ss` where seconds apply; intraday K-line crosshair HUD leads with `MM/DD HH:mm NY | MM/DD HH:mm MYT`; dense chart X-axis ticks and raw container stdout log rows stay single-zone/raw).

---

## 2. Environment Topology: Production vs Beta

The system enforces strict isolation between Production and Beta environments:

### 2.1 Production Environment
- **Official Subdomain**: `https://trade.julietmike.net/`
- **Application Container**: `stock_trading_dashboard` (port 3000).
- **Access Control / Authentication**: Protected by **Authentik SSO Outpost** (`auth.julietmike.net`). Users must authenticate through corporate identity flow before accessing dashboard.
- **NPM Routing**: Proxy Host 23 (Let's Encrypt certificate for `trade.julietmike.net`, Force SSL, HTTP/2).

### 2.2 Beta Testing Environment
- **Official Subdomain**: `https://stock-trader.beta.julietmike.net/`
- **Dedicated Beta Container**:
  - Service `trading-dashboard-beta` in `docker-compose.yml`.
  - Container name: `stock_trading_dashboard_beta`.
  - Runs on `stock_network` and `npm_default` networks.
  - Sets `DISABLE_AUTHENTIK_AUTH=true` to disable Authentik SSO checks for beta.
  - Prevents interference with production routing or test workflows.
- **NPM Routing**: Proxy Host 26 (Let's Encrypt wildcard `*.beta.julietmike.net`, Force SSL, HTTP/2, WebSocket Upgrade enabled). Configured to proxy directly (`proxy_pass`) to container `stock_trading_dashboard_beta:3000` without 302 redirects.

---

## 3. Running Services (Docker Compose)

### Run Production Environment:
> [!CAUTION]
> **Mandatory `-p stock_trader` Project Flag (HOM-712):** Never run `docker compose up` from a git worktree (e.g. `scratch/worktrees/prod-main`) without `-p stock_trader`. Omitting `-p` causes Docker Compose to create separate `<worktree>_opend_session_data` and `<worktree>_shared_trading_data` volumes, breaking the OpenD RSA handshake (`rsa_key.pem` mismatch) and isolating SQLite state.

> [!WARNING]
> **Agent Shell `PAPERCLIP_API_KEY` Trap (HOM-550):** Paperclip agent heartbeats export a short-lived agent JWT as `PAPERCLIP_API_KEY` in the shell, which overrides `.env` in `docker-compose.yml` and causes `HTTP 403: Agent can only invoke itself` when `mcp-bridge` wakes L1–L3 agents. Always unset `PAPERCLIP_API_KEY` when starting or recreating `mcp-bridge`:
```bash
env -u PAPERCLIP_API_KEY docker compose -p stock_trader up -d moomoo-opend screener-daemon mcp-bridge trading-dashboard
```

### Run Beta Environment for Testing:
```bash
docker compose up -d --build trading-dashboard-beta
```

---

## 4. L0 Stock Screener Configuration

L0 screening parameters are stored dynamically in `shared_data/screener_config.sqlite` (WAL mode):
- `min_price`: Minimum stock price limit ($1.00 to $10,000.00).
- `min_market_cap`: Minimum market capitalization (default: $1B).
- `min_volume`: Average daily volume (ADV20).
- `min_rvol` & `max_rvol`: Relative Volume (RVOL) range.
- `max_candidates_per_lane`: Maximum candidates processed into Stage 3 K-line enrichment per lane (valid range: **1 to 20 stocks**). Strictly controlled to protect Moomoo OpenAPI K-line quota budget (100 symbols / 30 days).
- `NON_COMMON_EQUITY_REJECTED` (Stage 0): Filters out preferred/perpetual/warrant/unit/right/debenture/ETF/ETN issues (e.g. `VAR RT`, `SER A PERP`, `PFD`, `PRF`, `PR A`) before lane scoring while allowing dual-class common stocks (e.g. `Alphabet Inc Series A`) and banks like `Preferred Bank`.
- `MAX_CANDIDATES_PER_CLUSTER` (env, default **`2`**, `0` disables, range `0–10`): Caps candidates per sector/theme cluster per lane in Stage 3 K-line enrichment using read-only `symbol_sector_cache` (`US.` stripped, 30-day TTL, clock-skew guard) with conservative name-keyword fallback.
- `DAY_MOM_MAX_CHANGE_PCT` (env, default **`15.0`**): Caps `DAY` mode `MOMENTUM` gain at `+15.0%` (`CHANGE_PCT_ABOVE_MAX_CAP`) to avoid chasing already-parabolic movers.

---

## 5. Testing & Quality Assurance (QA)

- **Unit & BVA Tests**:
  ```bash
  python3 -m pytest tests/test_max_candidates_lane_bva.py -v
  node dashboard/test_screener_config.js
  ```
- **Playwright E2E Tests**:
  ```bash
  /paperclip/bin/pw-browser run dashboard/test_screener_settings_e2e.js
  ```

---

## 6. Deployment & Operational Governance (HOM-523)

**Mandate Authority:** Requester Directive (Jefri, 2026-12-05)  
**Governance Scope:** All agents and operators performing production or staging deployments of Stock Trader services (`dashboard`, `mcp-bridge`, `screener`).

### 6.1 Mandatory Pre-Deploy & Post-Deploy Trading Switch Rule
To prevent the L0–L4 trading pipeline from making erratic buy/sell decisions or partial executions mid-rollout, every deployment must follow this exact sequence:

1. **Check & Record Pre-Deploy State**:
   - Query `GET /api/trading-enabled` (or inspect the Master Trading Switch in Settings) and record whether `trading_enabled` is currently `true` (ON) or `false` (OFF).
2. **Disable Trading During Deployment**:
   - Before stopping, rebuilding, or restarting containers, set trading to OFF (`POST /api/trading-enabled` with `{"enabled": false}`).
   - Verify `trading_enabled` is `false` so all L0 scans, L1–L4 deliberations, and buy/sell orders are halted throughout the rollout.
3. **Conditional Post-Deploy Restore**:
   - After deployment completes and all container health checks pass:
     - **If trading was ON (`true`) before deployment**: Restore trading to ON (`POST /api/trading-enabled` with `{"enabled": true}`).
     - **If trading was already OFF (`false`) before deployment**: Leave trading OFF (`false`). Do **not** force-enable trading if the operator had it turned off prior to the deploy.

### 6.2 Mandatory `PAPERCLIP_API_KEY` Shell Unset Rule for `mcp-bridge` (HOM-550)
**Mandate Authority:** Requester Directive (Jefri, 2026-12-07 — HOM-550)

Because `docker-compose.yml` passes `- PAPERCLIP_API_KEY=${PAPERCLIP_API_KEY:-}` to `stock_mcp_bridge`, any `PAPERCLIP_API_KEY` exported in the calling shell overrides `.env`. Inside a Paperclip agent heartbeat, `PAPERCLIP_API_KEY` is the agent's own short-lived JWT, which Paperclip RBAC blocks from waking other agents (`HTTP 403: Agent can only invoke itself`).

1. **Always Unset `PAPERCLIP_API_KEY` Before Starting/Recreating `mcp-bridge`**:
   ```bash
   env -u PAPERCLIP_API_KEY docker compose -p stock_trader up -d --force-recreate mcp-bridge
   ```
2. **Verify Container Key After Rollout**:
   - Confirm `stock_mcp_bridge` loaded the `pcp_board_...` key from `.env` (never an `eyJ...` agent JWT) and that L1–L3 dispatch wakes succeed without `HTTP 403`.

### 6.3 Mandatory Compose Project & Volume Isolation Rule (`-p stock_trader`, HOM-712)
**Mandate Authority:** Requester Directive (Jefri, 2026-12-11 — HOM-712)

Deploying from a worktree directory (such as `scratch/worktrees/prod-main`) without `-p stock_trader` causes Docker Compose to derive a different project prefix, creating fresh empty volumes (`prod-main_opend_session_data`, `prod-main_shared_trading_data`). This breaks the RSA key handshake (`rsa_key.pem` mismatch) between `stock_mcp_bridge` and `stock_moomoo_opend` and detaches `stock_trading_dashboard` from live SQLite state.

1. **Always Deploy Production with `-p stock_trader` (and from the main checkout whenever possible)**:
   ```bash
   env -u PAPERCLIP_API_KEY docker compose -p stock_trader up -d --build <service>
   ```
2. **Do Not Remove Pinned Names in `docker-compose.yml`**:
   - `docker-compose.yml` pins `name: stock_trader` and explicit volume names (`stock_trader_opend_session_data`, `stock_trader_shared_trading_data`). Keep these pinned in all branches.
3. **Mandatory Post-Deploy Volume Verification**:
   Run after every production container recreation and confirm all services share `stock_trader_*` volumes:
   ```bash
   for c in stock_moomoo_opend stock_mcp_bridge stock_trading_dashboard stock_screener_daemon; do
     echo "$c ->" $(docker inspect "$c" --format '{{index .Config.Labels "com.docker.compose.project"}} {{range .Mounts}}{{.Name}} {{end}}')
   done
   ```
   - `stock_moomoo_opend` and `stock_mcp_bridge` **must** both mount `stock_trader_opend_session_data`.
   - `stock_mcp_bridge`, `stock_trading_dashboard`, and `stock_screener_daemon` **must** all mount `stock_trader_shared_trading_data`.

### 6.4 Mandatory Moomoo OpenD Single Source of Truth Rule (Guardrails & Live State)
**Mandate Authority:** Requester Directive (Jefri, 2026-12-25)

All trading guardrails (`MAX_CONCURRENT_POSITIONS`, duplicate-order prevention, pending BUY exposure, and sizing) MUST read live account state **exclusively from Moomoo OpenD** (`query_positions(force_refresh=True)` and `query_orders(raise_on_error=True)`).
- Never use SQLite `paper_orders` rows (`PENDING`, `SUBMITTED`, `PARTIAL`, `WAITING_SUBMIT`, `SUBMITTED_PAPER_SIM`) as a live guardrail source — SQLite is historical audit/metadata only.
- If OpenD is disconnected, stale, returns non-`RET_OK`, or returns malformed order/position rows, guardrails retry up to **3×** and then fail closed with `MAX_CONCURRENT_POSITIONS_UNAVAILABLE` (never BUY).
- See [BLUEPRINT.md §10](BLUEPRINT.md#10-moomoo-opend-single-source-of-truth-mandate-guardrails--live-state) for exact status and side rules.

## Backtest Lab — Configurable Strategy & Risk Settings

All Backtest Lab strategy and risk controls default to the current live settings and never write back to `screener_config.sqlite` or `agent_activity.sqlite`. Overrides are persisted per run inside `backtest_runs.sqlite` and displayed in **Active Setup** and **Run Params**.

| Parameter | API Field | Default | Bounds / Notes |
| :--- | :--- | :--- | :--- |
| **Trading Mode** | `trading_mode` | Live `trading_mode` (`DAY`/`SWING`) | `ALL`, `DAY`, `SWING` |
| **Interval** | `interval` | Auto (`1m`/`5m` for `full_system` DAY; `day` for SWING) | Omit/`null` in `full_system` DAY for live-like resolution. Legacy `replay` accepts `1m`, `5m`, `15m`, `day`. |
| **Stop Loss (%)** | `sl_pct` | Live `day_mode_max_sl_pct` (fraction) | `0 < x < 1` (read-only live default; not editable in Backtest UI form) |
| **Take Profit (%)** | `tp_pct` | `2 ×` live SL% (fraction) | `0 < x < 1` (read-only live default; not editable in Backtest UI form) |
| **Starting Equity** | `starting_equity` | Live account equity (fallback `$10,000`) | `> 0` USD (read-only live default; not editable in Backtest UI form) |
| **Min RVOL** | `min_rvol` | Live `screener_config.min_rvol` | `>= 0` (blank = off) |
| **Max RVOL** | `max_rvol` | Live `screener_config.max_rvol` | `0.1–100.0` (must satisfy `min_rvol <= max_rvol`; enforced in L0 & entry) |
| **Min Price ($)** | `min_price` | Live `screener_config.min_price` (clamped `>= $5.00`) | `$5.00–$10,000.00` (Rule 4 penny stock floor for BUY) |
| **Min ADV20 Volume** | `min_volume` | Live `screener_config.min_volume` (`1,000,000`) | `50,000–1,000,000,000` |
| **Max Candidates / Lane** | `max_candidates_per_lane` | Live `screener_config.max_candidates_per_lane` (`5`) | Integer `1–20` per lane (`MOMENTUM` + `SETUP` dual-lane L0, up to `2×` unique symbols) |
| **Max New Fetches** | `max_new_fetches` | `null` (unlimited) | No artificial per-run fetch cap (Moomoo OpenD account quota still applies when `allow_fetch=true`) |
| **Scan Interval (s)** | `scan_interval_seconds` | Live `screener_config.scan_interval_seconds` (`300`) | Integer `60–3600` (Full System intraday entry-scan cadence; Exit Sentinel checks every fine base bar) |
| **Enforce Mode-Specific Exit Rules** | `mode_exit_enforcement_enabled` | Live `screener_config.mode_exit_enforcement_enabled` (`false`) | Full System `DAY` positions always flatten at session EOD (`15:50 ET` full-day / `12:50 ET` half-day) regardless of this flag. |
| **Allow Scale-In on Held Positions** | `allow_scale_in` | Live `screener_config.allow_scale_in` (`true`) | `true`: opens independent scale-in lots (max 3 lots/symbol) in Full System mode |
| **Maximum Capital Ceiling** | `max_buying_power` | Live `screener_config.max_buying_power` (`$100,000`) | `$50 – $100,000,000` (matches live; blank uses live default; Full System sizing & risk audit cap) |
| **Include Historical News** | `include_news` | `true` (ON) | Point-in-time historical news strictly `<= sim_cutoff` (explicit `false` disables it) |
| **Date Range (NY)** | `from_date`, `to_date` | Last 7 days ending latest completed NY trading date | Completed NY trading dates only (today allowed once US RTH closes at `16:00 ET`; before `16:00 ET` capped at yesterday NY); UI disables later dates via `max` and API returns HTTP `422` |

Use **Reset to Live Settings** in Backtest Lab to clear manual overrides and re-sync with live values.

### Full System Live Parity Rules

- **Shared Pure Engine (`bridge/src/trading_engine.py`):** Stateless, strictly acyclic decision module (zero direct OpenD/SQLite/HTTP/`datetime.now()` imports). Live (`agent_pipeline.py`) delegates `calculate_composite_score`, `evaluate_tp1_fee_eligibility`, and `calculate_fee_aware_breakeven_sl`; Backtest (`backtest_simulator.py` / `backtest_engine.py`) delegates NYSE calendar/session windows, `evaluate_composite_gate`, `evaluate_exit_decision`, TP1/breakeven, Chandelier trailing, and dynamic `compute_position_sizing` (no hardcoded `default_quantity`).
- **Data provider (Moomoo-only):** Full System Backtest uses `moomoo_subscribed` (`backtest_cache.sqlite`) exclusively. Live `screener-daemon` persists daily Stage 0–2 snapshots (with lane scores and Stage 3 `in_watchlist` flags) to `shared_data/l0_snapshots.sqlite` (WAL mode) keyed by `(trade_date, trading_mode, symbol)` whenever `source == "REAL"` and `is_live` is True. Backtest L0 checks `l0_snapshots.sqlite` first (read-only `mode=ro`), then read-only `read_cached_bars()` on `watchlist.json` + DB history (zero quota burn or `fetcher()` calls during L0). If neither exists for the requested date, L0 fails closed (`meta.symbols_scanned = []`, `l0_data_source = "no_l0_data"`, `NO_L0_DATA_FOR_DATE` in `decision_log`) instead of falling back to hardcoded `DEFAULT_UNIVERSE`.
- **Base bars & cadence:** `full_system` DAY auto-selects `1m` (or `5m`) instead of hardcoded `15m`, honoring `scan_interval_seconds` for entry scans and checking exits on every base bar.
- **NYSE Calendar:** Skips observed NYSE holidays and applies half-day early-close windows (`11:50 ET` DAY entry cutoff, `12:50 ET` EOD flatten on Christmas Eve, Black Friday, July 3).
- **Hard Rules & Gates:** Enforces Rule 1 (`1%` risk budget on full effective equity via `MAX_SINGLE_TRADE_RISK_PCT`, rejects `qty_by_risk == 0`), Rule 2 (5% daily drawdown circuit breaker), Rule 3 (PDT 3 day trades/5 business days for effective equity `< $25k`), Rule 4 (`$5` floor), Rule 5 (`qty <= 1%` daily ADV20 when available), `resolve_position_limits()` (max concurrent positions & single-counter `%`), and `MoomooFeeModel.evaluate_fee_drag_gate()`.
- **Exit Sentinel:** ATR-based SL (clamped `<= DAY_MODE_MAX_SL_PCT` `4%` in DAY), Mode A TP1 50% partial exit (`qty >= 2`, fee drag `<= 30%`) + ceilinged SELL-fee-verified runner breakeven SL (scoped to the active entry order `id`) + Chandelier trailing stop (`hwm - 2.0 * ATR`, tightening to `POST_TP1_TIGHT_ATR_MULTIPLIER=1.25` for `DAY` runners at `>= +8.0%` gain or `>= 14:30 NY`), plus `POST_TP1_EARLY_EXIT_COOLDOWN_SECONDS=600` before `L2_EARLY_EXIT`, followed by SWING volatility surge (`> 2.5 * ATR`).
- **Pending Entry Guard:** During regular trading hours (outside the EOD flatten window), automatically cancels unfilled `DAY` `BUY` orders (`dealt_qty = 0`) when age `>= PENDING_BUY_TTL_MINUTES` (`20`, `0` disables TTL), price `<= SL` (`SL_BREACH_GUARD`), price `<= limit * (1 - PENDING_BUY_BEARISH_DROP_PCT)` (`1.5%`, `FALLING_KNIFE_DROP`), or price `>= limit * (1 + PENDING_BUY_RUNAWAY_PCT)` (`2.0%`) / `>= TP` (`RUNAWAY_PRICE_GUARD`). Controlled by `PENDING_ENTRY_GUARD_ENABLED=true`. Handles broker `FILLED_ALL` cancel races by marking orders `FILLED` and invalidating the positions cache.
- **Session Retrospective Fee Accounting:** `build_session_retrospective` allocates entry fees strictly via `entry_lot_allocations` (`alloc_qty / entry_order_qty`) when available and counts each referenced exit order's fee once per ticker (with pro-rated flip-order exit legs and canonical-ID deduplication fallback for legacy comma-separated `entry_order_id` refs) so partial, flip, and multi-day exits never double-count the `$0.99` minimum BUY commission. `get_closed_trades` (`_match_trades_and_enrich_orders`) uses the same `_resolve_order_fee` / `_resolve_order_qty` helpers, pro-rates entry fees across partial exits (flushing residual cents on lot exhaustion), and pro-rates flip-order exit legs with exact cent conservation so P&L Analytics matches Session Retrospective.
- **L0 / L1–L3:** Computes `rs_spy` (benchmarking `US.SPY` without forcing it into candidate lanes), fixes VCP contraction `SETUP` lane scoring, hard-blocks `rsi_14 > DAY_MAX_RSI_14` (`70.0`), `volume_ratio_20 < MIN_VOLUME_RATIO_20` (`0.80`), resistance headroom `< DAY_MIN_RESISTANCE_HEADROOM_PCT` (`2.5%`), `atr_pct < DAY_MIN_ATR_PCT` (`0.8%`), `INTRADAY_FADE` (pullback from `session_high` `> DAY_MAX_PULLBACK_FROM_HIGH_PCT=3.5%` while `< VWAP`), `SECTOR_CLUSTER_CAP` (`DAY_MAX_POSITIONS_PER_CLUSTER=1` via 24h-cached Finnhub industry + theme keywords/aliases), `SECTOR_SL_COOLDOWN` (`DAY_SECTOR_SL_COOLDOWN_SECONDS=2700` per cluster after `EXIT_SENTINEL_STOP_LOSS`), `DAILY_NET_LOSS_CAP` (`DAY_MAX_DAILY_NET_LOSS_PCT=2.5%` FIFO net P&L incl. fees), `CONSECUTIVE_SL_CIRCUIT_BREAKER` (`DAY_MAX_CONSECUTIVE_SL=2`), `SYMBOL_EXIT_COOLDOWN` (`SYMBOL_EXIT_COOLDOWN_SECONDS=3600` after SL/Chandelier exit), `DAY_NATURAL_ATR_SL_CAP` (`DAY_REJECT_WIDE_ATR_SL=true` rejects `1.5× ATR% > DAY_MODE_MAX_SL_PCT`), and fee-inclusive `COMBINED_RISK_CAP` (`RULE1_INCLUDE_FEES=true`) in DAY, treats buyout keywords as hard veto (no positive bonus for `"acquisition"`), gates LLM `BUY` confidence `< 0.65`, separates `POST_EXIT_COOLDOWN_MINUTES=60` from watchlist cooldown (`30m`), appends every per-tick `SKIP`/`NO_DATA` row to `decision_log` without deduplication (up to safety caps of `10000` `SKIP` rows and `2000` `NO_DATA` rows, setting `meta.decision_log_truncated` while keeping exact `meta.skip_counts_by_reason`, `meta.raw_skip_total`, and `meta.raw_no_data_total`) so `summary.filtered_out` matches logged `SKIP` rows, and waits up to `PAPERCLIP_BACKTEST_IDLE_WAIT_SECONDS` (`15.0s`, capped at `120.0s`) for the Paperclip Haziq agent to become idle before pre-flight `AGENT_BUSY` and after receiving a verdict (failing closed on invalid agent status and cancelling only unfinished/non-terminal issues).
- **Backtest Log Tabs:** UI splits `decision_log` into **L0 Log** and **L1 → L4 Log** tabs; switching tabs or runs resets filters and falls back to Equity Curve when a log tab has no rows. Legacy persisted Yahoo runs remain searchable as `"yahoo"` in Run History.
- **Live Progress, Streaming Logs & Cancel:** While a `full_system` run is `RUNNING`, `backtest_store.py` persists throttled (`1.5s` minimum interval, with immediate flush on phase transitions `FETCHING_BARS`, `SIMULATING` start, `COMPLETED`, and `CANCELLED`; `BUY`/`SELL` updates follow the `1.5s` throttle to prevent write amplification) `progress_json` (`progress_pct` clamped `0–100`, `phase`, `sim_time`, `current_symbol` during `FETCHING_BARS`, `day_index`, `total_days`, `open_positions_count`, `llm_calls_used`, `cancel_requested`) and partial `summary_json`/`result_json` snapshots so the UI updates progress, KPIs, equity curve, trades, and logs live via polling. `POST /api/v1/backtest/runs/{run_id}/cancel` (proxied at `POST /api/backtest/runs/:runId/cancel`) marks `PENDING` runs `CANCELLED` immediately, cooperatively cancels `RUNNING` `full_system` runs (keeping partial results as `CANCELLED` and stopping Paperclip `[BACKTEST]` polling cleanly), and returns `409 Conflict` for `RUNNING` legacy `replay` or inactive runs (`404` when missing). Run History includes a `Cancelled` filter tab.

## Company Info Drawer & K-Line Chart Enhancements

- **Counter/Company Info Endpoint**
  - Bridge: `GET /api/v1/market/company-info?symbol=<SYM>` (authenticated via `X-Service-Token`).
  - Dashboard proxy: `GET /api/market/company-info?symbol=<SYM>` (authenticated, canonical `US.<TICKER>` key, 60s TTL cache, bounded size).
  - Aggregates SQLite `symbol_sector_cache`, Finnhub `/api/v1/stock/profile2` (24h in-memory cache), and Moomoo `get_market_snapshot` (zero 30-day K-Line history quota).
  - Never fabricates missing data: returns `null` (rendered as `—`) alongside per-source status flags (`sector_cache`, `finnhub`, `moomoo_snapshot`).
- **K-Line Chart Drawer Defaults & Session Shading**
  - Automatically defaults to **`15M`** in `DAY` mode and **`1D`** in `SWING` mode whenever opened or closed.
  - Starts at **`150`** candles (default zoom `40`) and progressively loads older candles when scrolling near the left edge (`150 → 350 → 650 → 1000`, zero 30-day history quota; uses `acquire_sub=false` so OpenD subscription `ref_count` never leaks). Dashboard `/api/kline` proxy caches by `symbol:interval:num`.
  - On intraday charts (`15M`, `5M`, `1M`), distinguishes **Pre-Market (04:00–09:30 NY, sunrise)**, **Regular Hours (09:30–16:00 NY, sun)**, **After-Hours (16:00–20:00 NY, crescent moon)**, and **Overnight (`OVN`, moon & star when present)** with continuous shaded bands, dashed vertical session dividers, Moomoo-style vector badges on the chart canvas, NY-time crosshair/axis labels, a matching legend strip, and a hover session badge.
  - Header includes a Company Info button opening `CompanyInfoDrawer` for the active counter.

## Telegram Trade Order Alerts

- Configure in **Settings → Gateway & API → Telegram Trade Alerts** (stored in `screener_config.sqlite`).
- Optional env fallbacks in `.env`: `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID`, `TELEGRAM_ENABLED`, `TELEGRAM_NOTIFY_ENTRY`, `TELEGRAM_NOTIFY_EXIT`.
- **Selectable alert types:**
  - **Entry** (`telegram_notify_entry`): Entry orders (`[ENTRY]` with symbol, side, qty, entry price, SL, TP, source, mode, status, order ID, time).
  - **Exit** (`telegram_notify_exit`): All exit orders (`[EXIT]` with readable reason such as `Stop Loss`, `Take Profit (TP1)`, `Full Target`, `Chandelier Trailing Stop`, `Day Time Exit (EOD)`, `Agent Early Exit`, or `Manual Liquidation`).
- Bot tokens are masked in API responses (`••••XXXX`), redacted in audit logs (`[REDACTED]`), and never logged or leaked in HTTP error messages.
- Use **Send Test** (`POST /api/telegram/test`) to verify saved credentials with a 5-second timeout.
- Alerts dispatch asynchronously on a daemon thread after order submission and DB commit, so Telegram outages never block or fail trades. `BROKER_IMPORT` and rejected orders are excluded.
