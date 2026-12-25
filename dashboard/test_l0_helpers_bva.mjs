import assert from 'node:assert/strict';
import {
  toFiniteNumber,
  isNear52WeekHigh,
  formatAdv,
  formatMarketStatusLabel,
  formatExchangeLabel,
  filterWatchlistItems,
  sortWatchlistItems,
  normalizeDroppedReasons,
} from './src/utils/l0Helpers.js';

let passed = 0;
function check(name, fn) {
  fn();
  passed += 1;
  console.log(`PASS: ${name}`);
}

// --- toFiniteNumber & isNear52WeekHigh regression ---
check('toFiniteNumber rejects null/undefined/empty/bool/NaN/Infinity', () => {
  assert.equal(toFiniteNumber(null), null);
  assert.equal(toFiniteNumber(undefined), null);
  assert.equal(toFiniteNumber(''), null);
  assert.equal(toFiniteNumber('   '), null);
  assert.equal(toFiniteNumber(true), null);
  assert.equal(toFiniteNumber(false), null);
  assert.equal(toFiniteNumber(NaN), null);
  assert.equal(toFiniteNumber(Infinity), null);
  assert.equal(toFiniteNumber('bad'), null);
  assert.equal(toFiniteNumber(0), 0);
  assert.equal(toFiniteNumber('12.5'), 12.5);
});

check('isNear52WeekHigh handles positive backend SetupMetrics and negative legacy values', () => {
  assert.equal(isNear52WeekHigh(1.8), true);
  assert.equal(isNear52WeekHigh(5.0), true);
  assert.equal(isNear52WeekHigh(5.1), false);
  assert.equal(isNear52WeekHigh(25.0), false);
  assert.equal(isNear52WeekHigh(-4.9), true);
  assert.equal(isNear52WeekHigh(-5.1), false);
  assert.equal(isNear52WeekHigh(null), false);
  assert.equal(isNear52WeekHigh(''), false);
  assert.equal(isNear52WeekHigh(NaN), false);
});

// --- formatAdv BVA & regression ---
check('formatAdv handles null/undefined/empty/bool/NaN/negative safely', () => {
  assert.equal(formatAdv(null), '-');
  assert.equal(formatAdv(undefined), '-');
  assert.equal(formatAdv(''), '-');
  assert.equal(formatAdv(true), '-');
  assert.equal(formatAdv(false), '-');
  assert.equal(formatAdv(NaN), '-');
  assert.equal(formatAdv(Infinity), '-');
  assert.equal(formatAdv(-500), '-');
});

check('formatAdv formats zero and small numbers without M suffix', () => {
  assert.equal(formatAdv(0), '0');
  assert.equal(formatAdv(999), '999');
  assert.equal(formatAdv(12.34), '12.3');
});

check('formatAdv regression: 5000 formats as 5.0K (not 5000.0M)', () => {
  assert.equal(formatAdv(5000), '5.0K');
  assert.notEqual(formatAdv(5000), '5000.0M');
  assert.equal(formatAdv(999999), '1.0M');
  assert.equal(formatAdv(25000000), '25.0M');
  assert.equal(formatAdv('1500000'), '1.5M');
});

// --- formatMarketStatusLabel BVA & regression ---
check('formatMarketStatusLabel distinguishes OPEN, PRE_POST, CLOSED, unknown', () => {
  assert.deepEqual(formatMarketStatusLabel('OPEN'), { raw: 'OPEN', label: 'Open', color: 'success' });
  assert.deepEqual(formatMarketStatusLabel('pre_post'), { raw: 'PRE_POST', label: 'Pre/Post', color: 'warning' });
  assert.notEqual(formatMarketStatusLabel('PRE_POST').label, 'Closed');
  assert.deepEqual(formatMarketStatusLabel('CLOSED'), { raw: 'CLOSED', label: 'Closed', color: 'secondary' });
  assert.deepEqual(formatMarketStatusLabel(''), { raw: 'UNKNOWN', label: 'Unknown', color: 'secondary' });
  assert.deepEqual(formatMarketStatusLabel('HALTED'), { raw: 'HALTED', label: 'Unknown', color: 'secondary' });
});

// --- formatExchangeLabel ---
check('formatExchangeLabel strips US_ prefix cleanly', () => {
  assert.equal(formatExchangeLabel('US_NASDAQ'), 'NASDAQ');
  assert.equal(formatExchangeLabel('us_nyse'), 'NYSE');
  assert.equal(formatExchangeLabel('AMEX'), 'AMEX');
  assert.equal(formatExchangeLabel(null), '');
});

// --- filterWatchlistItems ---
const sampleItems = [
  { symbol: 'US.NVDA', name: 'NVIDIA Corp', lane: 'MOMENTUM', exchange: 'US_NASDAQ', lane_score: 92.5, price: 140.2, change_pct: 3.1, adv_20: 45000000, rs_spy: 1.45, rvol_15m: 2.3, setup_metrics: { dist_to_52w_high_pct: 1.5 } },
  { symbol: 'US.AAPL', name: 'Apple Inc', lane: 'SETUP', exchange: 'US_NASDAQ', interest_zone: 'OB 220-225', lane_score: 78.0, price: 224.0, change_pct: -0.4, adv_20: 5000, rs_spy: 1.05, rvol_15m: 0.7, setup_metrics: { dist_to_52w_high_pct: 4.2 } },
  { symbol: 'US.JPM', name: 'JPMorgan Chase', lane: 'SETUP', exchange: 'US_NYSE', lane_score: null, price: 205.5, change_pct: 0.0, adv_20: null, rs_spy: 0.92, rvol_15m: NaN, setup_metrics: { dist_to_52w_high_pct: -25.0 } },
];

check('filterWatchlistItems filters by lane and expanded search fields', () => {
  assert.equal(filterWatchlistItems(sampleItems, 'ALL', '').length, 3);
  assert.equal(filterWatchlistItems(sampleItems, 'MOMENTUM', '').length, 1);
  assert.equal(filterWatchlistItems(sampleItems, 'SETUP', '   ').length, 2);
  assert.equal(filterWatchlistItems(sampleItems, 'ALL', 'nyse')[0].symbol, 'US.JPM');
  assert.equal(filterWatchlistItems(sampleItems, 'ALL', 'ob 220')[0].symbol, 'US.AAPL');
  assert.equal(filterWatchlistItems(sampleItems, 'MOMENTUM', 'apple').length, 0);
  assert.equal(filterWatchlistItems(null, 'ALL', '').length, 0);
});

// --- sortWatchlistItems ---
check('sortWatchlistItems sorts numeric asc/desc and pushes null/NaN last', () => {
  const byScoreDesc = sortWatchlistItems(sampleItems, 'lane_score', 'desc');
  assert.deepEqual(byScoreDesc.map((s) => s.symbol), ['US.NVDA', 'US.AAPL', 'US.JPM']);

  const byScoreAsc = sortWatchlistItems(sampleItems, 'lane_score', 'asc');
  assert.deepEqual(byScoreAsc.map((s) => s.symbol), ['US.AAPL', 'US.NVDA', 'US.JPM']);

  const byAdvDesc = sortWatchlistItems(sampleItems, 'adv_20', 'desc');
  assert.deepEqual(byAdvDesc.map((s) => s.symbol), ['US.NVDA', 'US.AAPL', 'US.JPM']);

  const byRvolAsc = sortWatchlistItems(sampleItems, 'rvol_15m', 'asc');
  assert.deepEqual(byRvolAsc.map((s) => s.symbol), ['US.AAPL', 'US.NVDA', 'US.JPM']);

  // dist_52w_high normalizes positive and legacy negative signs via Math.abs()
  const byDistAsc = sortWatchlistItems(sampleItems, 'dist_52w_high', 'asc');
  assert.deepEqual(byDistAsc.map((s) => s.symbol), ['US.NVDA', 'US.AAPL', 'US.JPM']);
});

check('sortWatchlistItems sorts string columns and preserves ties stably', () => {
  const bySymbolAsc = sortWatchlistItems(sampleItems, 'symbol', 'asc');
  assert.deepEqual(bySymbolAsc.map((s) => s.symbol), ['US.AAPL', 'US.JPM', 'US.NVDA']);

  const tied = [
    { symbol: 'US.B', lane_score: 80 },
    { symbol: 'US.A', lane_score: 80 },
  ];
  assert.deepEqual(sortWatchlistItems(tied, 'lane_score', 'desc').map((s) => s.symbol), ['US.B', 'US.A']);
});

// --- normalizeDroppedReasons ---
check('normalizeDroppedReasons handles empty, malformed, and missing numeric fields', () => {
  assert.deepEqual(normalizeDroppedReasons(null), []);
  assert.deepEqual(normalizeDroppedReasons([null, 'bad', { symbol: 'US.XYZ', stage: 'STAGE_0', reason: 'Price too low', actual_value: '2.5', threshold: 5 }]), [
    { symbol: 'US.XYZ', stage: 'STAGE_0', reason: 'Price too low', actual_value: 2.5, threshold: 5 },
  ]);
  assert.deepEqual(normalizeDroppedReasons([{ reason: 'Missing data', actual_value: true, threshold: '' }]), [
    { symbol: '-', stage: 'UNKNOWN', reason: 'Missing data', actual_value: null, threshold: null },
  ]);
});

console.log(`\nALL ${passed} L0 HELPER BVA/REGRESSION TESTS PASSED`);
