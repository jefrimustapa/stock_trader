# Plan: Implement Hybrid Dynamic Fee-Aware TP1 & Exit Sentinel Guard

Branch: `feat/hom-492-fee-aware-tp1`
Issue: HOM-492 (Parent: HOM-490, RCA: HOM-491)
Status: waiting for go (implementation NOT started)

## 1. Goal & Acceptance Criteria
- Prevent `EXIT_SENTINEL_TP1` from closing trades with negative Net P&L after Moomoo fees.
- **Acceptance Criteria**:
  - When `allocated_shares < 2` or partial-exit fee drag is too high, system skips partial TP1 (Mode B).
  - When `allocated_shares >= 2` and fee drag is acceptable, `tp1_price` clears fee breakeven plus net profit margin (Mode A).
  - `evaluate_exit_sentinel` enforces `gross_pnl > roundtrip_fee` before triggering `EXIT_SENTINEL_TP1`.
  - After TP1 partial exit, `stop_loss_price` updates to `MoomooFeeModel.calculate_breakeven_sl(entry_price, remaining_qty)`.

## 2. Root Cause Analysis (RCA)
- **What broke**: `US.LCLN` (Qty 1, Buy `$27.47`, Sell `$29.45`) exited via TP1 with Gross `+$1.98`, Fees `-$2.46`, Net `-$0.48`.
- **Why it failed**:
  - `evaluate_haziq_synthesis` (`bridge/src/agent_pipeline.py:870-872`) sets `tp1_price` using R:R only, ignoring Moomoo fees.
  - `evaluate_exit_sentinel` (`bridge/src/agent_pipeline.py:1985-2003`) uses `tp_qty = max(1, abs_qty // 2)` and triggers TP1 without checking `gross_pnl > roundtrip_fee`.
  - Post-TP1 SL update sets `stop_loss_price = entry_price` instead of fee-aware breakeven SL.
- **Why existing tests missed it**: BVA tests (`test_agent_monitoring_exit_bva.py:199,201`) asserted `qty=1` TP1 rounding and raw `entry_price` SL.

## 3. Files to Modify
- `bridge/src/agent_pipeline.py`: Add Hybrid Dynamic Mode A/B logic in `evaluate_haziq_synthesis` and `evaluate_exit_sentinel`.
- `tests/test_fee_aware_tp1_bva.py` (new): Add BVA/branch tests for Mode A, Mode B, Net P&L guard, and SL update.
- `tests/test_agent_monitoring_exit_bva.py`: Update legacy `qty=1` and raw `entry_price` SL assertions to match Mode B and fee-aware SL.

## 4. Technical Approach
1. Define a shared fee-drag threshold helper (e.g., max round-trip fee ratio <= 30% of nominal TP1 gross gain or `tp_qty >= 1` with `abs_qty >= 2`).
2. In `evaluate_haziq_synthesis` (`bridge/src/agent_pipeline.py:869-890`):
   - Compute `tp_qty = allocated_shares // 2`.
   - If `allocated_shares >= 2` and fee drag on `tp_qty` is within threshold:
     - Floor `tp1_price >= MoomooFeeModel.calculate_breakeven_sl(price, tp_qty)` + minimum net profit margin.
     - Recompute `rr_ratio` from the adjusted `tp1_price`.
   - Else (`allocated_shares < 2` or high fee drag):
     - Do not rely on fee-negative partial exit; keep full-target / trailing management.
3. In `evaluate_exit_sentinel` (`bridge/src/agent_pipeline.py:1984-2004`):
   - Compute `tp_qty = abs_qty // 2`.
   - **Mode B**: If `abs_qty < 2` or `tp_qty` round-trip fee ratio exceeds threshold, skip `EXIT_SENTINEL_TP1`.
   - **Mode A**: Compute `gross_pnl` (LONG and SHORT) and `roundtrip_fee = MoomooFeeModel.calculate_roundtrip_fee(...)["total_fee"]`.
   - Require `gross_pnl > roundtrip_fee` before executing `EXIT_SENTINEL_TP1`.
   - After TP1, set `remaining_qty = abs_qty - tp_qty` and update `stop_loss_price` to `MoomooFeeModel.calculate_breakeven_sl(entry_price, remaining_qty)` (or SHORT equivalent).
4. Run unit/BVA tests (`unittest` / `pytest`) and verify all existing exit sentinel tests pass.

## 5. Test Plan
- **BVA & Branch Cases**:
  - `abs_qty = 1` -> Mode B: `EXIT_SENTINEL_TP1` skipped.
  - `abs_qty >= 2` with high fee drag -> Mode B: `EXIT_SENTINEL_TP1` skipped.
  - `abs_qty >= 2` with `gross_pnl <= roundtrip_fee` -> Mode A guard blocks TP1.
  - `abs_qty >= 2` eligible (LONG & SHORT) -> Mode A executes TP1 and updates SL to `calculate_breakeven_sl`.
  - `evaluate_haziq_synthesis` floors `tp1_price` above fee breakeven + margin when `allocated_shares >= 2`.
- **E2E / Integration**:
  - Simulate `US.LCLN` scenario (`qty=1`, `entry=27.47`, `price=29.45`) through `evaluate_exit_sentinel` and verify no negative-net TP1 fires.
  - Backend-only change (no UI changes; Step 5a / Beta preview N/A).

## 6. Risks & Non-Goals
- **Risks**: Updating `qty=1` and raw `entry_price` SL behavior changes two legacy assertions in `test_agent_monitoring_exit_bva.py`.
- **Non-Goals**: Changing `MoomooFeeModel` fee rates, modifying UI/frontend, or pushing/opening PR before Zahrin QA and Jefri approval.
