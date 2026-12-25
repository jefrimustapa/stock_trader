const assert = require('assert');

(async () => {
  const {
    filterTrades,
    computeKpis,
    buildEquityCurve,
    buildPeriodPnlSeries,
    buildSymbolPnlRanking,
    splitTopWorstSymbols,
    buildExitTriggerBreakdown,
    sortTrades,
    tradesToCsv,
    getDateRangeBounds,
    parseAnalyticsHashParams,
    serializeAnalyticsHashParams,
    countActiveAnalyticsFilters,
    computeExtendedMetrics,
    buildDrawdownCurve,
    buildDimensionBreakdown,
    searchTrades,
    formatDurationSeconds,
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

  // 8. Phase 1: Side & Exit Trigger filters (including missing side defaulting to LONG)
  const withMissingSide = [...allTrades, { ...winnersOnly[0], id: 'TRD-4', side: undefined }];
  assert.strictEqual(filterTrades(withMissingSide, { side: 'ALL' }, now).length, 4);
  assert.strictEqual(filterTrades(withMissingSide, { side: 'LONG' }, now).length, 3);
  assert.strictEqual(filterTrades(withMissingSide, { side: 'SHORT' }, now).length, 1);
  assert.strictEqual(filterTrades(allTrades, { exitTrigger: 'Stop Loss' }, now).length, 1);
  assert.strictEqual(filterTrades(allTrades, { exitTrigger: 'Non Existent Trigger' }, now).length, 0);
  assert.strictEqual(filterTrades(allTrades, { exitTrigger: 'ALL' }, now).length, 3);

  // 9. Phase 1: Sort by fees_usd (including 0/NaN/missing)
  const feeTrades = [
    { id: 'F1', fees_usd: 5.5 },
    { id: 'F2', fees_usd: 0 },
    { id: 'F3', fees_usd: 'not-a-number' },
    { id: 'F4', fees_usd: 12.25 },
  ];
  assert.strictEqual(sortTrades(feeTrades, 'fees_usd', 'desc')[0].id, 'F4');
  assert.strictEqual(sortTrades(feeTrades, 'fees_usd', 'asc')[3].id, 'F4');
  assert.strictEqual(sortTrades(feeTrades, 'fees_usd', 'desc')[3].fees_usd === 0 || sortTrades(feeTrades, 'fees_usd', 'desc')[3].fees_usd === 'not-a-number', true);

  // 10. Phase 1: splitTopWorstSymbols BVA (0, 5, 10, 11, 15)
  assert.deepStrictEqual(splitTopWorstSymbols([]), { top: [], worst: [], hasSplit: false });
  const makeRank = (n) => Array.from({ length: n }, (_, i) => ({ symbol: `US.S${i}`, pnl: n - i }));
  assert.strictEqual(splitTopWorstSymbols(makeRank(5), 5).hasSplit, false);
  assert.strictEqual(splitTopWorstSymbols(makeRank(10), 5).hasSplit, false);
  const split11 = splitTopWorstSymbols(makeRank(11), 5);
  assert.strictEqual(split11.hasSplit, true);
  assert.strictEqual(split11.top.length, 5);
  assert.strictEqual(split11.worst.length, 5);
  const topIds11 = new Set(split11.top.map((x) => x.symbol));
  assert.ok(split11.worst.every((x) => !topIds11.has(x.symbol)), 'Top and Worst must not overlap');
  const split15 = splitTopWorstSymbols(makeRank(15), 5);
  assert.strictEqual(split15.top[0].symbol, 'US.S0');
  assert.strictEqual(split15.worst[4].symbol, 'US.S14');

  // 11. Phase 1: URL hash parse/serialize & active filter counter
  const customHash = serializeAnalyticsHashParams({
    datePreset: 'CUSTOM',
    customStart: '2026-12-01',
    customEnd: '2026-12-10',
    symbols: ['jan', 'US.SMA'],
    mode: 'SWING',
    source: 'MANUAL',
    outcome: 'WINNERS',
    side: 'SHORT',
    exitTrigger: 'Take Profit, "TP1"',
    periodGranularity: 'monthly',
  });
  assert.ok(customHash.startsWith('#/analytics?'));
  const parsed = parseAnalyticsHashParams(customHash);
  assert.strictEqual(parsed.datePreset, 'CUSTOM');
  assert.strictEqual(parsed.customStart, '2026-12-01');
  assert.strictEqual(parsed.customEnd, '2026-12-10');
  assert.deepStrictEqual(parsed.symbols, ['US.JAN', 'US.SMA']);
  assert.strictEqual(parsed.mode, 'SWING');
  assert.strictEqual(parsed.source, 'MANUAL');
  assert.strictEqual(parsed.outcome, 'WINNERS');
  assert.strictEqual(parsed.side, 'SHORT');
  assert.strictEqual(parsed.exitTrigger, 'Take Profit, "TP1"');
  assert.strictEqual(parsed.periodGranularity, 'monthly');
  assert.strictEqual(countActiveAnalyticsFilters(parsed), 7);

  // Default values omitted; non-analytics hashes untouched
  assert.strictEqual(serializeAnalyticsHashParams({}), '#/analytics');
  assert.strictEqual(serializeAnalyticsHashParams({ mode: 'DAY' }, '#/portfolio'), '#/portfolio');
  assert.strictEqual(parseAnalyticsHashParams('#/portfolio?mode=DAY').mode, 'ALL');
  assert.strictEqual(parseAnalyticsHashParams('#/analytics?range=INVALID&mode=BOGUS&start=bad').datePreset, 'ALL');
  assert.strictEqual(countActiveAnalyticsFilters({}), 0);

  // 12. Phase 2 & 3: formatDurationSeconds, buildDrawdownCurve, computeExtendedMetrics
  assert.strictEqual(formatDurationSeconds(0), '—');
  assert.strictEqual(formatDurationSeconds(45), '45s');
  assert.strictEqual(formatDurationSeconds(150), '2m');
  assert.strictEqual(formatDurationSeconds(3900), '1h 5m');
  assert.strictEqual(formatDurationSeconds(90000), '1d 1h');

  assert.deepStrictEqual(buildDrawdownCurve([]), []);
  const upCurve = buildDrawdownCurve([
    { time: 1, value: 10 },
    { time: 2, value: 25 },
  ]);
  assert.strictEqual(upCurve[0].value, 0);
  assert.strictEqual(upCurve[1].value, 0);
  const ddCurve = buildDrawdownCurve([
    { time: 1, value: 100 },
    { time: 2, value: 60 },
    { time: 3, value: 120 },
  ]);
  assert.strictEqual(ddCurve[0].value, 0);
  assert.strictEqual(ddCurve[1].value, -40);
  assert.strictEqual(ddCurve[1].peak, 100);
  assert.strictEqual(ddCurve[2].value, 0);

  const emptyExt = computeExtendedMetrics([]);
  assert.strictEqual(emptyExt.expectancy, 0);
  assert.strictEqual(emptyExt.maxDrawdownUsd, 0);
  assert.strictEqual(emptyExt.bestTrade, null);
  assert.strictEqual(emptyExt.maxWinStreak, 0);

  const extSample = computeExtendedMetrics([
    { id: 'E1', symbol: 'US.A', net_realized_pnl_usd: 100, total_cost: 1000, hold_duration: '1h', exit_date: '2026-12-01T10:00:00Z' },
    { id: 'E2', symbol: 'US.B', net_realized_pnl_usd: -40, total_cost: 1000, hold_duration: '30m', exit_date: '2026-12-02T10:00:00Z' },
    { id: 'E3', symbol: 'US.C', net_realized_pnl_usd: -20, total_cost: 1000, hold_duration: '10m', exit_date: '2026-12-03T10:00:00Z' },
    { id: 'E4', symbol: 'US.D', net_realized_pnl_usd: 0, total_cost: 1000, exit_date: '2026-12-04T10:00:00Z' },
  ]);
  assert.strictEqual(extSample.expectancy, 10);
  assert.strictEqual(extSample.maxDrawdownUsd, -60);
  assert.strictEqual(extSample.maxDrawdownPct, -1.5);
  assert.strictEqual(extSample.bestTrade.symbol, 'US.A');
  assert.strictEqual(extSample.worstTrade.symbol, 'US.B');
  assert.strictEqual(extSample.maxWinStreak, 1);
  assert.strictEqual(extSample.maxLossStreak, 2);
  assert.strictEqual(extSample.currentStreakType, 'EVEN');
  assert.strictEqual(extSample.avgHoldWinSec, 3600);
  assert.strictEqual(extSample.avgHoldLossSec, 1200);

  // 13. Phase 2 & 3: buildDimensionBreakdown & searchTrades
  assert.deepStrictEqual(buildDimensionBreakdown([], 'mode'), []);
  const byMode = buildDimensionBreakdown(allTrades, 'mode');
  assert.strictEqual(byMode.length, 2);
  const bySide = buildDimensionBreakdown(withMissingSide, 'side');
  assert.strictEqual(bySide.find((x) => x.key === 'LONG').tradesCount, 3);
  const bySource = buildDimensionBreakdown(allTrades, 'source');
  assert.strictEqual(bySource.find((x) => x.key === 'Manual').tradesCount, 1);

  const searchable = [
    { id: 'S1', symbol: 'US.AAPL', entry_order_id: 'ORD-99', thesis: 'Breakout catalyst' },
    { id: 'S2', symbol: 'US.MSFT', exit_order_id: 'ORD-42', trade_rationale: 'Stop hit' },
    { id: 'S3', symbol: 'US.NVDA', thesis_detail: { executive_summary: 'Earnings gap fade' } },
  ];
  assert.strictEqual(searchTrades(searchable, '').length, 3);
  assert.strictEqual(searchTrades(searchable, 'ord-99').length, 1);
  assert.strictEqual(searchTrades(searchable, 'breakout').length, 1);
  assert.strictEqual(searchTrades(searchable, 'earnings gap').length, 1);
  assert.strictEqual(searchTrades(searchable, 'does-not-exist').length, 0);

  // 14. Phase 2 & 3: tab & searchQuery hash persistence
  const tabHash = serializeAnalyticsHashParams({ tab: 'ledger', searchQuery: 'MSFT' });
  assert.ok(tabHash.includes('tab=ledger') && tabHash.includes('q=MSFT'));
  const tabParsed = parseAnalyticsHashParams(tabHash);
  assert.strictEqual(tabParsed.tab, 'ledger');
  assert.strictEqual(tabParsed.searchQuery, 'MSFT');
  assert.strictEqual(parseAnalyticsHashParams('#/analytics?tab=invalid').tab, 'overview');
  assert.strictEqual(countActiveAnalyticsFilters({ searchQuery: 'MSFT' }), 0);

  console.log('ALL P/L ANALYTICS BVA TESTS PASSED!');
})();
