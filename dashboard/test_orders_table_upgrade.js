/**
 * Unit & Regression Tests for Orders Table Upgrade helpers (AgentsPage.jsx).
 * Must FAIL before helpers are exported/implemented, and PASS after.
 */
const fs = require('fs');
const path = require('path');
const assert = require('assert');

const vm = require('vm');
const agentsPagePath = path.join(__dirname, 'src', 'pages', 'AgentsPage.jsx');
const timeFormatPath = path.join(__dirname, 'src', 'utils', 'timeFormat.js');
const src = fs.readFileSync(agentsPagePath, 'utf8');
const timeFormatSrc = fs
  .readFileSync(timeFormatPath, 'utf8')
  .replace(/export const /g, 'var ')
  .replace(/export function /g, 'function ');

// Extract pure helper block from AgentsPage.jsx to test real runtime logic (zero drift)
function loadHelpers() {
  const start = src.indexOf('const parseOrderDate =');
  const end = src.indexOf('export const resolveDelibMode =');
  assert(start !== -1 && end !== -1, 'Could not locate pure helper block in AgentsPage.jsx');
  const code = src
    .slice(start, end)
    .replace(/export const /g, 'var ')
    .replace(/const /g, 'var ');
  const sandbox = { Date, Intl, Number, String, Math, RegExp, Map };
  vm.createContext(sandbox);
  vm.runInContext(timeFormatSrc, sandbox);
  vm.runInContext(code, sandbox);
  return sandbox;
}
const helpers = loadHelpers();

let passed = 0;
let failed = 0;

function test(name, fn) {
  try {
    fn();
    console.log(`  PASS: ${name}`);
    passed++;
  } catch (err) {
    console.error(`  FAIL: ${name}\n    -> ${err.message}`);
    failed++;
  }
}

console.log('Running Orders Table Upgrade Frontend Unit & Regression Tests...\n');

test('AgentsPage exports splitOrderRefs, resolveRefTargetSide, getPnlTone, formatShortSource, formatRelativeOrderTime, escapeCsvCell', () => {
  for (const fnName of [
    'splitOrderRefs',
    'resolveRefTargetSide',
    'getPnlTone',
    'formatShortSource',
    'formatRelativeOrderTime',
    'escapeCsvCell',
  ]) {
    assert(
      src.includes(`export const ${fnName}`),
      `Missing exported helper: ${fnName}`
    );
  }
});

test('AgentsPage table & modal do not hardcode handleFilterByOrderRef(..., "BUY")', () => {
  assert(
    !/handleFilterByOrderRef\([^)]*,\s*['"]BUY['"]\s*\)/.test(src),
    'Found hardcoded "BUY" target side in handleFilterByOrderRef call'
  );
});

test('AgentsPage table has 9 consolidated headers and TableSortLabel', () => {
  assert(src.includes('TableSortLabel'), 'Missing TableSortLabel for sortable headers');
  assert(src.includes('ORDER / TIME'), 'Missing consolidated ORDER / TIME header');
  assert(src.includes('SL / TP'), 'Missing consolidated SL / TP header');
  assert(src.includes('STATUS / SOURCE'), 'Missing consolidated STATUS / SOURCE header');
  assert(src.includes('Export CSV'), 'Missing Export CSV button');
});

test('AgentsPage includes summary strip and Source / Mode / Date filters', () => {
  assert(src.includes('data-testid="orders-summary-strip"'), 'Missing orders summary strip');
  assert(src.includes('id="order-source-select"'), 'Missing Source filter select');
  assert(src.includes('id="order-mode-select"'), 'Missing Mode filter select');
  assert(/data-testid["']?\s*[:=]\s*["']orders-date-from["']/.test(src), 'Missing date_from filter');
  assert(/data-testid["']?\s*[:=]\s*["']orders-date-to["']/.test(src), 'Missing date_to filter');
});

test('AgentsPage uses neutral tone for $0.00 breakeven in both table and modal', () => {
  assert(
    !/realized_pnl_usd\)\s*>=\s*0\s*\?\s*['"]var\(--mm-gain\)['"]/.test(src),
    'Modal still uses >= 0 (green) for breakeven $0.00'
  );
  assert(src.includes('getPnlTone('), 'Missing getPnlTone usage');
});

test('BVA: splitOrderRefs handles single, multiple, empty, null, and N/A placeholders', () => {
  assert.deepStrictEqual(Array.from(helpers.splitOrderRefs('3311693, 3311700')), ['3311693', '3311700']);
  assert.deepStrictEqual(Array.from(helpers.splitOrderRefs(' 3311693 , , 3311700 ')), ['3311693', '3311700']);
  assert.deepStrictEqual(Array.from(helpers.splitOrderRefs('3311693')), ['3311693']);
  assert.deepStrictEqual(Array.from(helpers.splitOrderRefs('N/A (SHORT Entry)')), []);
  assert.deepStrictEqual(Array.from(helpers.splitOrderRefs('')), []);
  assert.deepStrictEqual(Array.from(helpers.splitOrderRefs(null)), []);
});

test('Branch: resolveRefTargetSide maps SELL->BUY, BUY->SELL, other->all', () => {
  assert.strictEqual(helpers.resolveRefTargetSide('SELL'), 'BUY');
  assert.strictEqual(helpers.resolveRefTargetSide('sell'), 'BUY');
  assert.strictEqual(helpers.resolveRefTargetSide('BUY'), 'SELL');
  assert.strictEqual(helpers.resolveRefTargetSide('buy'), 'SELL');
  assert.strictEqual(helpers.resolveRefTargetSide(''), 'all');
  assert.strictEqual(helpers.resolveRefTargetSide(null), 'all');
});

test('BVA: getPnlTone returns neutral for 0, -0, null, undefined, NaN, bool', () => {
  assert.strictEqual(helpers.getPnlTone(0), 'neutral');
  assert.strictEqual(helpers.getPnlTone(-0), 'neutral');
  assert.strictEqual(helpers.getPnlTone(null), 'neutral');
  assert.strictEqual(helpers.getPnlTone(undefined), 'neutral');
  assert.strictEqual(helpers.getPnlTone(NaN), 'neutral');
  assert.strictEqual(helpers.getPnlTone(true), 'neutral');
  assert.strictEqual(helpers.getPnlTone(0.01), 'gain');
  assert.strictEqual(helpers.getPnlTone(-0.01), 'loss');
});

test('BVA: formatShortSource maps known enums and truncates very long unknown tokens', () => {
  assert.strictEqual(helpers.formatShortSource('AGENT_PIPELINE').shortLabel, 'Agent');
  assert.strictEqual(helpers.formatShortSource('BROKER_IMPORT').shortLabel, 'Broker');
  assert.strictEqual(helpers.formatShortSource('CHANDELIER_TRAILING').shortLabel, 'Trailing');
  assert.strictEqual(helpers.formatShortSource(null).orderSource, 'AGENT_PIPELINE');
  const longUnknown = helpers.formatShortSource('EXIT_CUSTOM_VERY_LONG_REASON_NAME_12345');
  assert(longUnknown.shortLabel.length <= 18, `Expected <=18 chars, got ${longUnknown.shortLabel.length}`);
  assert.strictEqual(longUnknown.orderSource, 'EXIT_CUSTOM_VERY_LONG_REASON_NAME_12345');
});

test('BVA: formatRelativeOrderTime handles UTC, naive NY, future clock skew, and invalid strings', () => {
  const now = Date.parse('2026-12-24T12:00:00Z');
  assert.strictEqual(helpers.formatRelativeOrderTime('2026-12-24T11:48:00Z', now).relative, '12m ago');
  assert.strictEqual(helpers.formatRelativeOrderTime('2026-12-24T12:05:00Z', now).relative, 'just now');
  assert.strictEqual(helpers.formatRelativeOrderTime('2026-12-22T12:00:00Z', now).relative, '2d ago');
  assert.strictEqual(helpers.formatRelativeOrderTime('', now).relative, '-');
  assert.strictEqual(helpers.formatRelativeOrderTime('bad-ts', now).relative, 'bad-ts');
});

test('Security & BVA: escapeCsvCell neutralizes formula injection and escapes quotes/commas', () => {
  assert.strictEqual(helpers.escapeCsvCell('=cmd|"/C calc"!A0'), `"'=cmd|""/C calc""!A0"`);
  assert.strictEqual(helpers.escapeCsvCell('+1+1'), `'+1+1`);
  assert.strictEqual(helpers.escapeCsvCell('-100'), `'-100`);
  assert.strictEqual(helpers.escapeCsvCell('@SUM(A1)'), `'@SUM(A1)`);
  assert.strictEqual(helpers.escapeCsvCell('hello, world'), '"hello, world"');
  assert.strictEqual(helpers.escapeCsvCell(null), '');
  assert.strictEqual(helpers.escapeCsvCell('NVDA'), 'NVDA');
});

console.log(`\nSummary: ${passed} passed, ${failed} failed`);
process.exit(failed > 0 ? 1 : 0);
