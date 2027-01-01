import assert from 'assert';
import {
  QUOTA_WARNING_THRESHOLD,
  QUOTA_CRITICAL_THRESHOLD,
  toFiniteNumber,
  getQuotaStatusMeta,
  isCounterExpired,
  computeQuotaSummary,
  filterAndSortCounters,
  formatQuotaDate,
  escapeCsvCell,
  buildQuotaCsv,
} from './src/utils/quotaHelpers.js';

let passed = 0;
let total = 0;

function check(desc, fn) {
  total += 1;
  try {
    fn();
    passed += 1;
    console.log(`  ✓ PASS [${total}]: ${desc}`);
  } catch (err) {
    console.error(`  ✗ FAIL [${total}]: ${desc} — ${err.message}`);
    process.exitCode = 1;
  }
}

console.log('=== Quota Helpers BVA & Branch Test Suite ===\n');

// 1. Threshold constants & toFiniteNumber
check('Threshold constants are 75 and 90', () => {
  assert.strictEqual(QUOTA_WARNING_THRESHOLD, 75);
  assert.strictEqual(QUOTA_CRITICAL_THRESHOLD, 90);
});

check('toFiniteNumber handles null, undefined, boolean, empty, NaN, Infinity, negative', () => {
  assert.strictEqual(toFiniteNumber(null), null);
  assert.strictEqual(toFiniteNumber(undefined), null);
  assert.strictEqual(toFiniteNumber(true), null);
  assert.strictEqual(toFiniteNumber(false), null);
  assert.strictEqual(toFiniteNumber(''), null);
  assert.strictEqual(toFiniteNumber('   '), null);
  assert.strictEqual(toFiniteNumber(NaN), null);
  assert.strictEqual(toFiniteNumber(Infinity), null);
  assert.strictEqual(toFiniteNumber(-Infinity), null);
  assert.strictEqual(toFiniteNumber(-5), -5);
  assert.strictEqual(toFiniteNumber('42.5'), 42.5);
  assert.strictEqual(toFiniteNumber(0), 0);
});

// 2. getQuotaStatusMeta BVA
check('getQuotaStatusMeta disconnected -> UNAVAILABLE', () => {
  const m = getQuotaStatusMeta(false, 10);
  assert.strictEqual(m.label, 'UNAVAILABLE');
  assert.strictEqual(m.tone, 'error');
});

check('getQuotaStatusMeta boundaries: 0%, 74.9%, 75%, 89.9%, 90%, 100%, null, NaN, -5%', () => {
  assert.strictEqual(getQuotaStatusMeta(true, 0).label, 'HEALTHY');
  assert.strictEqual(getQuotaStatusMeta(true, 74.9).label, 'HEALTHY');
  assert.strictEqual(getQuotaStatusMeta(true, 75).label, 'WARNING');
  assert.strictEqual(getQuotaStatusMeta(true, 89.9).label, 'WARNING');
  assert.strictEqual(getQuotaStatusMeta(true, 90).label, 'CRITICAL');
  assert.strictEqual(getQuotaStatusMeta(true, 100).label, 'CRITICAL');
  assert.strictEqual(getQuotaStatusMeta(true, null).label, 'HEALTHY');
  assert.strictEqual(getQuotaStatusMeta(true, NaN).label, 'HEALTHY');
  assert.strictEqual(getQuotaStatusMeta(true, -5).label, 'HEALTHY');
});

// 3. isCounterExpired BVA
check('isCounterExpired handles EXPIRED, 0, negative, positive, null', () => {
  assert.strictEqual(isCounterExpired(null), false);
  assert.strictEqual(isCounterExpired({ status: 'EXPIRED', days_remaining: 5 }), true);
  assert.strictEqual(isCounterExpired({ status: 'ACTIVE', days_remaining: 0 }), true);
  assert.strictEqual(isCounterExpired({ status: 'ACTIVE', days_remaining: -2 }), true);
  assert.strictEqual(isCounterExpired({ status: 'ACTIVE', days_remaining: 1 }), false);
  assert.strictEqual(isCounterExpired({ status: 'ACTIVE', days_remaining: null }), false);
});

// 4. computeQuotaSummary expiry buckets & nearestExpiry
check('computeQuotaSummary handles empty & non-array safely', () => {
  const s = computeQuotaSummary(null);
  assert.strictEqual(s.total, 0);
  assert.strictEqual(s.nearestExpiry, null);
  assert.strictEqual(s.expiring7d, 0);
});

check('computeQuotaSummary buckets boundaries: 0, 1, 3, 4, 7, 8, 14, 15, 30, null, -1', () => {
  const rows = [
    { symbol: 'EXP0', days_remaining: 0, in_watchlist: false },
    { symbol: 'EXPN', days_remaining: -1, in_watchlist: false },
    { symbol: 'D1', days_remaining: 1, in_watchlist: true, expires_at: '2026-12-27T00:00:00Z' },
    { symbol: 'D3', days_remaining: 3, in_watchlist: true },
    { symbol: 'D4', days_remaining: 4, in_watchlist: false },
    { symbol: 'D7', days_remaining: 7, in_watchlist: true },
    { symbol: 'D8', days_remaining: 8, in_watchlist: false },
    { symbol: 'D14', days_remaining: 14, in_watchlist: true },
    { symbol: 'D15', days_remaining: 15, in_watchlist: true },
    { symbol: 'D30', days_remaining: 30, in_watchlist: false },
    { symbol: 'DNULL', days_remaining: null, in_watchlist: true },
  ];
  const s = computeQuotaSummary(rows);
  assert.strictEqual(s.total, 11);
  assert.strictEqual(s.inWatchlist, 6);
  assert.strictEqual(s.removed, 5);
  assert.strictEqual(s.buckets.expired, 2);
  assert.strictEqual(s.buckets.due3d, 2);
  assert.strictEqual(s.buckets.due4to7d, 2);
  assert.strictEqual(s.buckets.due8to14d, 2);
  assert.strictEqual(s.buckets.due15to30d, 2);
  assert.strictEqual(s.expiring7d, 4);
  assert.strictEqual(s.nearestExpiry.symbol, 'D1');
  assert.strictEqual(s.nearestExpiry.daysRemaining, 1);
});

// 5. filterAndSortCounters BVA
const sampleRows = [
  { symbol: 'US.NVDA', name: 'NVIDIA', days_remaining: 12, in_watchlist: true, request_time: '2026-12-10T10:00:00Z', expires_at: '2027-01-09T10:00:00Z' },
  { symbol: 'US.AAPL', name: 'Apple Inc', days_remaining: 2, in_watchlist: false, request_time: '2026-11-28T10:00:00Z', expires_at: '2026-12-28T10:00:00Z' },
  { symbol: 'US.OLD', name: 'Old Co', days_remaining: 0, status: 'EXPIRED', in_watchlist: false, request_time: null, expires_at: null },
  { symbol: 'US.MSFT', name: 'Microsoft', days_remaining: 6, in_watchlist: true, request_time: '2026-12-02T10:00:00Z', expires_at: '2027-01-01T10:00:00Z' },
];

check('filterAndSortCounters whitespace query & case-insensitive name/symbol match', () => {
  assert.strictEqual(filterAndSortCounters(sampleRows, { query: '   ' }).length, 4);
  const res = filterAndSortCounters(sampleRows, { query: '  apple ' });
  assert.strictEqual(res.length, 1);
  assert.strictEqual(res[0].symbol, 'US.AAPL');
});

check('filterAndSortCounters filters accurately', () => {
  assert.strictEqual(filterAndSortCounters(sampleRows, { filter: 'in_watchlist' }).length, 2);
  assert.strictEqual(filterAndSortCounters(sampleRows, { filter: 'removed' }).length, 2);
  assert.strictEqual(filterAndSortCounters(sampleRows, { filter: 'expired' }).length, 1);
  assert.strictEqual(filterAndSortCounters(sampleRows, { filter: 'expiring_3d' }).length, 1);
  assert.strictEqual(filterAndSortCounters(sampleRows, { filter: 'expiring_4_7d' }).length, 1);
  assert.strictEqual(filterAndSortCounters(sampleRows, { filter: 'expiring_7d' }).length, 2);
  assert.strictEqual(filterAndSortCounters(sampleRows, { filter: 'expiring_8_14d' }).length, 1);
  assert.strictEqual(filterAndSortCounters(sampleRows, { filter: 'expiring_15_30d' }).length, 0);
});

check('filterAndSortCounters sorts & keeps nulls last without mutating input', () => {
  const bySym = filterAndSortCounters(sampleRows, { sortBy: 'symbol', sortDir: 'asc' });
  assert.strictEqual(bySym[0].symbol, 'US.AAPL');
  assert.strictEqual(sampleRows[0].symbol, 'US.NVDA'); // not mutated

  const byReq = filterAndSortCounters(sampleRows, { sortBy: 'request_time', sortDir: 'desc' });
  assert.strictEqual(byReq[0].symbol, 'US.NVDA');
  assert.strictEqual(byReq[byReq.length - 1].symbol, 'US.OLD');

  const byExp = filterAndSortCounters(sampleRows, { sortBy: 'expires_at', sortDir: 'asc' });
  assert.strictEqual(byExp[0].symbol, 'US.AAPL');
  assert.strictEqual(byExp[byExp.length - 1].symbol, 'US.OLD');

  const byWl = filterAndSortCounters(sampleRows, { sortBy: 'watchlist', sortDir: 'desc' });
  assert.strictEqual(byWl[0].in_watchlist, true);
});

// 6. formatQuotaDate
check('formatQuotaDate defaults to dual MYT | NY, supports single-zone override, and handles invalid/empty', () => {
  assert.strictEqual(formatQuotaDate(''), '-');
  assert.strictEqual(formatQuotaDate(null), '-');
  assert.strictEqual(formatQuotaDate('not-a-date'), 'not-a-date');
  const dual = formatQuotaDate('2026-12-26T05:00:00Z');
  assert.strictEqual(dual, '2026-12-26 13:00:00 MYT | 2026-12-26 00:00:00 NY');
  const formatted = formatQuotaDate('2026-12-26T05:00:00Z', 'UTC');
  assert.ok(formatted.includes('UTC'), `Expected UTC in "${formatted}"`);
  assert.ok(formatted.includes('2026'), `Expected 2026 in "${formatted}"`);
});

// 7. CSV escaping & formula injection guard
check('escapeCsvCell guards commas, quotes, newlines, and formula prefixes', () => {
  assert.strictEqual(escapeCsvCell('=CMD()'), "'=CMD()");
  assert.strictEqual(escapeCsvCell('+1+1'), "'+1+1");
  assert.strictEqual(escapeCsvCell('-2'), "'-2");
  assert.strictEqual(escapeCsvCell('@SUM(A1)'), "'@SUM(A1)");
  assert.strictEqual(escapeCsvCell('Apple, "Inc"'), '"Apple, ""Inc"""');
  assert.strictEqual(escapeCsvCell('line1\nline2'), '"line1\nline2"');
  assert.strictEqual(escapeCsvCell(null), '');
});

check('buildQuotaCsv generates headers and rows cleanly', () => {
  const csv = buildQuotaCsv([
    { symbol: 'US.AAPL', name: '=BAD,Name', request_time: '2026-12-01T00:00:00Z', expires_at: '2026-12-31T00:00:00Z', days_remaining: 5, status: 'ACTIVE', in_watchlist: true },
  ]);
  const lines = csv.split('\n');
  assert.strictEqual(lines.length, 2);
  assert.ok(lines[0].startsWith('Symbol,Name,'));
  assert.ok(lines[1].includes('"\'=BAD,Name"'), `Unexpected CSV row: ${lines[1]}`);
  assert.ok(lines[1].endsWith(',IN WATCHLIST'));
});

console.log(`\nResult: ${passed} / ${total} passed`);
if (passed !== total) process.exit(1);
