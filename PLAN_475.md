# Plan: Fix Papertrade (SIMULATE) Balance Integration & Fast Trading Account Switch

Branch: `fix/hom-475-papertrade-balance-switch`
Issue: HOM-475 (Parent: HOM-474 / HOM-469)
Status: waiting for go (implementation NOT started)

## 1. Goal & Acceptance Criteria
- **Goal**: Ensure `trade.julietmike.net` displays accurate, up-to-date Moomoo OpenD account balances matching the active `acc_id` selected in Fast Trading Account Switch (e.g., `SIMULATE` `acc_id: 3123530`).
- **Acceptance Criteria**:
  1. When user selects an active `acc_id` in Fast Trading Account Switch, `MoomooClient` queries `accinfo_query(..., refresh_cache=True)` for that `acc_id` and updates `cash_balance`, `total_equity`, and `buying_power`.
  2. When `accinfo_query` fails or returns empty during account switch, `switch_account()` fails closed (returns error and does not keep stale balances from the previous account).
  3. When `bridge.cash_balance`, `bridge.total_equity`, or `bridge.buying_power` is `null` or non-finite, `KpiCards.jsx` displays `N/A` instead of `$0.00`.

## 2. Root Cause Analysis (RCA)
1. **Missing `refresh_cache=True` in `accinfo_query()`** (`bridge/src/moomoo_client.py:934, 1094`):
   - `connect()` and `switch_account()` call `ctx.accinfo_query(trd_env=env_val, acc_id=acc_num, currency="USD")` without `refresh_cache=True`.
   - OpenD SDK defaults `refresh_cache=False`, returning stale cached balances instead of fresh broker values.
2. **Silent stale-balance fallback in `switch_account()`** (`bridge/src/moomoo_client.py:1110-1121`):
   - When `accinfo_query` fails or returns empty/None, `if matched:` silently sets `self._account_id = clean_id` and returns `True` without updating `_cash_balance` or `_total_equity`.
   - This leaves the UI showing the previous account's balance under the new `acc_id` (`3123530`).
   - Existing test `tests/test_opend_session_bva.py:73` mocked `accinfo_query.return_value = (0, None)`, which masked this bug.
3. **Missing `buying_power` mapping and UI null-check bug** (`bridge/src/moomoo_client.py:940, 1100, 1134`, `bridge/src/routes/health.py:48`, `dashboard/src/components/KpiCards.jsx:25-32`):
   - `MoomooClient` only extracts `cash` and `total_assets`, omitting `power` (`buying_power`), and does not guard against `NaN` values.
   - `KpiCards.jsx` checks `!== undefined` instead of `!= null && Number.isFinite(...)`. When backend returns `null`, `Number(null)` renders `$0.00`.
   - `KpiCards.jsx` reads `bridge.trd_env` (undefined in `/status`, which sends `environment`), always falling back to `'SIMULATE'`.

## 3. User Review Required
- **Security Policy on `REAL` Accounts**:
  - Existing tests (`tests/test_moomoo_client_bva.py:202`, `tests/test_moomoo_mutations_sdlc3b.py:24`) enforce that `MoomooClient` is locked to `SIMULATE` and `switch_account()` rejects `REAL` accounts (`"REAL trading account is strictly prohibited"`).
  - Proposed approach: Keep order execution strictly locked to `SIMULATE`, and keep `switch_account()` rejecting `REAL` unless you explicitly want `REAL` enabled for read-only balance viewing. Please confirm if `SIMULATE`-only guard should remain enforced.

## 4. Files to Modify
- `[MODIFY] bridge/src/moomoo_client.py`: Pass `refresh_cache=True` in `accinfo_query()`, extract `buying_power` (`power`), guard against `NaN`, and remove silent stale-balance fallback in `switch_account()`.
- `[MODIFY] bridge/src/routes/health.py`: Expose `buying_power` and `trd_env` in `GET /status` response.
- `[MODIFY] dashboard/src/components/KpiCards.jsx`: Fix `null` checks (`!= null && Number.isFinite(...)`), map `bridge.environment`, and display `buying_power`.
- `[MODIFY] dashboard/src/components/OpendControlPanel.jsx`: Sync `selectedAccount` with live `bridge.account_id` updates.
- `[MODIFY] tests/test_opend_session_bva.py`: Update mock `accinfo_query` to return valid DataFrame for switch test.
- `[NEW] tests/test_balance_switch_regression_bva.py`: Add regression, BVA, and `SIMULATE` / `REAL` guard & field mapping tests.

## 5. Technical Approach
1. Add a shared helper `_extract_account_balances(df_info)` in `MoomooClient` to safely parse `cash`, `total_assets`, and `power` (`buying_power`) with `math.isfinite` checks.
2. Pass `refresh_cache=True` to `ctx.accinfo_query(...)` in both `connect()` and `switch_account()`.
3. Remove the `if matched:` fallback in `switch_account()` so failed/empty `accinfo_query` returns `(False, ...)` without corrupting balance state.
4. Expose `buying_power` in `get_account_info()` and `GET /status`.
5. Update `KpiCards.jsx` with strict null/finite currency formatting (`N/A` on `null`/`NaN`) and `buying_power` display.
6. Run unit, BVA, regression, and Playwright E2E tests against `https://hom-474-stock-trader-beta.julietmike.net`.

## 6. Test Plan
- **Regression Test (Fails on old code)**: Verify `switch_account("3123530")` fails closed when `accinfo_query` returns empty/error, and verify `refresh_cache=True` is passed.
- **BVA & Mapping Tests**: Test `cash=0.0`, `NaN`, `None`, missing `power` column, `SIMULATE` switch success, and `REAL` guard behavior.
- **E2E Scenario**: Open beta dashboard, switch account in Fast Trading Account Switch, and verify KPI card updates balance and shows `N/A` when disconnected.

## 7. Risks & Non-Goals
- **Risks**: Live OpenD container is needed for real broker verification; unit tests use mocked SDK contexts.
- **Non-Goals**: Enabling live `REAL` order execution (`submit_order` remains strictly `SIMULATE`-only).
