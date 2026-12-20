import assert from 'node:assert/strict';
import { computeKpis } from './src/utils/pnlAnalytics.js';

// 1. Empty trades (zero / boundary)
const empty = computeKpis([]);
assert.equal(empty.grossRealizedPnl, 0);
assert.equal(empty.netRealizedPnl, 0);
assert.equal(empty.totalFees, 0);
assert.equal(empty.totalCostBasis, 0);
assert.equal(empty.feeDragPct, 0);

// 2. Zero cost basis with fees -> feeDragPct stays 0 (no NaN/Infinity)
const zeroCost = computeKpis([
  { net_realized_pnl_usd: -2.0, fees_usd: 2.0, total_cost: 0 },
]);
assert.equal(zeroCost.grossRealizedPnl, 0);
assert.equal(zeroCost.feeDragPct, 0);

// 3. Real 2026-12-18 retrospective numbers (totalFees > grossProfit)
const retroTrades = [
  { net_realized_pnl_usd: -0.77, fees_usd: 3.05, total_cost: 45.56 },
  { net_realized_pnl_usd: -2.69, fees_usd: 3.03, total_cost: 39.21 },
  { net_realized_pnl_usd: -1.95, fees_usd: 2.02, total_cost: 31.62 },
];
const retro = computeKpis(retroTrades);
assert.equal(retro.totalCostBasis, 116.39);
assert.equal(retro.totalFees, 8.1);
assert.equal(retro.netRealizedPnl, -5.41);
assert.equal(retro.grossRealizedPnl, 2.69);
assert.equal(retro.feeDragPct, 6.96);

// 4. Positive net trade with low fee drag
const winner = computeKpis([
  { net_realized_pnl_usd: 48.0, fees_usd: 2.0, total_cost: 500.0 },
]);
assert.equal(winner.grossRealizedPnl, 50.0);
assert.equal(winner.feeDragPct, 0.4);

console.log('PASS: dashboard/test_retrospective_bva.js (4/4 cases)');
