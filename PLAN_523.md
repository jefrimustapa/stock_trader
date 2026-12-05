# Plan: Implement trading on/off toggle in Settings to disable L0-L4 buy and sell

Branch: `feat/hom-523-trading-toggle`
Issue: HOM-523 (Parent: HOM-522)
Status: waiting for approval (implementation NOT started)

## 1. Goal & Acceptance Criteria
- Add a master Trading On/Off toggle in the Settings page.
- When enabled (ON), the toggle is green and L0-L4 trading runs normally.
- When disabled (OFF), the toggle is gray and all L0-L4 buy/sell and trading activities stop.
- Update `BLUEPRINT.md` to document the deployment governance rule: record the trading system's state before deploy, disable trading during deploy, and only turn it back on after deployment completes if it was previously ON (leave it OFF if it was already OFF).
- Acceptance Criteria:
  - When user toggles Trading OFF in Settings, the toggle turns gray and persists across reloads.
  - When Trading is OFF, L0 screener, L1-L4 agent pipeline, buy orders, and sell/exit orders are blocked.
  - When user toggles Trading ON in Settings, the toggle turns green and L0-L4 trading resumes.
  - `BLUEPRINT.md` documents the pre-deploy state capture, disable-during-deploy, and conditional post-deploy restore rule.

## 2. Root Cause Analysis (RCA)
- N/A (New Feature / Non-bugfix)

## 3. Files to Modify
- `dashboard/server.js` — Add `trading_enabled` column to `screener_config`, expose `GET/POST /api/trading-enabled`, and include in `/api/screener/config` and `/api/status`.
- `dashboard/src/pages/SettingsPage.jsx` — Render green (ON) / gray (OFF) Trading toggle with confirmation feedback and OFF-mode banner.
- `screener/src/config.py` — Read `trading_enabled` from `screener_config.sqlite` (default `True`).
- `screener/src/main.py` — Skip L0 market universe scan cycle when `trading_enabled` is `False`.
- `bridge/src/config.py` — Add `get_trading_enabled()` helper reading `screener_config.sqlite`.
- `bridge/src/agent_pipeline.py` — Add `get_trading_enabled_status()`; block L1-L4 `run_simulation_cycle`, `execute_position_exit`, and `run_l4_exit_sentinel` when OFF.
- `bridge/src/main.py` — Skip periodic background agent pipeline loop when `trading_enabled` is `False`.
- `bridge/src/routes/trade.py` — Reject `/submit` and `/exit-request` with HTTP 403 (`TRADING_DISABLED`) when OFF.
- `bridge/src/routes/health.py` — Include `trading_enabled` in health/status response.
- `BLUEPRINT.md` — Add Section 9 documenting the deployment governance rule (record pre-deploy state, disable trading during deploy, and only re-enable after deploy if it was previously ON).

## 4. Technical Approach
1. **Persist `trading_enabled` in SQLite**: Add `trading_enabled INTEGER NOT NULL DEFAULT 1 CHECK (trading_enabled IN (0, 1))` to `screener_config` via `ALTER TABLE` migration.
2. **Expose Dashboard API**: Add `GET/POST /api/trading-enabled` (validating strict boolean `enabled`) and audit logging (`ENABLE_TRADING` / `DISABLE_TRADING`). Also return `trading_enabled` in `GET /api/screener/config` and `GET /api/status`.
3. **Add Settings UI Toggle**: Add a prominent Trading Control bar in `SettingsPage.jsx` using MUI `Switch` styled green when ON and gray when OFF.
4. **Gate L0 Screener**: Update `screener/src/main.py` to skip universe scan and watchlist generation when `trading_enabled` is `False`.
5. **Gate L1-L4 Pipeline & Trade Routes**: Update `AgentPipeline` and `trade.py` so simulation cycles, L4 exit sentinel, manual `/submit`, and `/exit-request` are all blocked when `trading_enabled` is `False`.
6. **Rejected Alternative**: Reusing `pause_buying` was rejected because `pause_buying` only blocks new buys while allowing L0 scans and L4 sells.
7. **Document Deployment Governance in `BLUEPRINT.md`**: Add Section 9 (`Deployment & Operational Governance`) specifying the mandatory deploy sequence: (1) check and record the current `trading_enabled` state (`GET /api/trading-enabled`), (2) disable trading (`POST /api/trading-enabled` with `{"enabled": false}`) before deploying to prevent erratic L0-L4 decisions during rollout, and (3) after deployment completes and health checks pass, restore trading to ON only if it was previously ON (if it was already OFF, leave it OFF).

## 5. Test Plan
- **BVA & Unit Tests**:
  - `POST /api/trading-enabled`: test `true`, `false`, invalid types (`"true"`, `1`, `null`, missing body) -> 400.
  - `bridge/tests`: test `run_simulation_cycle`, `execute_position_exit`, `run_l4_exit_sentinel`, `/api/v1/trade/submit` (BUY and SELL), and `/api/v1/trade/exit-request` when `trading_enabled=0` vs `1`.
  - `screener`: test `ScreenerConfig.load_active_config()` with `trading_enabled=0` vs `1`.
- **E2E User Scenario (Playwright)**:
  - Open Settings page -> verify Trading toggle is green (ON) -> click to turn OFF -> verify toggle turns gray and persists after page reload -> verify trade/simulation API calls are blocked -> toggle back ON and verify green state.
- **Documentation Verification**:
  - Verify `BLUEPRINT.md` includes the pre-deploy state capture, disable-during-deploy, and conditional post-deploy restoration rule.

## 6. Risks & Non-Goals
- **Risk**: In-flight orders already submitted to OpenD before toggling OFF are not auto-cancelled (unlike Rule 8 Kill Switch).
- **Non-Goal**: Emergency position liquidation (Rule 8 Kill Switch remains separate).
- **Non-Goal**: Modifying `cohu` or unrelated `HOM-521` work.
