# Plan: Add Moomoo Market Status Pill to L1-L4 Page

Branch: `feat/hom-547-moomoo-market-status-pill`
Issue: HOM-547 (Parent: HOM-546)
Status: waiting for go (implementation NOT started)

## 1. Goal & Acceptance Criteria
- Display a live US market status pill on the L1-L4 Agent Team Activity page.
- Query the real US market session state from Moomoo OpenD (`get_global_state`).
- **Acceptance Criteria**:
  - When a user opens the L1-L4 page, they see a Moomoo US market status pill in the header.
  - The pill shows the current session: Pre-Market, Regular, After-Hours, Overnight, Closed, Waiting Open, or Unavailable.
  - The pill color reflects the active state (green for Regular, amber/info for extended hours, grey for Closed/Unavailable).
  - The status refreshes automatically with the 10-second activity poll and on manual Refresh.

## 2. Root Cause Analysis (RCA)
- N/A (New Feature / Non-bugfix).

## 3. Files to Modify
- `bridge/src/moomoo_client.py`: Add `get_us_market_status()` using `OpenQuoteContext.get_global_state()` with state mapping and short TTL cache.
- `bridge/src/agent_pipeline.py`: Include `market_status` in `get_recent_activity()` response with safe fallback on broker errors.
- `dashboard/src/pages/AgentsPage.jsx`: Render the Moomoo US market status pill (`Chip`) in the page header.
- `tests/test_moomoo_market_status_bva.py`: Add BVA and branch coverage unit tests for market state mapping and fallback.
- `dashboard/test_hom547_market_status_playwright.js`: Add Playwright E2E test verifying the pill renders on the L1-L4 page.

## 4. Technical Approach
1. **Add Moomoo state mapping**: Map Moomoo `MarketState` strings (`PRE_MARKET_BEGIN`, `MORNING`, `AFTERNOON`, `AFTER_HOURS_BEGIN`, `OVERNIGHT`, `CLOSED`, `WAITING_OPEN`, etc.) to `{raw_state, label, category, is_open, source, updated_at}`.
2. **Fetch global state safely**: In `MoomooClient.get_us_market_status()`, call `ctx.get_global_state()`, read `market_us`, and cache for 10 seconds to avoid redundant OpenD calls.
3. **Handle disconnected OpenD**: Return `{"raw_state": "UNAVAILABLE", "label": "Unavailable", "category": "unavailable", "is_open": False, "source": "unavailable"}` when OpenD is offline or errors.
4. **Expose via activity API**: Call `client.get_us_market_status()` in `AgentPipeline.get_recent_activity()` and attach `"market_status"` to the response payload.
5. **Render UI pill**: Add a Material UI `Chip` (`id="chip-moomoo-market-status"`) next to the existing SIMULATE chip in `AgentsPage.jsx` with a status dot icon and tooltip showing raw Moomoo state.
   - *Rejected alternative*: Computing market status from local clock in frontend. Rejected because the requirement specifies Moomoo OpenD as the source of truth.

## 5. Test Plan
- **Unit Tests (BVA + Branch Coverage, < 15 min)**:
  - Test all US `MarketState` variants (`PRE_MARKET_BEGIN`, `MORNING`, `AFTERNOON`, `AFTER_HOURS_BEGIN`, `OVERNIGHT`, `CLOSED`, `WAITING_OPEN`, `REST`, `NONE`).
  - Test boundary/invalid inputs: empty string, `None`, unknown state string, non-OK return code, missing `quote_ctx`, and raised exceptions.
  - Test 10-second cache hit vs. expiry behavior and `get_recent_activity()` payload inclusion.
- **E2E Test (Playwright)**:
  - Open the L1-L4 page (`AgentsPage`) in `playwright-browser` against the beta deployment.
  - Verify `#chip-moomoo-market-status` is visible, displays a valid Moomoo market status label, and survives a manual Refresh click.

## 6. Risks & Non-Goals
- **Risks**: Moomoo OpenD may be temporarily disconnected or `qot_logined` may be `'0'`; mitigated by safe fallback to `Unavailable` without breaking `/api/v1/agents/activity`.
- **Non-Goals**: Modifying market status pills on Overview, Watchlist, or L0 pages (out of scope for HOM-547).
