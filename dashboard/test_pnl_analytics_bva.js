const assert = require('assert');

(async () => {
  const {
    filterTrades,
    computeKpis,
    buildEquityCurve,
    buildPeriodPnlSeries,
    buildSymbolPnlRanking,
    buildExitTriggerBreakdown,
    sortTrades,
    tradesToCsv,
    getDateRangeBounds,
  } = await import('./src/utils/pnlAnalytics.js');

  console.log('Running P/L Analytics BVA & Branch Coverage Tests...');

  // 1. Empty trade list (BVA: 0 trades)
  const emptyKpis = computeKpis([], { total_net_pl: 120.5, total_net_pl_pct: 2.5, position_count: 1 });
  assert.strictEqual(emptyKpis.totalTrades, 0);
  assert.strictEqual(emptyKpis.netRealizedPnl, 0);
  assert.strictEqual(emptyKpis.winRate, 0);
  assert.strictEqual(emptyKpis.profitFactor, 0);
  assert.strictEqual(emptyKpis.avgWin, 0);
  assert.strictEqual(emptyKpis.avgLoss, 0);
  assert.strictEqual(emptyKpis.unrealizedPnl, 120.5);
  assert.strictEqual(emptyKpis.openPositionsCount, 1);
  assert.deepStrictEqual(buildEquityCurve([]), []);
  assert.deepStrictEqual(buildPeriodPnlSeries([]), []);
  assert.deepStrictEqual(buildSymbolPnlRanking([]), []);
  assert.deepStrictEqual(buildExitTriggerBreakdown([]), []);

  // 2. Winners only (BVA: Gross Loss = 0 -> Profit Factor = Infinity, Avg Loss = 0)
  const winnersOnly = [
    {
      id: 'TRD-1',
      symbol: 'US.JAN',
      side: 'LONG',
      trading_mode: 'DAY',
      source: 'EXIT_SENTINEL_TAKE_PROFIT',
      buy_price: 10,
      sell_price: 12,
      quantity: 100,
      total_cost: 1000,
      fees_usd: 2.5,
      net_realized_pnl_usd: 197.5,
      net_realized_pnl_pct: 19.75,
      exit_date: '2026-12-10T14:30:00Z',
    },
    {
      id: 'TRD-2',
      symbol: 'US.SMA',
      side: 'SHORT',
      trading_mode: 'SWING',
      source: 'MOOMOO_MANUAL',
      sell_price: 50,
      buy_price: 45,
      quantity: 10,
      total_cost: 500,
      fees_usd: 2.0,
      net_realized_pnl_usd: 48.0,
      net_realized_pnl_pct: 9.6,
      exit_date: '2026-12-09T15:00:00Z',
    },
  ];
  const winKpis = computeKpis(winnersOnly);
  assert.strictEqual(winKpis.totalTrades, 2);
  assert.strictEqual(winKpis.winRate, 100);
  assert.strictEqual(winKpis.profitFactor, Infinity);
  assert.strictEqual(winKpis.avgLoss, 0);
  assert.strictEqual(winKpis.riskRewardRatio, Infinity);
  assert.strictEqual(winKpis.totalFees, 4.5);

  // 3. Losers only (BVA: Gross Profit = 0 -> Profit Factor = 0, Avg Win = 0)
  const losersOnly = [
    {
      id: 'TRD-3',
      symbol: 'US.SKWD',
      side: 'LONG',
      trading_mode: 'DAY',
      source: 'EXIT_SENTINEL_STOP_LOSS',
      buy_price: 20,
      sell_price: 18,
      quantity: 50,
      total_cost: 1000,
      fees_usd: 2.0,
      net_realized_pnl_usd: -102.0,
      net_realized_pnl_pct: -10.2,
      exit_date: '2026-12-01T16:00:00Z',
    },
  ];
  const lossKpis = computeKpis(losersOnly);
  assert.strictEqual(lossKpis.winRate, 0);
  assert.strictEqual(lossKpis.profitFactor, 0);
  assert.strictEqual(lossKpis.avgWin, 0);
  assert.strictEqual(lossKpis.avgLoss, 102);
  assert.strictEqual(lossKpis.riskRewardRatio, 0);

  // 4. Date range boundaries (Today, 7D, MTD, YTD, Custom start > end)
  const now = new Date('2026-12-10T18:00:00Z'); // 13:00 NY
  assert.deepStrictEqual(getDateRangeBounds('TODAY', '', '', now), {
    start: '2026-12-10',
    end: '2026-12-10',
    invalid: false,
  });
  assert.deepStrictEqual(getDateRangeBounds('7D', '', '', now), {
    start: '2026-12-04',
    end: '2026-12-10',
    invalid: false,
  });
  assert.deepStrictEqual(getDateRangeBounds('MTD', '', '', now), {
    start: '2026-12-01',
    end: '2026-12-10',
    invalid: false,
  });
  assert.deepStrictEqual(getDateRangeBounds('YTD', '', '', now), {
    start: '2026-01-01',
    end: '2026-12-10',
    invalid: false,
  });
  assert.strictEqual(getDateRangeBounds('CUSTOM', '2026-12-10', '2026-12-01', now).invalid, true);

  const allTrades = [...winnersOnly, ...losersOnly];
  assert.strictEqual(filterTrades(allTrades, { datePreset: 'TODAY' }, now).length, 1);
  assert.strictEqual(filterTrades(allTrades, { datePreset: '7D' }, now).length, 2);
  assert.strictEqual(filterTrades(allTrades, { datePreset: 'MTD' }, now).length, 3);
  assert.strictEqual(
    filterTrades(allTrades, { datePreset: 'CUSTOM', customStart: '2026-12-10', customEnd: '2026-12-01' }, now).length,
    0
  );

  // 5. Multi-symbol, DAY/SWING, AUTOMATED/MANUAL, Outcome filters
  assert.strictEqual(filterTrades(allTrades, { symbols: ['JAN', 'US.SKWD'] }, now).length, 2);
  assert.strictEqual(filterTrades(allTrades, { mode: 'SWING' }, now).length, 1);
  assert.strictEqual(filterTrades(allTrades, { source: 'MANUAL' }, now).length, 1);
  assert.strictEqual(filterTrades(allTrades, { source: 'AUTOMATED' }, now).length, 2);
  assert.strictEqual(filterTrades(allTrades, { outcome: 'WINNERS' }, now).length, 2);
  assert.strictEqual(filterTrades(allTrades, { outcome: 'LOSERS' }, now).length, 1);

  // 6. Equity curve strictly ascending timestamps & cumulative math
  const curve = buildEquityCurve(allTrades);
  assert.strictEqual(curve.length, 3);
  assert.ok(curve[0].time < curve[1].time && curve[1].time < curve[2].time);
  assert.strictEqual(curve[0].value, -102);
  assert.strictEqual(curve[1].value, -54);
  assert.strictEqual(curve[2].value, 143.5);

  // 7. Sorting & CSV escaping
  const sortedByPnl = sortTrades(allTrades, 'net_realized_pnl_usd', 'asc');
  assert.strictEqual(sortedByPnl[0].id, 'TRD-3');
  const csv = tradesToCsv([
    {
      ...winnersOnly[0],
      exit_trigger: 'Take Profit, "TP1"',
    },
  ]);
  assert.ok(csv.includes('"Take Profit, ""TP1"""'));
  assert.ok(csv.startsWith('Date/Time,Symbol,Side,Mode,Source,'));

  console.log('ALL P/L ANALYTICS BVA TESTS PASSED!');
})();
