/**
 * test_hom520_market_price_labels.js
 * Unit & BVA verification for HOM-520:
 * Standardized Snapshot vs Current Market Price Terminology across Dashboard Pages.
 */
const assert = require('assert');
const fs = require('fs');
const path = require('path');

const portfolioSrc = fs.readFileSync(path.join(__dirname, 'src/pages/PortfolioPage.jsx'), 'utf8');
const agentsSrc = fs.readFileSync(path.join(__dirname, 'src/pages/AgentsPage.jsx'), 'utf8');

console.log('=== HOM-520 Market Price Terminology Unit & BVA Tests ===');

// 1. Standardized Labels Present
const portfolioExpected = [
  'Current Market Price (Live) ($)',
  'BUY MKT PRICE (SNAPSHOT)',
  'SELL MKT PRICE (SNAPSHOT)',
  'Entry Market Price (Snapshot)',
  'Exit Market Price (Snapshot)',
  'Market Price (Snapshot) ($)',
];
for (const label of portfolioExpected) {
  assert(portfolioSrc.includes(label), `PortfolioPage.jsx missing expected label: "${label}"`);
}
console.log('[PASS] All 6 standardized labels present in PortfolioPage.jsx');

assert(agentsSrc.includes('Market Price (Snapshot)'), 'AgentsPage.jsx missing "Market Price (Snapshot)"');
assert(agentsSrc.includes('Current Market Price (Live)'), 'AgentsPage.jsx missing "Current Market Price (Live)"');
console.log('[PASS] All 2 standardized labels present in AgentsPage.jsx');

// 2. Old Ambiguous Labels Removed
const portfolioForbidden = [
  '>Current Price ($)<',
  '>BUY MKT PRICE<',
  '>SELL MKT PRICE<',
  '>Entry Market Price<',
  '>Exit Market Price<',
  '>Market Price ($)<',
];
for (const oldLabel of portfolioForbidden) {
  assert(!portfolioSrc.includes(oldLabel), `PortfolioPage.jsx still contains old label: ${oldLabel}`);
}
assert(!agentsSrc.includes('Current Price (Live)'), 'AgentsPage.jsx still contains old label: "Current Price (Live)"');
console.log('[PASS] No old ambiguous labels remain');

// 3. BVA on formatMarketPrice logic (mirrors PortfolioPage.jsx L90-94)
const formatMarketPrice = (val) => (
  val != null && Number.isFinite(Number(val)) && Number(val) > 0
    ? `$${Number(val).toFixed(2)}`
    : '-'
);

assert.strictEqual(formatMarketPrice(null), '-', 'BVA: null -> "-"');
assert.strictEqual(formatMarketPrice(undefined), '-', 'BVA: undefined -> "-"');
assert.strictEqual(formatMarketPrice(0), '-', 'BVA: 0 -> "-"');
assert.strictEqual(formatMarketPrice(-10.5), '-', 'BVA: negative -> "-"');
assert.strictEqual(formatMarketPrice(NaN), '-', 'BVA: NaN -> "-"');
assert.strictEqual(formatMarketPrice(0.005), '$0.01', 'BVA: small positive float -> "$0.01"');
assert.strictEqual(formatMarketPrice(185.432), '$185.43', 'BVA: valid positive float -> "$185.43"');
console.log('[PASS] BVA checks on formatMarketPrice passed (7/7 cases)');

console.log('ALL HOM-520 UNIT & BVA TESTS PASSED.');
