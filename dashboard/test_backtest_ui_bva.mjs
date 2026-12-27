import assert from 'node:assert/strict';
import {
  buildBacktestPayload,
  computeRunComparison,
  normalizeEquityPoints,
  formatCurrency,
  formatPercent,
  formatProfitFactor,
  resolveSystemStrategyDefaults,
  hasStrategyOverrides,
} from './src/utils/backtestHelpers.js';

// 1. buildBacktestPayload valid baseline
{
  const { payload, error } = buildBacktestPayload({
    from_date: '2026-12-20',
    to_date: '2026-12-24',
    source: 'orders',
    trading_mode: 'ALL',
    interval: '5m',
    sl_pct: '0.02',
    tp_pct: '0.04',
    min_rvol: '',
    slippage_bps: '5',
    default_quantity: '10',
    starting_equity: '10000',
    allow_fetch: false,
    max_new_fetches: '20',
  });
  assert.equal(error, null);
  assert.equal(payload.from_date, '2026-12-20');
  assert.equal(payload.min_rvol, null);
  assert.equal(payload.allow_fetch, false);
  assert.equal(payload.slippage_bps, 5);
}

// 2. buildBacktestPayload BVA rejections
const badCases = [
  { from_date: '2026-12-25', to_date: '2026-12-20' }, // inverted dates
  { from_date: '2026-01-01', to_date: '2026-12-20' }, // > 90 days
  { from_date: '2026-02-30', to_date: '2026-03-01' }, // invalid calendar date
  { from_date: '2026-12-20', to_date: '2026-12-20', trading_mode: 'DAY', interval: 'day' }, // DAY + day
  { from_date: '2026-12-20', to_date: '2026-12-20', sl_pct: 0 },
  { from_date: '2026-12-20', to_date: '2026-12-20', sl_pct: 1 },
  { from_date: '2026-12-20', to_date: '2026-12-20', tp_pct: 1 },
  { from_date: '2026-12-20', to_date: '2026-12-20', slippage_bps: -1 },
  { from_date: '2026-12-20', to_date: '2026-12-20', slippage_bps: 10000 },
  { from_date: '2026-12-20', to_date: '2026-12-20', min_rvol: -0.1 },
  { from_date: '2026-12-20', to_date: '2026-12-20', max_new_fetches: 51 },
  { from_date: '2026-12-20', to_date: '2026-12-20', max_new_fetches: 2.5 },
  { from_date: '2026-12-20', to_date: '2026-12-20', default_quantity: 0 },
  { from_date: '2026-12-20', to_date: '2026-12-20', starting_equity: 0 },
];
for (const tc of badCases) {
  const { payload, error } = buildBacktestPayload(tc);
  assert.equal(payload, null, `expected rejection for ${JSON.stringify(tc)}`);
  assert.ok(error && error.length > 0);
}

// 3. normalizeEquityPoints sorts and deduplicates strictly ascending Unix seconds
{
  assert.deepEqual(normalizeEquityPoints([]), []);
  assert.deepEqual(normalizeEquityPoints(null), []);
  const pts = normalizeEquityPoints([
    { time: '2026-12-22T15:00:00Z', equity: 10020 },
    { time: '2026-12-22T14:55:00Z', equity: 10005 },
    { time: '2026-12-22T15:00:00Z', equity: 10035 }, // duplicate timestamp keeps latest
    { time: 'invalid', equity: 9999 },
    { time: '2026-12-22T15:05:00Z', equity: Number.NaN },
  ]);
  assert.equal(pts.length, 2);
  assert.ok(pts[0].time < pts[1].time);
  assert.equal(pts[0].value, 10005);
  assert.equal(pts[1].value, 10035);
}

// 4. computeRunComparison handles valid & missing summaries without NaN
{
  assert.equal(computeRunComparison(null, {}), null);
  const cmp = computeRunComparison(
    { run_id: 'r1', summary: { net_pnl: 10.5, gross_pnl: 15, est_fees: 4.5, win_rate_pct: 50, max_drawdown_usd: 5, executed_trades: 2 } },
    { run_id: 'r2', summary: { net_pnl: 25.0, gross_pnl: 30, est_fees: 5.0, win_rate_pct: 75, max_drawdown_usd: 2, executed_trades: 4 } }
  );
  assert.equal(cmp.net_pnl.delta, 14.5);
  assert.equal(cmp.max_drawdown_usd.delta, -3);
  assert.equal(cmp.executed_trades.delta, 2);

  const cmpPartial = computeRunComparison({ run_id: 'a', summary: {} }, { run_id: 'b', summary: {} });
  assert.equal(cmpPartial.net_pnl.delta, 0);
}

// 5. Formatters
assert.equal(formatCurrency(12.5, { signed: true }), '+$12.50');
assert.equal(formatCurrency(-3.1), '-$3.10');
assert.equal(formatCurrency(null), '—');
assert.equal(formatPercent(null), '—');
assert.equal(formatProfitFactor(null), '—');
assert.equal(formatProfitFactor(1.456), '1.46');

// 6. resolveSystemStrategyDefaults BVA (no ?? short-circuit on 0 / "" / NaN)
{
  const defFallback = resolveSystemStrategyDefaults({});
  assert.equal(defFallback.active_mode, 'DAY');
  assert.equal(defFallback.interval, '15m');
  assert.equal(defFallback.min_rvol, '');
  assert.equal(defFallback.sl_pct, '0.04');
  assert.equal(defFallback.tp_pct, '0.08');
  assert.equal(defFallback.equity_source, 'fallback');
  assert.equal(defFallback.starting_equity, '10000.00');

  const defZeroSkip = resolveSystemStrategyDefaults({
    statusData: { trading_mode: 'SWING', bridge: { total_equity: 0, day_mode_max_sl_pct: 3, account_info: { total_equity: '' } } },
    screenerConfig: { min_rvol: 1.5 },
    portfolioData: { summary: { net_asset_value: 1482.75 } },
  });
  assert.equal(defZeroSkip.active_mode, 'SWING');
  assert.equal(defZeroSkip.trading_mode, 'SWING');
  assert.equal(defZeroSkip.interval, 'day');
  assert.equal(defZeroSkip.min_rvol, '1.5');
  assert.equal(defZeroSkip.sl_pct, '0.03');
  assert.equal(defZeroSkip.tp_pct, '0.06');
  assert.equal(defZeroSkip.source, 'orders');
  assert.equal(defZeroSkip.equity_source, 'live');
  assert.equal(defZeroSkip.starting_equity, '1482.75');

  const defNeg = resolveSystemStrategyDefaults({
    statusData: { trading_mode: '   ', bridge: { total_equity: -50, day_mode_max_sl_pct: 25 } },
    screenerConfig: { trading_mode: 'SWING', min_rvol: -1 },
    portfolioData: { summary: { net_asset_value: NaN } },
  });
  assert.equal(defNeg.active_mode, 'SWING');
  assert.equal(defNeg.interval, 'day');
  assert.equal(defNeg.min_rvol, '');
  assert.equal(defNeg.sl_pct, '0.04');
  assert.equal(defNeg.tp_pct, '0.08');
  assert.equal(defNeg.equity_source, 'fallback');
  assert.equal(defNeg.starting_equity, '10000.00');

  const upperSl = resolveSystemStrategyDefaults({ statusData: { bridge: { day_mode_max_sl_pct: 20 } } });
  assert.equal(upperSl.sl_pct, '0.2');
  assert.equal(upperSl.tp_pct, '0.4');

  for (const badSl of [0, -2, 25, Number.NaN, true, null, '']) {
    const r = resolveSystemStrategyDefaults({ statusData: { bridge: { day_mode_max_sl_pct: badSl } } });
    assert.equal(r.sl_pct, '0.04');
    assert.equal(r.tp_pct, '0.08');
  }
  for (const badRvol of [0, -0.5, Number.NaN, true, null, '']) {
    const r = resolveSystemStrategyDefaults({ screenerConfig: { min_rvol: badRvol } });
    assert.equal(r.min_rvol, '');
  }

  assert.equal(hasStrategyOverrides(defZeroSkip, defZeroSkip), false);
  assert.equal(hasStrategyOverrides({ ...defZeroSkip, starting_equity: '1482.750' }, defZeroSkip), false);
  assert.equal(hasStrategyOverrides({ ...defZeroSkip, source: 'candidates' }, defZeroSkip), true);
  assert.equal(hasStrategyOverrides({ ...defZeroSkip, trading_mode: 'ALL' }, defZeroSkip), true);
  assert.equal(hasStrategyOverrides({ ...defZeroSkip, interval: '5m' }, defZeroSkip), true);
  assert.equal(hasStrategyOverrides({ ...defZeroSkip, sl_pct: '0.05' }, defZeroSkip), true);
  assert.equal(hasStrategyOverrides({ ...defZeroSkip, tp_pct: '0.09' }, defZeroSkip), true);
  assert.equal(hasStrategyOverrides({ ...defZeroSkip, min_rvol: '2.0' }, defZeroSkip), true);
}

// 7. Full System mode payload & validation
{
  const { payload, error } = buildBacktestPayload({
    engine_mode: 'full_system',
    data_provider: 'moomoo_subscribed',
    decision_engine: 'llm',
    include_news: true,
    symbols: 'nvda, msft, NVDA, aapl',
    from_date: '2026-12-20',
    to_date: '2026-12-24',
    source: 'orders',
    trading_mode: 'DAY',
    interval: '5m',
    sl_pct: '0.02',
    tp_pct: '0.04',
    slippage_bps: '0',
    default_quantity: '10',
    starting_equity: '1000',
    max_new_fetches: '20',
  });
  assert.equal(error, null);
  assert.equal(payload.engine_mode, 'full_system');
  assert.equal(payload.data_provider, 'moomoo_subscribed');
  assert.equal(payload.decision_engine, 'llm');
  assert.equal(payload.include_news, true);
  assert.deepEqual(payload.symbols, ['NVDA', 'MSFT', 'AAPL']);

  const badEngine = buildBacktestPayload({
    engine_mode: 'invalid',
    from_date: '2026-12-20',
    to_date: '2026-12-24',
    sl_pct: '0.02',
    tp_pct: '0.04',
  });
  assert.equal(badEngine.payload, null);
  const tooMany = buildBacktestPayload({
    engine_mode: 'full_system',
    symbols: Array.from({ length: 21 }, (_, i) => `S${i}`).join(','),
    from_date: '2026-12-20',
    to_date: '2026-12-24',
    sl_pct: '0.02',
    tp_pct: '0.04',
  });
  assert.equal(tooMany.payload, null);
}

// 8. K-line fetch policy payload BVA
{
  const yahooForced = buildBacktestPayload({
    engine_mode: 'full_system',
    data_provider: 'yahoo',
    allow_fetch: false,
    from_date: '2026-12-20',
    to_date: '2026-12-24',
    sl_pct: '0.02',
    tp_pct: '0.04',
  });
  assert.equal(yahooForced.error, null);
  assert.equal(yahooForced.payload.allow_fetch, true);

  const moomooOff = buildBacktestPayload({
    engine_mode: 'full_system',
    data_provider: 'moomoo_subscribed',
    allow_fetch: false,
    from_date: '2026-12-20',
    to_date: '2026-12-24',
    sl_pct: '0.02',
    tp_pct: '0.04',
  });
  assert.equal(moomooOff.error, null);
  assert.equal(moomooOff.payload.allow_fetch, false);

  const moomooOn = buildBacktestPayload({
    engine_mode: 'full_system',
    data_provider: 'moomoo_subscribed',
    allow_fetch: true,
    from_date: '2026-12-20',
    to_date: '2026-12-24',
    sl_pct: '0.02',
    tp_pct: '0.04',
  });
  assert.equal(moomooOn.error, null);
  assert.equal(moomooOn.payload.allow_fetch, true);
}

console.log('test_backtest_ui_bva.mjs: ALL PASSED');
