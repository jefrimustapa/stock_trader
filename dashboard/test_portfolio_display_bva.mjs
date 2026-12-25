/**
 * test_portfolio_display_bva.mjs
 * Unit & BVA tests for dashboard/src/utils/portfolioDisplay.js
 * and key PortfolioPage.jsx structural regressions.
 */
import assert from 'assert';
import fs from 'fs';
import path from 'path';
import { fileURLToPath } from 'url';
import {
  safeNumber,
  formatPortfolioCurrency,
  formatPortfolioPrice,
  formatPortfolioPct,
  formatMarketPrice,
  isValidNumber,
  isActivePosition,
  isShortPosition,
  computeGrossExposure,
  computeAllocationPct,
  computeFilterCounts,
  computePositionsTotals,
  closedTradesToCsv,
  activePositionsToCsv,
  closedTodayToCsv,
} from './src/utils/portfolioDisplay.js';

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);

console.log('=== Portfolio Display Unit & BVA Tests ===');

// 1. safeNumber BVA
assert.strictEqual(safeNumber(null), 0);
assert.strictEqual(safeNumber(undefined), 0);
assert.strictEqual(safeNumber(''), 0);
assert.strictEqual(safeNumber(true), 0);
assert.strictEqual(safeNumber(false), 0);
assert.strictEqual(safeNumber(NaN), 0);
assert.strictEqual(safeNumber(Infinity), 0);
assert.strictEqual(safeNumber(-Infinity), 0);
assert.strictEqual(safeNumber('   ', -1), -1);
assert.strictEqual(safeNumber('123.45'), 123.45);
assert.strictEqual(safeNumber(-99.5), -99.5);
assert.strictEqual(safeNumber(null, -1), -1);
console.log('[PASS] safeNumber BVA (12/12)');

// 2. formatPortfolioCurrency BVA
assert.strictEqual(formatPortfolioCurrency(0), '$0.00');
assert.strictEqual(formatPortfolioCurrency(0, true), '$0.00');
assert.strictEqual(formatPortfolioCurrency(-0.001), '$0.00', 'Must not render -$0.00');
assert.strictEqual(formatPortfolioCurrency(1234.56), '$1,234.56');
assert.strictEqual(formatPortfolioCurrency(1234.56, true), '+$1,234.56');
assert.strictEqual(formatPortfolioCurrency(-1234.56, true), '-$1,234.56');
assert.strictEqual(formatPortfolioCurrency(null, true), '$0.00');
assert.strictEqual(formatPortfolioCurrency(NaN), '$0.00');
console.log('[PASS] formatPortfolioCurrency BVA (8/8)');

// 3. formatPortfolioPrice BVA
assert.strictEqual(formatPortfolioPrice(1234.5678, 3), '$1,234.568');
assert.strictEqual(formatPortfolioPrice(18.5, 2), '$18.50');
assert.strictEqual(formatPortfolioPrice(-5.25, 2), '-$5.25');
assert.strictEqual(formatPortfolioPrice(null, 3), '$0.000');
console.log('[PASS] formatPortfolioPrice BVA (4/4)');

// 4. formatMarketPrice BVA
assert.strictEqual(formatMarketPrice(null), '-');
assert.strictEqual(formatMarketPrice(undefined), '-');
assert.strictEqual(formatMarketPrice(''), '-');
assert.strictEqual(formatMarketPrice(true), '-');
assert.strictEqual(formatMarketPrice(0), '-');
assert.strictEqual(formatMarketPrice(-10), '-');
assert.strictEqual(formatMarketPrice(NaN), '-');
assert.strictEqual(formatMarketPrice(0.005), '$0.01');
assert.strictEqual(formatMarketPrice(185.432), '$185.43');
assert.strictEqual(formatMarketPrice(1234.5), '$1,234.50');
assert.strictEqual(formatMarketPrice(1234.5, false), '$1234.50');
console.log('[PASS] formatMarketPrice BVA (11/11)');

// 5. Active / Short classification & exposure / allocation
const samplePositions = [
  { symbol: 'US.AAPL', qty: 10, side: 'LONG', market_value: 2000, total_cost: 1800, unrealized_pl: 200, estimated_fees: 4, net_unrealized_pl: 196, today_pl_val: 25 },
  { symbol: 'US.TSLA', qty: -5, side: 'SHORT', market_value: 1000, total_cost: 1100, unrealized_pl: 100, estimated_fees: 3, today_pl_val: -10 },
  { symbol: 'US.NVDA', qty: 2, side: 'LONG', market_value: 1000, total_cost: 1200, unrealized_pl: -200, estimated_fees: 2, net_unrealized_pl: -202, today_pl_val: -40 },
  { symbol: 'US.FLAT', qty: 0, side: 'LONG', market_value: 0, total_cost: 0, unrealized_pl: 0, estimated_fees: 0, today_pl_val: 0 },
  { symbol: 'US.EVEN', qty: 4, market_value: 0, total_cost: 0, unrealized_pl: 0, estimated_fees: 0, today_pl_val: 0 },
];

assert.strictEqual(isActivePosition(samplePositions[0]), true);
assert.strictEqual(isActivePosition(samplePositions[3]), false);
assert.strictEqual(isActivePosition(null), false);
assert.strictEqual(isShortPosition(samplePositions[1]), true);
assert.strictEqual(isShortPosition(samplePositions[0]), false);
assert.strictEqual(isShortPosition({ qty: -3 }), true);
console.log('[PASS] isActivePosition / isShortPosition BVA (6/6)');

const grossExposure = computeGrossExposure(samplePositions);
assert.strictEqual(grossExposure, 4000);
assert.strictEqual(computeAllocationPct(samplePositions[0], grossExposure), 50.0);
assert.strictEqual(computeAllocationPct(samplePositions[1], grossExposure), 25.0);
assert.strictEqual(computeAllocationPct(samplePositions[0], 0), 0);
assert.strictEqual(computeAllocationPct(null, 4000), 0);
console.log('[PASS] computeGrossExposure / computeAllocationPct BVA (5/5)');

// 6. computeFilterCounts
const counts = computeFilterCounts(samplePositions);
assert.deepStrictEqual(counts, { all: 4, long: 3, short: 1, gainers: 2, losers: 1 });
assert.deepStrictEqual(computeFilterCounts([]), { all: 0, long: 0, short: 0, gainers: 0, losers: 0 });
assert.deepStrictEqual(computeFilterCounts(null), { all: 0, long: 0, short: 0, gainers: 0, losers: 0 });
console.log('[PASS] computeFilterCounts BVA (3/3)');

// 7. computePositionsTotals (parity with server.js longMarketValue + shortLiability)
const totals = computePositionsTotals(samplePositions);
assert.strictEqual(totals.totalCost, 4100);
assert.strictEqual(totals.totalMarketValue, 3000, 'totalMarketValue must match long-only server summary');
assert.strictEqual(totals.totalLongMarketValue, 3000);
assert.strictEqual(totals.totalShortLiability, 1000);
assert.strictEqual(totals.totalNetAssetValue, 2000);
assert.strictEqual(totals.totalGrossExposure, 4000);
assert.strictEqual(totals.totalGrossPl, 100);
assert.strictEqual(totals.totalFees, 9);
assert.strictEqual(totals.totalNetPl, 91); // 196 + (100-3) + (-202) + 0
assert.strictEqual(totals.totalTodayPl, -25);
assert.strictEqual(totals.totalNetPlPct, Number(((91 / 4100) * 100).toFixed(2)));
assert.deepStrictEqual(computePositionsTotals([]), {
  totalCost: 0,
  totalMarketValue: 0,
  totalLongMarketValue: 0,
  totalShortLiability: 0,
  totalNetAssetValue: 0,
  totalGrossExposure: 0,
  totalGrossPl: 0,
  totalFees: 0,
  totalNetPl: 0,
  totalTodayPl: 0,
  totalNetPlPct: 0,
});
assert.strictEqual(formatPortfolioPct(-0.001), '0.00%', 'Must not render -0.00%');
assert.strictEqual(formatPortfolioPct(5.25), '+5.25%');
assert.strictEqual(isValidNumber('   '), false);
assert.strictEqual(isValidNumber(false), false);
assert.strictEqual(isValidNumber(0), true);
console.log('[PASS] computePositionsTotals & pct/validity BVA');

// 8. closedTradesToCsv RFC-4180 escaping & null safety
const csv = closedTradesToCsv([
  {
    symbol: 'US.AAPL',
    side: 'LONG',
    quantity: 10,
    buy_price: 150,
    buy_market_price: 149.8,
    sell_price: 160,
    sell_market_price: null,
    realized_pnl_usd: 100,
    fees_usd: 2.5,
    net_realized_pnl_usd: 97.5,
    net_realized_pnl_pct: 6.5,
    hold_duration: '2h 15m',
    exit_date: '2026-12-25T00:00:00Z',
    thesis: '=CMD("calc"), "strong" volume\nConfirmed',
  },
]);
const lines = csv.split('\n');
assert(lines[0].includes('Buy Mkt Price (Snapshot)'), 'CSV header missing Buy Mkt Price (Snapshot)');
assert(csv.includes('"\'=CMD(""calc""), ""strong"" volume\nConfirmed"'), 'CSV must neutralize formula injection and escape quotes/commas/newlines');
assert(csv.includes(',-,'), 'Null sell_market_price must render as "-"');
assert.strictEqual(closedTradesToCsv([]).split('\n').length, 1, 'Empty trades outputs header only');
console.log('[PASS] closedTradesToCsv BVA (4/4)');

// 8b. activePositionsToCsv & closedTodayToCsv BVA
const holdingsCsv = activePositionsToCsv(samplePositions, grossExposure);
const holdingsLines = holdingsCsv.split('\n');
assert.strictEqual(holdingsLines.length, 5, 'Should output header + 4 active rows (excluding qty=0)');
assert(holdingsLines[0].includes('Weight (%)'), 'Holdings CSV missing Weight (%)');
assert(holdingsCsv.includes('US.TSLA'), 'Holdings CSV missing SHORT row');
assert.strictEqual(activePositionsToCsv([]).split('\n').length, 1, 'Empty holdings outputs header only');

const closedTodayCsv = closedTodayToCsv([
  { symbol: 'US.MSFT', stock_name: 'Microsoft, Corp', cost_price: 420.5, nominal_price: 428.1, pl_val: 60.8, today_pl_val: 60.8, pl_ratio: 1.81 },
]);
assert(closedTodayCsv.includes('"Microsoft, Corp"'), 'Closed today CSV must escape comma in company name');
assert.strictEqual(closedTodayToCsv([]).split('\n').length, 1, 'Empty closed today outputs header only');
console.log('[PASS] activePositionsToCsv & closedTodayToCsv BVA (6/6)');

// 9. Structural regression: no duplicate fetchClosedTrades inside TablePagination handlers
const pageSrc = fs.readFileSync(path.join(__dirname, 'src/pages/PortfolioPage.jsx'), 'utf8');
const paginationIdx = pageSrc.indexOf('<TablePagination');
assert(paginationIdx > -1, 'PortfolioPage.jsx must render TablePagination');
const paginationBlock = pageSrc.slice(paginationIdx, paginationIdx + 800);
assert(!paginationBlock.includes('fetchClosedTrades('), 'TablePagination handlers must not duplicate fetchClosedTrades() call');
console.log('[PASS] Structural regression: no duplicate fetchClosedTrades in TablePagination');

console.log('ALL PORTFOLIO DISPLAY UNIT & BVA TESTS PASSED.');
