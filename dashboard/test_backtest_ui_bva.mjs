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
  isRunActive,
  dedupeRunsById,
  summarizeRuns,
  filterAndSortRuns,
  computeRunDuration,
  formatRelativeTime,
  getBulkSelectionSummary,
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
    starting_equity: '10000',
    allow_fetch: false,
    max_new_fetches: '20',
  });
  assert.equal(error, null);
  assert.equal(payload.from_date, '2026-12-20');
  assert.equal('default_quantity' in payload, false);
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
  { from_date: '2026-12-20', to_date: '2026-12-20', max_new_fetches: -1 },
  { from_date: '2026-12-20', to_date: '2026-12-20', max_new_fetches: true },
  { from_date: '2026-12-20', to_date: '2026-12-20', max_new_fetches: 2.5 },
  { from_date: '2026-12-20', to_date: '2026-12-20', sl_pct: '0.02', tp_pct: '0.04', starting_equity: 0 },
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
  assert.equal(defFallback.interval, '');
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
  for (const badRvol of [-0.5, Number.NaN, true, null, '']) {
    const r = resolveSystemStrategyDefaults({ screenerConfig: { min_rvol: badRvol } });
    assert.equal(r.min_rvol, '');
  }
  assert.equal(resolveSystemStrategyDefaults({ screenerConfig: { min_rvol: 0 } }).min_rvol, '0');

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
  const yahooRejected = buildBacktestPayload({
    engine_mode: 'full_system',
    data_provider: 'yahoo',
    allow_fetch: false,
    from_date: '2026-12-20',
    to_date: '2026-12-24',
    sl_pct: '0.02',
    tp_pct: '0.04',
  });
  assert.equal(yahooRejected.payload, null);
  assert.match(yahooRejected.error, /moomoo_subscribed/);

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

// 9. Run History helpers BVA & branch coverage
{
  // Empty / malformed safety
  assert.deepEqual(summarizeRuns(null), { total: 0, completed: 0, active: 0, failed: 0, cancelled: 0, profitable: 0, bestNetPnl: null });
  assert.deepEqual(filterAndSortRuns(undefined, { status: 'COMPLETED' }), []);
  assert.deepEqual(dedupeRunsById([{ run_id: 'r1' }, null], [{ run_id: 'r1' }, { run_id: 'r2' }, { run_id: '' }]), [{ run_id: 'r1' }, { run_id: 'r2' }]);
  assert.equal(isRunActive('PENDING'), true);
  assert.equal(isRunActive('running'), true);
  assert.equal(isRunActive('COMPLETED'), false);
  assert.equal(isRunActive('FAILED'), false);

  const sampleRuns = [
    {
      run_id: 'bt_001',
      status: 'COMPLETED',
      created_at: '2026-12-27T08:00:00Z',
      started_at: '2026-12-27T08:00:01Z',
      finished_at: '2026-12-27T08:02:15Z',
      params: { engine_mode: 'full_system', data_provider: 'moomoo_subscribed', decision_engine: 'llm', from_date: '2026-12-20', to_date: '2026-12-24', symbols: ['AAPL', 'NVDA'] },
      summary: { executed_trades: 5, win_rate_pct: 60, net_pnl: 120.5 },
    },
    {
      run_id: 'bt_002',
      status: 'RUNNING',
      created_at: '2026-12-27T08:10:00Z',
      params: { engine_mode: 'replay', source: 'orders', trading_mode: 'DAY', from_date: '2026-12-21', to_date: '2026-12-25' },
      summary: null,
    },
    {
      run_id: 'bt_003',
      status: 'FAILED',
      created_at: '2026-12-27T07:50:00Z',
      params: { engine_mode: 'replay', source: 'candidates', trading_mode: 'SWING', from_date: '2026-12-10', to_date: '2026-12-15' },
      summary: null,
    },
    {
      run_id: 'bt_004',
      status: 'COMPLETED',
      created_at: '2026-12-27T08:05:00Z',
      params: { engine_mode: 'full_system', data_provider: 'yahoo', decision_engine: 'rule_based', from_date: '2026-12-18', to_date: '2026-12-22' },
      summary: { executed_trades: 2, win_rate_pct: Number.NaN, net_pnl: -30.25 },
    },
    {
      run_id: 'bt_005',
      status: 'PENDING',
      created_at: '2026-12-27T08:12:00Z',
      params: { engine_mode: 'replay' },
      summary: null,
    },
  ];

  // summarizeRuns
  const sum = summarizeRuns(sampleRuns);
  assert.deepEqual(sum, { total: 5, completed: 2, active: 2, failed: 1, cancelled: 0, profitable: 1, bestNetPnl: 120.5 });

  // status filter (ACTIVE includes PENDING + RUNNING)
  assert.deepEqual(filterAndSortRuns(sampleRuns, { status: 'ACTIVE' }).map((r) => r.run_id), ['bt_005', 'bt_002']);
  assert.deepEqual(filterAndSortRuns(sampleRuns, { status: 'FAILED' }).map((r) => r.run_id), ['bt_003']);

  // mode filter + search (symbols, provider, case-insensitive)
  assert.deepEqual(filterAndSortRuns(sampleRuns, { engineMode: 'full_system' }).map((r) => r.run_id), ['bt_004', 'bt_001']);
  assert.deepEqual(filterAndSortRuns(sampleRuns, { search: 'nvda' }).map((r) => r.run_id), ['bt_001']);
  assert.deepEqual(filterAndSortRuns(sampleRuns, { search: 'moomoo' }).map((r) => r.run_id), ['bt_001']);
  assert.deepEqual(filterAndSortRuns(sampleRuns, { search: 'yahoo' }).map((r) => r.run_id), ['bt_004']);
  assert.deepEqual(filterAndSortRuns(sampleRuns, { search: 'rule' }).map((r) => r.run_id), ['bt_004']);
  assert.deepEqual(filterAndSortRuns(sampleRuns, { search: 'no-match-xyz' }), []);

  // sort with null/NaN pushed last
  assert.deepEqual(filterAndSortRuns(sampleRuns, { sortBy: 'pnl_desc' }).slice(0, 2).map((r) => r.run_id), ['bt_001', 'bt_004']);
  assert.deepEqual(filterAndSortRuns(sampleRuns, { sortBy: 'pnl_asc' }).slice(0, 2).map((r) => r.run_id), ['bt_004', 'bt_001']);
  assert.deepEqual(filterAndSortRuns(sampleRuns, { sortBy: 'trades_desc' }).slice(0, 2).map((r) => r.run_id), ['bt_001', 'bt_004']);
  assert.equal(filterAndSortRuns(sampleRuns, { sortBy: 'win_rate_desc' })[0].run_id, 'bt_001');
  assert.equal(filterAndSortRuns(sampleRuns, { sortBy: 'oldest' })[0].run_id, 'bt_003');

  // computeRunDuration BVA
  assert.equal(computeRunDuration(null, '2026-12-27T08:02:15Z'), '—');
  assert.equal(computeRunDuration('invalid', '2026-12-27T08:02:15Z'), '—');
  assert.equal(computeRunDuration('2026-12-27T08:02:15Z', '2026-12-27T08:00:00Z'), '—');
  assert.equal(computeRunDuration('2026-12-27T08:00:00Z', '2026-12-27T08:00:45Z'), '45s');
  assert.equal(computeRunDuration('2026-12-27T08:00:00Z', '2026-12-27T08:02:05Z'), '2m 05s');
  assert.equal(computeRunDuration('2026-12-27T08:00:00Z', '2026-12-27T09:05:00Z'), '1h 05m');

  // formatRelativeTime BVA (including future clock skew)
  const nowMs = Date.parse('2026-12-27T08:15:00Z');
  assert.equal(formatRelativeTime(null, nowMs), '—');
  assert.equal(formatRelativeTime('invalid', nowMs), '—');
  assert.equal(formatRelativeTime('2026-12-27T08:20:00Z', nowMs), 'just now');
  assert.equal(formatRelativeTime('2026-12-27T08:14:30Z', nowMs), '30s ago');
  assert.equal(formatRelativeTime('2026-12-27T08:05:00Z', nowMs), '10m ago');
  assert.equal(formatRelativeTime('2026-12-27T05:15:00Z', nowMs), '3h ago');
  assert.equal(formatRelativeTime('2026-12-25T08:15:00Z', nowMs), '2d ago');
  assert.equal(formatRelativeTime('2026-10-01T08:15:00Z', nowMs), '2026-10-01');

  // getBulkSelectionSummary BVA (mixed statuses + stale IDs)
  assert.equal(getBulkSelectionSummary(sampleRuns, []).canCompare, false);
  const twoCompleted = getBulkSelectionSummary(sampleRuns, ['bt_001', 'bt_004', 'stale_id']);
  assert.equal(twoCompleted.selectedCount, 2);
  assert.equal(twoCompleted.canCompare, true);
  assert.equal(twoCompleted.canDelete, true);
  assert.deepEqual(twoCompleted.activeIds, []);

  const threeMixed = getBulkSelectionSummary(sampleRuns, ['bt_001', 'bt_004', 'bt_002']);
  assert.equal(threeMixed.selectedCount, 3);
  assert.equal(threeMixed.canCompare, false);
  assert.deepEqual(threeMixed.deletableIds, ['bt_001', 'bt_004']);
  assert.deepEqual(threeMixed.activeIds, ['bt_002']);

  const onlyActive = getBulkSelectionSummary(sampleRuns, ['bt_002', 'bt_005']);
  assert.equal(onlyActive.canCompare, false);
  assert.equal(onlyActive.canDelete, false);
  assert.equal(onlyActive.activeIds.length, 2);
}

// 9. Live settings & Active Setup defaults, BVA validation, and override detection
{
  const defaults = resolveSystemStrategyDefaults({
    statusData: {
      trading_mode: 'DAY',
      bridge: { total_equity: 1001433.78, day_mode_max_sl_pct: 4.0 },
    },
    screenerConfig: {
      min_rvol: 0.5,
      scan_interval_seconds: 600,
      mode_exit_enforcement_enabled: true,
      allow_scale_in: false,
      max_buying_power: 250000,
    },
  });
  assert.equal(defaults.mode_exit_enforcement_enabled, true);
  assert.equal(defaults.allow_scale_in, false);
  assert.equal(defaults.max_buying_power, '250000');
  assert.equal(defaults.scan_interval_seconds, '600');
  assert.equal(defaults.starting_equity, '1001433.78');
  assert.equal(defaults.sl_pct, '0.04');
  assert.equal(defaults.tp_pct, '0.08');
  assert.equal(defaults.min_rvol, '0.5');

  // Missing screener config falls back safely matching live defaults ($100,000 cap)
  const fallback = resolveSystemStrategyDefaults({});
  assert.equal(fallback.mode_exit_enforcement_enabled, false);
  assert.equal(fallback.allow_scale_in, true);
  assert.equal(fallback.max_buying_power, '100000');
  assert.equal(fallback.scan_interval_seconds, '300');

  // Strict bool coercion for SQLite ints & strings
  const coerced = resolveSystemStrategyDefaults({
    screenerConfig: { mode_exit_enforcement_enabled: 'false', allow_scale_in: 0 },
  });
  assert.equal(coerced.mode_exit_enforcement_enabled, false);
  assert.equal(coerced.allow_scale_in, false);

  // Override detection catches each new setting individually
  assert.equal(hasStrategyOverrides({ ...defaults }, defaults), false);
  assert.equal(hasStrategyOverrides({ ...defaults, mode_exit_enforcement_enabled: false }, defaults), true);
  assert.equal(hasStrategyOverrides({ ...defaults, allow_scale_in: true }, defaults), true);
  assert.equal(hasStrategyOverrides({ ...defaults, max_buying_power: '50000' }, defaults), true);
  assert.equal(hasStrategyOverrides({ ...defaults, scan_interval_seconds: '300' }, defaults), true);
  assert.equal(hasStrategyOverrides({ ...defaults, max_buying_power: '250000.00' }, defaults), false);

  // Payload validation for new fields
  const valid = buildBacktestPayload({
    from_date: '2026-12-20',
    to_date: '2026-12-24',
    trading_mode: 'DAY',
    interval: '15m',
    sl_pct: '0.04',
    tp_pct: '0.08',
    mode_exit_enforcement_enabled: true,
    allow_scale_in: false,
    max_buying_power: '50000',
    scan_interval_seconds: '600',
  });
  assert.equal(valid.error, null);
  assert.equal(valid.payload.mode_exit_enforcement_enabled, true);
  assert.equal(valid.payload.allow_scale_in, false);
  assert.equal(valid.payload.max_buying_power, 50000);
  assert.equal(valid.payload.scan_interval_seconds, 600);

  const badNewFields = [
    { from_date: '2026-12-20', to_date: '2026-12-20', sl_pct: '0.04', tp_pct: '0.08', max_buying_power: '49.99' },
    { from_date: '2026-12-20', to_date: '2026-12-20', sl_pct: '0.04', tp_pct: '0.08', max_buying_power: '100000001' },
    { from_date: '2026-12-20', to_date: '2026-12-20', sl_pct: '0.04', tp_pct: '0.08', max_buying_power: true },
    { from_date: '2026-12-20', to_date: '2026-12-20', sl_pct: '0.04', tp_pct: '0.08', scan_interval_seconds: '59' },
    { from_date: '2026-12-20', to_date: '2026-12-20', sl_pct: '0.04', tp_pct: '0.08', scan_interval_seconds: '3601' },
    { from_date: '2026-12-20', to_date: '2026-12-20', sl_pct: '0.04', tp_pct: '0.08', scan_interval_seconds: '120.5' },
    { from_date: '2026-12-20', to_date: '2026-12-20', sl_pct: '0.04', tp_pct: '0.08', scan_interval_seconds: false },
    { from_date: '2026-12-20', to_date: '2026-12-20', sl_pct: '0.04', tp_pct: '0.08', mode_exit_enforcement_enabled: 'yes' },
    { from_date: '2026-12-20', to_date: '2026-12-20', sl_pct: '0.04', tp_pct: '0.08', allow_scale_in: 1 },
  ];
  for (const tc of badNewFields) {
    const res = buildBacktestPayload(tc);
    assert.equal(res.payload, null, `expected rejection for ${JSON.stringify(tc)}`);
    assert.ok(res.error && res.error.length > 0);
  }
}

// 11. Live-parity screener overrides & unlimited max_new_fetches BVA
{
  const liveParity = resolveSystemStrategyDefaults({
    screenerConfig: {
      min_price: 2.0, // clamped to Rule 4 $5.00 floor
      min_volume: 250000,
      max_rvol: 15.5,
      max_candidates_per_lane: 10,
    },
  });
  assert.equal(liveParity.min_price, '5');
  assert.equal(liveParity.min_volume, '250000');
  assert.equal(liveParity.max_rvol, '15.5');
  assert.equal(liveParity.max_candidates_per_lane, '10');
  assert.equal(hasStrategyOverrides({ ...liveParity }, liveParity), false);
  assert.equal(hasStrategyOverrides({ ...liveParity, max_candidates_per_lane: '7' }, liveParity), true);
  assert.equal(hasStrategyOverrides({ ...liveParity, min_price: '12.5' }, liveParity), true);
  assert.equal(hasStrategyOverrides({ ...liveParity, min_volume: '500000' }, liveParity), true);
  assert.equal(hasStrategyOverrides({ ...liveParity, max_rvol: '20' }, liveParity), true);

  const okUnlimited = buildBacktestPayload({
    from_date: '2026-12-20',
    to_date: '2026-12-24',
    sl_pct: '0.04',
    tp_pct: '0.08',
    min_rvol: '0.5',
    max_rvol: '15.5',
    min_price: '5',
    min_volume: '50000',
    max_candidates_per_lane: '20',
    max_new_fetches: '',
  });
  assert.equal(okUnlimited.error, null);
  assert.equal(okUnlimited.payload.max_new_fetches, null);
  assert.equal(okUnlimited.payload.max_candidates_per_lane, 20);
  assert.equal(okUnlimited.payload.min_price, 5);
  assert.equal(okUnlimited.payload.min_volume, 50000);
  assert.equal(okUnlimited.payload.max_rvol, 15.5);

  const okWhitespace = buildBacktestPayload({
    from_date: '2026-12-20',
    to_date: '2026-12-24',
    sl_pct: '0.04',
    tp_pct: '0.08',
    min_rvol: '   ',
    max_rvol: '   ',
    min_price: '   ',
    min_volume: '   ',
    max_candidates_per_lane: '   ',
    max_new_fetches: '   ',
  });
  assert.equal(okWhitespace.error, null);
  assert.equal(okWhitespace.payload.min_rvol, null);
  assert.equal(okWhitespace.payload.max_rvol, null);
  assert.equal(okWhitespace.payload.min_price, null);
  assert.equal(okWhitespace.payload.min_volume, null);
  assert.equal(okWhitespace.payload.max_candidates_per_lane, null);
  assert.equal(okWhitespace.payload.max_new_fetches, null);

  const badScreener = [
    { from_date: '2026-12-20', to_date: '2026-12-20', sl_pct: '0.04', tp_pct: '0.08', max_candidates_per_lane: '0' },
    { from_date: '2026-12-20', to_date: '2026-12-20', sl_pct: '0.04', tp_pct: '0.08', max_candidates_per_lane: '21' },
    { from_date: '2026-12-20', to_date: '2026-12-20', sl_pct: '0.04', tp_pct: '0.08', max_candidates_per_lane: '5.5' },
    { from_date: '2026-12-20', to_date: '2026-12-20', sl_pct: '0.04', tp_pct: '0.08', max_candidates_per_lane: true },
    { from_date: '2026-12-20', to_date: '2026-12-20', sl_pct: '0.04', tp_pct: '0.08', min_price: '4.99' },
    { from_date: '2026-12-20', to_date: '2026-12-20', sl_pct: '0.04', tp_pct: '0.08', min_price: '10001' },
    { from_date: '2026-12-20', to_date: '2026-12-20', sl_pct: '0.04', tp_pct: '0.08', min_volume: '49999' },
    { from_date: '2026-12-20', to_date: '2026-12-20', sl_pct: '0.04', tp_pct: '0.08', min_volume: '1000000001' },
    { from_date: '2026-12-20', to_date: '2026-12-20', sl_pct: '0.04', tp_pct: '0.08', min_rvol: '5', max_rvol: '4' },
    { from_date: '2026-12-20', to_date: '2026-12-20', sl_pct: '0.04', tp_pct: '0.08', max_rvol: '0.05' },
    { from_date: '2026-12-20', to_date: '2026-12-20', sl_pct: '0.04', tp_pct: '0.08', max_rvol: '101' },
  ];
  for (const tc of badScreener) {
    const res = buildBacktestPayload(tc);
    assert.equal(res.payload, null, `expected rejection for ${JSON.stringify(tc)}`);
    assert.ok(res.error && res.error.length > 0);
  }
}

// 10. CANCELLED status summary count, filter, and bulk-delete eligibility
{
  const runs = [
    { run_id: 'bt_c1', status: 'CANCELLED', created_at: '2026-12-29T10:00:00Z', params: { engine_mode: 'full_system' } },
    { run_id: 'bt_c2', status: 'RUNNING', created_at: '2026-12-29T10:01:00Z', params: { engine_mode: 'full_system' } },
    { run_id: 'bt_c3', status: 'COMPLETED', created_at: '2026-12-29T09:00:00Z', summary: { net_pnl: 50 }, params: { engine_mode: 'full_system' } },
  ];
  const sum = summarizeRuns(runs);
  assert.equal(sum.cancelled, 1);
  assert.equal(sum.active, 1);
  assert.equal(sum.completed, 1);
  assert.deepEqual(filterAndSortRuns(runs, { status: 'CANCELLED' }).map((r) => r.run_id), ['bt_c1']);
  assert.equal(isRunActive('CANCELLED'), false);
  const sel = getBulkSelectionSummary(runs, ['bt_c1']);
  assert.equal(sel.canDelete, true);
  assert.equal(sel.canCompare, false);
}

// 11. Default include_news = true and past-only NY date validation (BVA & DST)
{
  const { maxPastTradeDate, nyTodayStr, shiftIsoDateDays } = await import('./src/utils/backtestHelpers.js');
  const fixedNow = new Date('2026-12-30T15:00:00Z'); // 10:00 NY on 2026-12-30
  assert.equal(nyTodayStr(fixedNow), '2026-12-30');
  assert.equal(maxPastTradeDate(fixedNow), '2026-12-29');

  // DST spring-forward boundary in NY (2026-03-08 06:00Z = 01:00 EST -> 2026-03-09 06:00Z = 02:00 EDT)
  assert.equal(maxPastTradeDate(new Date('2026-03-09T06:00:00Z')), '2026-03-08');
  assert.equal(shiftIsoDateDays('2026-03-08', -7), '2026-03-01');
  // DST fall-back boundary in NY (2026-11-02 06:00Z = 01:00 EST)
  assert.equal(maxPastTradeDate(new Date('2026-11-02T06:00:00Z')), '2026-11-01');
  assert.equal(shiftIsoDateDays('2026-11-01', -7), '2026-10-25');

  const baseForm = {
    from_date: '2026-12-22',
    to_date: '2026-12-29', // exact yesterday NY -> allowed
    sl_pct: '0.02',
    tp_pct: '0.04',
  };
  const omittedNews = buildBacktestPayload(baseForm, { now: fixedNow });
  assert.equal(omittedNews.error, null);
  assert.equal(omittedNews.payload.include_news, true);

  const nullNews = buildBacktestPayload({ ...baseForm, include_news: null }, { now: fixedNow });
  assert.equal(nullNews.error, null);
  assert.equal(nullNews.payload.include_news, true);

  const explicitFalse = buildBacktestPayload({ ...baseForm, include_news: false }, { now: fixedNow });
  assert.equal(explicitFalse.error, null);
  assert.equal(explicitFalse.payload.include_news, false);

  const explicitTrue = buildBacktestPayload({ ...baseForm, include_news: true }, { now: fixedNow });
  assert.equal(explicitTrue.error, null);
  assert.equal(explicitTrue.payload.include_news, true);

  // Today NY (before 16:00 ET) and future NY must be rejected
  for (const badDates of [
    { from_date: '2026-12-22', to_date: '2026-12-30' },
    { from_date: '2026-12-30', to_date: '2026-12-30' },
    { from_date: '2026-12-22', to_date: '2026-12-31' },
    { from_date: '2026-12-31', to_date: '2027-01-02' },
  ]) {
    const res = buildBacktestPayload({ ...baseForm, ...badDates }, { now: fixedNow });
    assert.equal(res.payload, null, `expected rejection for ${JSON.stringify(badDates)}`);
    assert.match(res.error, /completed NY trading dates/i);
  }

  // entry_start / entry_cutoff payload BVA & override detection
  const validWin = buildBacktestPayload(
    { ...baseForm, trading_mode: 'DAY', entry_start: '10:00', entry_cutoff: '14:00:00' },
    { now: fixedNow }
  );
  assert.equal(validWin.error, null);
  assert.equal(validWin.payload.entry_start, '10:00:00');
  assert.equal(validWin.payload.entry_cutoff, '14:00:00');

  const blankWin = buildBacktestPayload(
    { ...baseForm, trading_mode: 'DAY', entry_start: '', entry_cutoff: '' },
    { now: fixedNow }
  );
  assert.equal(blankWin.error, null);
  assert.equal(blankWin.payload.entry_start, null);
  assert.equal(blankWin.payload.entry_cutoff, null);

  for (const badWin of [
    { entry_start: '14:45:00', entry_cutoff: '14:45:00' },
    { entry_start: '15:00:00', entry_cutoff: '12:00:00' },
    { entry_start: '09:29:59', entry_cutoff: '14:45:00' },
    { entry_start: '09:45:00', entry_cutoff: '15:55:00' },
    { entry_start: 'bad', entry_cutoff: '14:45:00' },
  ]) {
    const res = buildBacktestPayload({ ...baseForm, trading_mode: 'DAY', ...badWin }, { now: fixedNow });
    assert.equal(res.payload, null, `expected rejection for ${JSON.stringify(badWin)}`);
  }

  const dayDefaults = resolveSystemStrategyDefaults({
    screenerConfig: { trading_mode: 'DAY', entry_start: '10:15:00', entry_cutoff: '13:30:00' },
  });
  assert.equal(dayDefaults.entry_start, '10:15:00');
  assert.equal(dayDefaults.entry_cutoff, '13:30:00');
  assert.equal(hasStrategyOverrides({ ...dayDefaults }, dayDefaults), false);
  assert.equal(hasStrategyOverrides({ ...dayDefaults, entry_start: '10:15' }, dayDefaults), false);
  assert.equal(hasStrategyOverrides({ ...dayDefaults, entry_start: '10:30:00' }, dayDefaults), true);
  // DAY entry_start === eod_cutoff with blank entry_cutoff must fail client-side
  const eqEod = buildBacktestPayload(
    { ...baseForm, trading_mode: 'DAY', entry_start: '15:50:00', entry_cutoff: '', eod_cutoff: '15:50' },
    { now: fixedNow }
  );
  assert.equal(eqEod.payload, null);

  const swingDefaults = resolveSystemStrategyDefaults({
    screenerConfig: { trading_mode: 'SWING', entry_start: '10:15:00', entry_cutoff: '13:30:00' },
  });
  assert.equal(swingDefaults.entry_start, '');
  assert.equal(swingDefaults.entry_cutoff, '');

  // RTH close cutoff (16:00 ET) BVA across EST, EDT, midnight wrap, and screenshot case
  assert.equal(maxPastTradeDate(new Date('2026-12-31T20:59:59Z')), '2026-12-30'); // 15:59:59 EST
  assert.equal(maxPastTradeDate(new Date('2026-12-31T21:00:00Z')), '2026-12-31'); // 16:00:00 EST
  assert.equal(maxPastTradeDate(new Date('2026-12-31T23:40:19Z')), '2026-12-31'); // 18:40:19 EST (screenshot case)
  assert.equal(maxPastTradeDate(new Date('2027-01-01T04:59:59Z')), '2026-12-31'); // 23:59:59 EST
  assert.equal(maxPastTradeDate(new Date('2027-01-01T05:00:00Z')), '2026-12-31'); // 00:00:00 EST on Jan 1
  assert.equal(maxPastTradeDate(new Date('2026-07-15T19:59:59Z')), '2026-07-14'); // 15:59:59 EDT
  assert.equal(maxPastTradeDate(new Date('2026-07-15T20:00:00Z')), '2026-07-15'); // 16:00:00 EDT

  const shotNow = new Date('2026-12-31T23:40:19Z'); // 2027-01-01 07:40:19 MYT / 2026-12-31 18:40:19 EST
  const shotOk = buildBacktestPayload({ ...baseForm, from_date: '2026-12-24', to_date: '2026-12-31' }, { now: shotNow });
  assert.equal(shotOk.error, null);
  assert.equal(shotOk.payload.to_date, '2026-12-31');
  const shotBad = buildBacktestPayload({ ...baseForm, from_date: '2026-12-24', to_date: '2027-01-01' }, { now: shotNow });
  assert.equal(shotBad.payload, null);
  assert.match(shotBad.error, /completed NY trading dates/i);
}

console.log('test_backtest_ui_bva.mjs: ALL PASSED');
