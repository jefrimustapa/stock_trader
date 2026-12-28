/**
 * test_portfolio_tp1_display.js
 * Unit & BVA tests for computeTargetDistancePct and activePositionsToCsv TP1/SL columns.
 */
const assert = require('assert');
const fs = require('fs');
const path = require('path');

// Node v26 supports direct ESM import for .js files with package.json type or dynamic import via file URL
(async () => {
  const modPath = path.join(__dirname, 'src/utils/portfolioDisplay.js');
  const mod = await import(`file://${modPath}`);
  const { computeTargetDistancePct, activePositionsToCsv } = mod;

  console.log('=== Portfolio TP1/SL Display Unit & BVA Tests ===');

  // 1. LONG distance tests
  assert.strictEqual(computeTargetDistancePct(10, 11, false), 10);
  assert.strictEqual(computeTargetDistancePct(10, 9.5, false), -5);
  assert.strictEqual(computeTargetDistancePct(10, 10, false), 0);
  assert.strictEqual(computeTargetDistancePct(7.185, 7.600, false), 5.8);

  // 2. SHORT distance tests
  assert.strictEqual(computeTargetDistancePct(23.28, 21.0, true), 9.8);
  assert.strictEqual(computeTargetDistancePct(20.0, 21.0, true), -5);
  assert.strictEqual(computeTargetDistancePct(21.0, 21.0, true), 0);

  // 3. Invalid / boundary inputs
  assert.strictEqual(computeTargetDistancePct(0, 10, false), null);
  assert.strictEqual(computeTargetDistancePct(10, 0, false), null);
  assert.strictEqual(computeTargetDistancePct(-5, 10, false), null);
  assert.strictEqual(computeTargetDistancePct(10, -5, false), null);
  assert.strictEqual(computeTargetDistancePct(null, 10, false), null);
  assert.strictEqual(computeTargetDistancePct(10, undefined, false), null);
  assert.strictEqual(computeTargetDistancePct(NaN, 10, false), null);
  assert.strictEqual(computeTargetDistancePct(10, Infinity, false), null);
  assert.strictEqual(computeTargetDistancePct(true, 10, false), null);
  assert.strictEqual(computeTargetDistancePct(10, '', false), null);
  console.log('[PASS] computeTargetDistancePct BVA passed (17/17 cases)');

  // 4. CSV export includes TP1 ($) and SL ($) with "-" fallback
  const csv = activePositionsToCsv([
    {
      symbol: 'US.UUUU',
      stock_name: 'Energy Fuels',
      qty: 46,
      side: 'LONG',
      source: 'AGENT_PIPELINE',
      bought_price: 7.16,
      current_price: 7.185,
      take_profit_price: 7.6,
      stop_loss_price: 6.85,
      total_cost: 329.36,
      market_value: 330.51,
      today_pl_val: 1.15,
      unrealized_pl: 1.15,
      estimated_fees: 2.48,
      net_unrealized_pl: -1.33,
    },
    {
      symbol: 'US.BOW',
      stock_name: 'Bowhead Specialty',
      qty: 2,
      side: 'LONG',
      source: 'POSITION_RECONCILED',
      bought_price: 34.27,
      current_price: 34.05,
      take_profit_price: null,
      stop_loss_price: 0,
      total_cost: 68.54,
      market_value: 68.1,
      today_pl_val: 0,
      unrealized_pl: -0.44,
      estimated_fees: 2.06,
      net_unrealized_pl: -2.5,
    },
  ], 398.61);

  const lines = csv.split('\n');
  assert(lines[0].includes('TP1 ($)'), 'CSV header missing TP1 ($)');
  assert(lines[0].includes('SL ($)'), 'CSV header missing SL ($)');
  assert(lines[1].includes('7.600,6.850'), `CSV row 1 missing TP1/SL values: ${lines[1]}`);
  assert(lines[2].includes(',-,-,'), `CSV row 2 missing "-" fallback for TP1/SL: ${lines[2]}`);
  console.log('[PASS] activePositionsToCsv TP1/SL columns passed');

  // 5. DocumentationPage updated check
  const docsSrc = fs.readFileSync(path.join(__dirname, 'src/pages/DocumentationPage.jsx'), 'utf8');
  assert(docsSrc.includes('TP1/SL targets'), 'DocumentationPage.jsx missing TP1/SL targets mention');
  console.log('[PASS] DocumentationPage.jsx updated');

  console.log('ALL PORTFOLIO TP1 DISPLAY TESTS PASSED.');
})().catch((err) => {
  console.error(err);
  process.exit(1);
});
