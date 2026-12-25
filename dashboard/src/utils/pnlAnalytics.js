/**
 * pnlAnalytics.js
 * Pure calculation, filtering, aggregation, sorting, and CSV export helpers
 * for the Profit & Loss (P/L) Analytics page (HOM-661 / HOM-662).
 */

const NY_DATE_FORMATTER = new Intl.DateTimeFormat('en-CA', {
  timeZone: 'America/New_York',
  year: 'numeric',
  month: '2-digit',
  day: '2-digit',
});

export function toNyDateString(input) {
  if (!input) return null;
  const d = input instanceof Date ? input : new Date(input);
  if (Number.isNaN(d.getTime())) return null;
  return NY_DATE_FORMATTER.format(d); // YYYY-MM-DD
}

export function normalizeSymbol(symbol) {
  const s = String(symbol || '').trim().toUpperCase();
  if (!s) return '';
  return s.includes('.') ? s : `US.${s}`;
}

export function getTradeNetPnl(trade) {
  const val = Number(trade?.net_realized_pnl_usd ?? trade?.realized_pnl_usd ?? 0);
  return Number.isFinite(val) ? val : 0;
}

export function getTradeNetPnlPct(trade) {
  const val = Number(trade?.net_realized_pnl_pct ?? trade?.realized_pnl_pct ?? 0);
  return Number.isFinite(val) ? val : 0;
}

export function getTradeEntryPrice(trade) {
  const side = String(trade?.side || 'LONG').toUpperCase();
  const raw = side === 'SHORT' ? trade?.sell_price : trade?.buy_price;
  const val = Number(raw ?? 0);
  return Number.isFinite(val) ? val : 0;
}

export function getTradeExitPrice(trade) {
  const side = String(trade?.side || 'LONG').toUpperCase();
  const raw = side === 'SHORT' ? trade?.buy_price : trade?.sell_price;
  const val = Number(raw ?? 0);
  return Number.isFinite(val) ? val : 0;
}

export function getTradeMode(trade) {
  const raw = String(trade?.trading_mode ?? '').trim().toUpperCase();
  if (raw === 'SWING') return 'SWING';
  if (raw === 'DAY') return 'DAY';
  return 'UNKNOWN';
}

export function getTradeSourceCategory(trade) {
  if (trade?.source_category) {
    const cat = String(trade.source_category).trim().toUpperCase();
    if (cat === 'MANUAL' || cat === 'AUTOMATED') return cat;
  }
  const src = String(trade?.source || '').toUpperCase();
  return src.includes('MANUAL') || src.includes('MOOMOO_SYNC') ? 'MANUAL' : 'AUTOMATED';
}

export function getTradeExitTrigger(trade) {
  if (trade?.exit_trigger) return String(trade.exit_trigger);
  const src = String(trade?.source || '').toUpperCase();
  const msg = String(trade?.message || '').toUpperCase();
  if (src.includes('CHANDELIER') || msg.includes('CHANDELIER') || src.includes('TRAILING') || msg.includes('TRAILING')) {
    return 'Chandelier Trailing Stop';
  }
  if (src.includes('TAKE_PROFIT') || msg.includes('TAKE PROFIT') || msg.includes('TP1') || msg.includes('TP2')) {
    return 'Take Profit';
  }
  if (src.includes('STOP_LOSS') || msg.includes('STOP LOSS')) {
    return 'Stop Loss';
  }
  if (src.includes('EARLY_EXIT') || msg.includes('EARLY THREAT')) {
    return 'Early Threat Exit';
  }
  if (src.includes('MANUAL') || msg.includes('MANUAL')) {
    return 'Manual Exit';
  }
  if (src.includes('RECONCILED')) {
    return 'Broker Reconciled';
  }
  return 'Agent Exit';
}

export function getDateRangeBounds(preset = 'ALL', customStart = '', customEnd = '', now = new Date()) {
  const normalizedPreset = String(preset || 'ALL').trim().toUpperCase();
  const todayStr = toNyDateString(now);

  if (normalizedPreset === 'ALL' || !todayStr) {
    return { start: null, end: null, invalid: false };
  }

  if (normalizedPreset === 'TODAY') {
    return { start: todayStr, end: todayStr, invalid: false };
  }

  const [y, m, d] = todayStr.split('-').map(Number);
  const baseUtc = new Date(Date.UTC(y, m - 1, d));

  if (normalizedPreset === '7D') {
    const startDt = new Date(baseUtc);
    startDt.setUTCDate(startDt.getUTCDate() - 6);
    return { start: startDt.toISOString().slice(0, 10), end: todayStr, invalid: false };
  }

  if (normalizedPreset === '30D') {
    const startDt = new Date(baseUtc);
    startDt.setUTCDate(startDt.getUTCDate() - 29);
    return { start: startDt.toISOString().slice(0, 10), end: todayStr, invalid: false };
  }

  if (normalizedPreset === 'MTD') {
    return { start: `${todayStr.slice(0, 7)}-01`, end: todayStr, invalid: false };
  }

  if (normalizedPreset === 'YTD') {
    return { start: `${todayStr.slice(0, 4)}-01-01`, end: todayStr, invalid: false };
  }

  if (normalizedPreset === 'CUSTOM') {
    const s = customStart ? String(customStart).trim().slice(0, 10) : null;
    const e = customEnd ? String(customEnd).trim().slice(0, 10) : null;
    if (s && e && s > e) {
      return { start: s, end: e, invalid: true };
    }
    return { start: s, end: e, invalid: false };
  }

  return { start: null, end: null, invalid: false };
}

export function filterTrades(trades = [], filters = {}, now = new Date()) {
  if (!Array.isArray(trades) || trades.length === 0) return [];

  const {
    datePreset = 'ALL',
    customStart = '',
    customEnd = '',
    symbols = [],
    mode = 'ALL',
    source = 'ALL',
    outcome = 'ALL',
    side = 'ALL',
    exitTrigger = 'ALL',
  } = filters;

  const bounds = getDateRangeBounds(datePreset, customStart, customEnd, now);
  if (bounds.invalid) return [];

  const symbolSet = new Set(
    (Array.isArray(symbols) ? symbols : [])
      .map((s) => normalizeSymbol(s))
      .filter(Boolean)
  );
  const modeFilter = String(mode || 'ALL').trim().toUpperCase();
  const sourceFilter = String(source || 'ALL').trim().toUpperCase();
  const outcomeFilter = String(outcome || 'ALL').trim().toUpperCase();
  const sideFilter = String(side || 'ALL').trim().toUpperCase();
  const exitTriggerFilter = String(exitTrigger || 'ALL').trim();

  return trades.filter((t) => {
    // 1. Date range filter (by NY exit date)
    if (bounds.start || bounds.end) {
      const exitNy = toNyDateString(t?.exit_date || t?.entry_date);
      if (!exitNy) return false;
      if (bounds.start && exitNy < bounds.start) return false;
      if (bounds.end && exitNy > bounds.end) return false;
    }

    // 2. Symbol multi-select filter
    if (symbolSet.size > 0) {
      const tradeSym = normalizeSymbol(t?.symbol);
      if (!symbolSet.has(tradeSym)) return false;
    }

    // 3. Mode filter (DAY / SWING)
    if (modeFilter !== 'ALL') {
      if (getTradeMode(t) !== modeFilter) return false;
    }

    // 4. Source filter (AUTOMATED / MANUAL)
    if (sourceFilter !== 'ALL') {
      if (getTradeSourceCategory(t) !== sourceFilter) return false;
    }

    // 5. Outcome filter (WINNERS / LOSERS)
    if (outcomeFilter === 'WINNERS' || outcomeFilter === 'WIN') {
      if (getTradeNetPnl(t) <= 0) return false;
    } else if (outcomeFilter === 'LOSERS' || outcomeFilter === 'LOSS') {
      if (getTradeNetPnl(t) >= 0) return false;
    }

    // 6. Side filter (LONG / SHORT; missing side defaults to LONG)
    if (sideFilter !== 'ALL') {
      const tradeSide = String(t?.side || 'LONG').trim().toUpperCase();
      if (tradeSide !== sideFilter) return false;
    }

    // 7. Exit trigger filter
    if (exitTriggerFilter && exitTriggerFilter.toUpperCase() !== 'ALL') {
      if (getTradeExitTrigger(t) !== exitTriggerFilter) return false;
    }

    return true;
  });
}

export function computeKpis(trades = [], unrealizedData = {}) {
  const list = Array.isArray(trades) ? trades : [];
  let netRealizedPnl = 0;
  let totalCostBasis = 0;
  let totalFees = 0;
  let grossProfit = 0;
  let grossLoss = 0;
  let winnersCount = 0;
  let losersCount = 0;
  let evenCount = 0;

  for (const t of list) {
    const net = getTradeNetPnl(t);
    const cost = Number(t?.total_cost || 0);
    const fees = Number(t?.fees_usd || 0);
    netRealizedPnl += net;
    if (Number.isFinite(cost) && cost > 0) totalCostBasis += cost;
    if (Number.isFinite(fees) && fees > 0) totalFees += fees;

    if (net > 0) {
      winnersCount += 1;
      grossProfit += net;
    } else if (net < 0) {
      losersCount += 1;
      grossLoss += Math.abs(net);
    } else {
      evenCount += 1;
    }
  }

  const totalTrades = list.length;
  const grossRealizedPnl = netRealizedPnl + totalFees;
  const feeDragPct = totalCostBasis > 0 ? (totalFees / totalCostBasis) * 100 : 0;
  const netRealizedPnlPct = totalCostBasis > 0 ? (netRealizedPnl / totalCostBasis) * 100 : 0;
  const winRate = totalTrades > 0 ? (winnersCount / totalTrades) * 100 : 0;
  const profitFactor =
    grossLoss > 0 ? grossProfit / grossLoss : grossProfit > 0 ? Infinity : 0;
  const avgWin = winnersCount > 0 ? grossProfit / winnersCount : 0;
  const avgLoss = losersCount > 0 ? grossLoss / losersCount : 0;
  const riskRewardRatio =
    avgLoss > 0 ? avgWin / avgLoss : avgWin > 0 ? Infinity : 0;

  const unrealizedPnl = Number(
    unrealizedData?.total_net_pl ?? unrealizedData?.total_unrealized_pl ?? 0
  );
  const unrealizedPnlPct = Number(
    unrealizedData?.total_net_pl_pct ?? unrealizedData?.total_pl_pct ?? 0
  );
  const openPositionsCount = Number(unrealizedData?.position_count ?? 0);

  return {
    grossRealizedPnl: Number(grossRealizedPnl.toFixed(2)),
    netRealizedPnl: Number(netRealizedPnl.toFixed(2)),
    netRealizedPnlPct: Number(netRealizedPnlPct.toFixed(2)),
    totalCostBasis: Number(totalCostBasis.toFixed(2)),
    feeDragPct: Number(feeDragPct.toFixed(2)),
    unrealizedPnl: Number.isFinite(unrealizedPnl) ? Number(unrealizedPnl.toFixed(2)) : 0,
    unrealizedPnlPct: Number.isFinite(unrealizedPnlPct) ? Number(unrealizedPnlPct.toFixed(2)) : 0,
    openPositionsCount: Number.isFinite(openPositionsCount) ? openPositionsCount : 0,
    winRate: Number(winRate.toFixed(1)),
    profitFactor: Number.isFinite(profitFactor) ? Number(profitFactor.toFixed(2)) : profitFactor,
    avgWin: Number(avgWin.toFixed(2)),
    avgLoss: Number(avgLoss.toFixed(2)),
    riskRewardRatio: Number.isFinite(riskRewardRatio) ? Number(riskRewardRatio.toFixed(2)) : riskRewardRatio,
    totalTrades,
    winnersCount,
    losersCount,
    evenCount,
    grossProfit: Number(grossProfit.toFixed(2)),
    grossLoss: Number(grossLoss.toFixed(2)),
    totalFees: Number(totalFees.toFixed(2)),
  };
}

export function buildEquityCurve(trades = []) {
  if (!Array.isArray(trades) || trades.length === 0) return [];

  const sorted = [...trades].sort((a, b) => {
    const rawA = new Date(a?.exit_date || a?.entry_date || 0).getTime();
    const rawB = new Date(b?.exit_date || b?.entry_date || 0).getTime();
    const ta = Number.isFinite(rawA) ? rawA : 0;
    const tb = Number.isFinite(rawB) ? rawB : 0;
    if (ta !== tb) return ta - tb;
    return String(a?.id || '').localeCompare(String(b?.id || ''));
  });

  let cumulative = 0;
  let lastTs = 0;
  return sorted.map((t, idx) => {
    const net = getTradeNetPnl(t);
    cumulative = Number((cumulative + net).toFixed(2));
    const rawMs = new Date(t?.exit_date || t?.entry_date || 0).getTime();
    let tsSec = Number.isFinite(rawMs) && rawMs > 0 ? Math.floor(rawMs / 1000) : 1700000000 + idx;
    if (tsSec <= lastTs) {
      tsSec = lastTs + 1;
    }
    lastTs = tsSec;

    return {
      time: tsSec,
      value: cumulative,
      tradePnl: Number(net.toFixed(2)),
      symbol: t?.symbol || '',
      dateLabel: toNyDateString(t?.exit_date || t?.entry_date) || '',
    };
  });
}

export function buildPeriodPnlSeries(trades = [], granularity = 'daily') {
  if (!Array.isArray(trades) || trades.length === 0) return [];
  const isMonthly = String(granularity).toLowerCase() === 'monthly';
  const map = new Map();

  for (const t of trades) {
    const nyDate = toNyDateString(t?.exit_date || t?.entry_date);
    if (!nyDate) continue;
    const key = isMonthly ? nyDate.slice(0, 7) : nyDate;
    const net = getTradeNetPnl(t);
    const cur = map.get(key) || { period: key, pnl: 0, tradesCount: 0, wins: 0, losses: 0 };
    cur.pnl = Number((cur.pnl + net).toFixed(2));
    cur.tradesCount += 1;
    if (net > 0) cur.wins += 1;
    else if (net < 0) cur.losses += 1;
    map.set(key, cur);
  }

  return Array.from(map.values()).sort((a, b) => a.period.localeCompare(b.period));
}

export function buildSymbolPnlRanking(trades = []) {
  if (!Array.isArray(trades) || trades.length === 0) return [];
  const map = new Map();

  for (const t of trades) {
    const sym = normalizeSymbol(t?.symbol) || 'UNKNOWN';
    const net = getTradeNetPnl(t);
    const cur = map.get(sym) || { symbol: sym, pnl: 0, tradesCount: 0, wins: 0 };
    cur.pnl = Number((cur.pnl + net).toFixed(2));
    cur.tradesCount += 1;
    if (net > 0) cur.wins += 1;
    map.set(sym, cur);
  }

  return Array.from(map.values()).sort((a, b) => b.pnl - a.pnl);
}

export function splitTopWorstSymbols(ranking = [], limit = 5) {
  if (!Array.isArray(ranking) || ranking.length === 0) {
    return { top: [], worst: [], hasSplit: false };
  }
  const safeLimit = Math.max(1, Math.floor(Number(limit) || 5));
  if (ranking.length <= safeLimit * 2) {
    return { top: ranking, worst: [], hasSplit: false };
  }
  return {
    top: ranking.slice(0, safeLimit),
    worst: ranking.slice(-safeLimit),
    hasSplit: true,
  };
}

export function buildExitTriggerBreakdown(trades = []) {
  if (!Array.isArray(trades) || trades.length === 0) return [];
  const map = new Map();

  for (const t of trades) {
    const trigger = getTradeExitTrigger(t);
    const net = getTradeNetPnl(t);
    const cur = map.get(trigger) || { trigger, count: 0, pnl: 0, wins: 0, losses: 0 };
    cur.count += 1;
    cur.pnl = Number((cur.pnl + net).toFixed(2));
    if (net > 0) cur.wins += 1;
    else if (net < 0) cur.losses += 1;
    map.set(trigger, cur);
  }

  return Array.from(map.values()).sort((a, b) => b.count - a.count);
}

export function parseHoldDurationSeconds(durationStr) {
  if (!durationStr || typeof durationStr !== 'string') return 0;
  let total = 0;
  const dMatch = durationStr.match(/(\d+)\s*d/i);
  const hMatch = durationStr.match(/(\d+)\s*h/i);
  const mMatch = durationStr.match(/(\d+)\s*m/i);
  const sMatch = durationStr.match(/(\d+)\s*s/i);
  if (dMatch) total += Number(dMatch[1]) * 86400;
  if (hMatch) total += Number(hMatch[1]) * 3600;
  if (mMatch) total += Number(mMatch[1]) * 60;
  if (sMatch) total += Number(sMatch[1]);
  return total;
}

export function sortTrades(trades = [], sortBy = 'exit_date', sortDir = 'desc') {
  if (!Array.isArray(trades)) return [];
  const dir = String(sortDir).toLowerCase() === 'asc' ? 1 : -1;

  return [...trades].sort((a, b) => {
    let va;
    let vb;
    switch (sortBy) {
      case 'symbol':
        va = String(a?.symbol || '');
        vb = String(b?.symbol || '');
        return va.localeCompare(vb) * dir;
      case 'trading_mode':
        va = getTradeMode(a);
        vb = getTradeMode(b);
        return va.localeCompare(vb) * dir;
      case 'source':
        va = String(a?.source || '');
        vb = String(b?.source || '');
        return va.localeCompare(vb) * dir;
      case 'entry_price':
        return (getTradeEntryPrice(a) - getTradeEntryPrice(b)) * dir;
      case 'exit_price':
        return (getTradeExitPrice(a) - getTradeExitPrice(b)) * dir;
      case 'quantity':
        return (Number(a?.quantity || 0) - Number(b?.quantity || 0)) * dir;
      case 'hold_duration':
        return (parseHoldDurationSeconds(a?.hold_duration) - parseHoldDurationSeconds(b?.hold_duration)) * dir;
      case 'fees_usd': {
        const fa = Number(a?.fees_usd);
        const fb = Number(b?.fees_usd);
        const safeA = Number.isFinite(fa) ? fa : 0;
        const safeB = Number.isFinite(fb) ? fb : 0;
        return (safeA - safeB) * dir;
      }
      case 'net_realized_pnl_usd':
        return (getTradeNetPnl(a) - getTradeNetPnl(b)) * dir;
      case 'net_realized_pnl_pct':
        return (getTradeNetPnlPct(a) - getTradeNetPnlPct(b)) * dir;
      case 'exit_trigger':
        va = getTradeExitTrigger(a);
        vb = getTradeExitTrigger(b);
        return va.localeCompare(vb) * dir;
      case 'exit_date':
      default: {
        const ta = new Date(a?.exit_date || a?.entry_date || 0).getTime();
        const tb = new Date(b?.exit_date || b?.entry_date || 0).getTime();
        return (ta - tb) * dir;
      }
    }
  });
}

function escapeCsvCell(value) {
  const str = value === null || value === undefined ? '' : String(value);
  if (str.includes('"') || str.includes(',') || str.includes('\n') || str.includes('\r')) {
    return `"${str.replace(/"/g, '""')}"`;
  }
  return str;
}

export function tradesToCsv(trades = []) {
  const headers = [
    'Date/Time',
    'Symbol',
    'Side',
    'Mode',
    'Source',
    'Entry Price',
    'Exit Price',
    'Qty',
    'Hold Duration',
    'Fees ($)',
    'Net P/L ($)',
    'Net P/L (%)',
    'Exit Trigger',
  ];

  const rows = (Array.isArray(trades) ? trades : []).map((t) => [
    t?.exit_date || t?.entry_date || '',
    t?.symbol || '',
    t?.side || 'LONG',
    getTradeMode(t),
    getTradeSourceCategory(t) === 'MANUAL' ? 'Manual Moomoo' : (t?.source || 'Automated'),
    getTradeEntryPrice(t).toFixed(2),
    getTradeExitPrice(t).toFixed(2),
    Number(t?.quantity || 0),
    t?.hold_duration || '-',
    Number(t?.fees_usd || 0).toFixed(2),
    getTradeNetPnl(t).toFixed(2),
    getTradeNetPnlPct(t).toFixed(2),
    getTradeExitTrigger(t),
  ]);

  return [headers, ...rows]
    .map((row) => row.map(escapeCsvCell).join(','))
    .join('\n');
}

const VALID_DATE_PRESETS = new Set(['TODAY', '7D', '30D', 'MTD', 'YTD', 'ALL', 'CUSTOM']);
const VALID_MODES = new Set(['ALL', 'DAY', 'SWING']);
const VALID_SOURCES = new Set(['ALL', 'AUTOMATED', 'MANUAL']);
const VALID_OUTCOMES = new Set(['ALL', 'WINNERS', 'LOSERS']);
const VALID_SIDES = new Set(['ALL', 'LONG', 'SHORT']);
const VALID_GRANULARITIES = new Set(['daily', 'monthly']);
const VALID_TABS = new Set(['overview', 'attribution', 'ledger']);

export const DEFAULT_ANALYTICS_FILTERS = {
  datePreset: 'ALL',
  customStart: '',
  customEnd: '',
  symbols: [],
  mode: 'ALL',
  source: 'ALL',
  outcome: 'ALL',
  side: 'ALL',
  exitTrigger: 'ALL',
  periodGranularity: 'daily',
  tab: 'overview',
  searchQuery: '',
};

export function parseAnalyticsHashParams(hash = '') {
  const result = { ...DEFAULT_ANALYTICS_FILTERS, symbols: [] };
  if (typeof hash !== 'string' || !hash) return result;

  const qIdx = hash.indexOf('?');
  if (qIdx === -1) return result;

  const routePart = hash.slice(0, qIdx).replace(/^#\/?/, '').trim().toLowerCase();
  if (routePart !== 'analytics') return result;

  let params;
  try {
    params = new URLSearchParams(hash.slice(qIdx + 1));
  } catch {
    return result;
  }

  const preset = String(params.get('range') || '').trim().toUpperCase();
  if (VALID_DATE_PRESETS.has(preset)) result.datePreset = preset;

  const start = String(params.get('start') || '').trim().slice(0, 10);
  if (/^\d{4}-\d{2}-\d{2}$/.test(start)) result.customStart = start;

  const end = String(params.get('end') || '').trim().slice(0, 10);
  if (/^\d{4}-\d{2}-\d{2}$/.test(end)) result.customEnd = end;

  const symsRaw = String(params.get('symbols') || '').trim();
  if (symsRaw) {
    result.symbols = Array.from(
      new Set(
        symsRaw
          .split(',')
          .map((s) => normalizeSymbol(s))
          .filter(Boolean)
      )
    );
  }

  const mode = String(params.get('mode') || '').trim().toUpperCase();
  if (VALID_MODES.has(mode)) result.mode = mode;

  const source = String(params.get('source') || '').trim().toUpperCase();
  if (VALID_SOURCES.has(source)) result.source = source;

  const outcome = String(params.get('outcome') || '').trim().toUpperCase();
  if (VALID_OUTCOMES.has(outcome)) result.outcome = outcome;

  const side = String(params.get('side') || '').trim().toUpperCase();
  if (VALID_SIDES.has(side)) result.side = side;

  const exitTrigger = String(params.get('exit') || '').trim();
  if (exitTrigger && exitTrigger.toUpperCase() !== 'ALL') {
    result.exitTrigger = exitTrigger;
  }

  const gran = String(params.get('period') || '').trim().toLowerCase();
  if (VALID_GRANULARITIES.has(gran)) result.periodGranularity = gran;

  const tab = String(params.get('tab') || '').trim().toLowerCase();
  if (VALID_TABS.has(tab)) result.tab = tab;

  const q = String(params.get('q') || '').trim();
  if (q) result.searchQuery = q;

  return result;
}

export function serializeAnalyticsHashParams(filters = {}, existingHash = '#/analytics') {
  const safeHash = typeof existingHash === 'string' && existingHash ? existingHash : '#/analytics';
  const qIdx = safeHash.indexOf('?');
  const baseRoute = (qIdx === -1 ? safeHash : safeHash.slice(0, qIdx)).replace(/\/+$/, '') || '#/analytics';
  const normalizedRoute = baseRoute.replace(/^#\/?/, '').trim().toLowerCase();
  if (normalizedRoute !== 'analytics') return safeHash;

  const params = new URLSearchParams();
  const preset = String(filters.datePreset || 'ALL').trim().toUpperCase();
  if (VALID_DATE_PRESETS.has(preset) && preset !== 'ALL') {
    params.set('range', preset);
  }
  if (preset === 'CUSTOM') {
    if (filters.customStart) params.set('start', String(filters.customStart).trim().slice(0, 10));
    if (filters.customEnd) params.set('end', String(filters.customEnd).trim().slice(0, 10));
  }
  if (Array.isArray(filters.symbols) && filters.symbols.length > 0) {
    const cleanSyms = Array.from(
      new Set(filters.symbols.map((s) => normalizeSymbol(s)).filter(Boolean))
    );
    if (cleanSyms.length > 0) params.set('symbols', cleanSyms.join(','));
  }
  const mode = String(filters.mode || 'ALL').trim().toUpperCase();
  if (VALID_MODES.has(mode) && mode !== 'ALL') params.set('mode', mode);

  const source = String(filters.source || 'ALL').trim().toUpperCase();
  if (VALID_SOURCES.has(source) && source !== 'ALL') params.set('source', source);

  const outcome = String(filters.outcome || 'ALL').trim().toUpperCase();
  if (VALID_OUTCOMES.has(outcome) && outcome !== 'ALL') params.set('outcome', outcome);

  const side = String(filters.side || 'ALL').trim().toUpperCase();
  if (VALID_SIDES.has(side) && side !== 'ALL') params.set('side', side);

  const exitTrigger = String(filters.exitTrigger || 'ALL').trim();
  if (exitTrigger && exitTrigger.toUpperCase() !== 'ALL') params.set('exit', exitTrigger);

  const gran = String(filters.periodGranularity || 'daily').trim().toLowerCase();
  if (VALID_GRANULARITIES.has(gran) && gran !== 'daily') params.set('period', gran);

  const tab = String(filters.tab || 'overview').trim().toLowerCase();
  if (VALID_TABS.has(tab) && tab !== 'overview') params.set('tab', tab);

  const q = String(filters.searchQuery || '').trim();
  if (q) params.set('q', q);

  const qs = params.toString();
  return qs ? `#/analytics?${qs}` : '#/analytics';
}

export function countActiveAnalyticsFilters(filters = {}) {
  let count = 0;
  const preset = String(filters.datePreset || 'ALL').trim().toUpperCase();
  if (preset && preset !== 'ALL') count += 1;
  if (Array.isArray(filters.symbols) && filters.symbols.length > 0) count += 1;
  if (String(filters.mode || 'ALL').trim().toUpperCase() !== 'ALL') count += 1;
  if (String(filters.source || 'ALL').trim().toUpperCase() !== 'ALL') count += 1;
  if (String(filters.outcome || 'ALL').trim().toUpperCase() !== 'ALL') count += 1;
  if (String(filters.side || 'ALL').trim().toUpperCase() !== 'ALL') count += 1;
  const exitTrigger = String(filters.exitTrigger || 'ALL').trim();
  if (exitTrigger && exitTrigger.toUpperCase() !== 'ALL') count += 1;
  return count;
}

export function formatDurationSeconds(seconds) {
  const sec = Math.max(0, Math.floor(Number(seconds) || 0));
  if (sec === 0) return '—';
  const d = Math.floor(sec / 86400);
  const h = Math.floor((sec % 86400) / 3600);
  const m = Math.floor((sec % 3600) / 60);
  if (d > 0) return h > 0 ? `${d}d ${h}h` : `${d}d`;
  if (h > 0) return m > 0 ? `${h}h ${m}m` : `${h}h`;
  if (m > 0) return `${m}m`;
  return `${sec}s`;
}

export function buildDrawdownCurve(equityCurve = []) {
  if (!Array.isArray(equityCurve) || equityCurve.length === 0) return [];
  let peak = 0;
  return equityCurve.map((pt) => {
    const val = Number.isFinite(Number(pt?.value)) ? Number(pt.value) : 0;
    if (val > peak) peak = val;
    const drawdown = Number((val - peak).toFixed(2)); // <= 0
    return {
      time: pt.time,
      value: drawdown,
      peak: Number(peak.toFixed(2)),
      equity: Number(val.toFixed(2)),
      dateLabel: pt.dateLabel || '',
      symbol: pt.symbol || '',
    };
  });
}

export function computeExtendedMetrics(trades = []) {
  if (!Array.isArray(trades) || trades.length === 0) {
    return {
      expectancy: 0,
      maxDrawdownUsd: 0,
      maxDrawdownPct: 0,
      bestTrade: null,
      worstTrade: null,
      avgHoldWinSec: 0,
      avgHoldLossSec: 0,
      maxWinStreak: 0,
      maxLossStreak: 0,
      currentStreakType: 'NONE',
      currentStreakCount: 0,
    };
  }

  const sorted = [...trades].sort((a, b) => {
    const rawA = new Date(a?.exit_date || a?.entry_date || 0).getTime();
    const rawB = new Date(b?.exit_date || b?.entry_date || 0).getTime();
    const ta = Number.isFinite(rawA) ? rawA : 0;
    const tb = Number.isFinite(rawB) ? rawB : 0;
    if (ta !== tb) return ta - tb;
    return String(a?.id || '').localeCompare(String(b?.id || ''));
  });

  let totalNet = 0;
  let totalCostBasis = 0;
  let bestTrade = null;
  let worstTrade = null;
  let winHoldSum = 0;
  let winHoldCount = 0;
  let lossHoldSum = 0;
  let lossHoldCount = 0;

  let curWinStreak = 0;
  let curLossStreak = 0;
  let maxWinStreak = 0;
  let maxLossStreak = 0;
  let currentStreakType = 'NONE';
  let currentStreakCount = 0;

  let cumulative = 0;
  let peak = 0;
  let maxDrawdownUsd = 0;

  for (const t of sorted) {
    const net = getTradeNetPnl(t);
    const cost = Number(t?.total_cost || 0);
    const holdSec = parseHoldDurationSeconds(t?.hold_duration);
    totalNet += net;
    if (Number.isFinite(cost) && cost > 0) totalCostBasis += cost;

    cumulative += net;
    if (cumulative > peak) peak = cumulative;
    const dd = peak - cumulative;
    if (dd > maxDrawdownUsd) maxDrawdownUsd = dd;

    if (!bestTrade || net > bestTrade.pnl) {
      bestTrade = { symbol: normalizeSymbol(t?.symbol) || t?.symbol || '—', pnl: Number(net.toFixed(2)), id: t?.id || '' };
    }
    if (!worstTrade || net < worstTrade.pnl) {
      worstTrade = { symbol: normalizeSymbol(t?.symbol) || t?.symbol || '—', pnl: Number(net.toFixed(2)), id: t?.id || '' };
    }

    if (net > 0) {
      if (holdSec > 0) {
        winHoldSum += holdSec;
        winHoldCount += 1;
      }
      curWinStreak += 1;
      curLossStreak = 0;
      if (curWinStreak > maxWinStreak) maxWinStreak = curWinStreak;
      currentStreakType = 'WIN';
      currentStreakCount = curWinStreak;
    } else if (net < 0) {
      if (holdSec > 0) {
        lossHoldSum += holdSec;
        lossHoldCount += 1;
      }
      curLossStreak += 1;
      curWinStreak = 0;
      if (curLossStreak > maxLossStreak) maxLossStreak = curLossStreak;
      currentStreakType = 'LOSS';
      currentStreakCount = curLossStreak;
    } else {
      curWinStreak = 0;
      curLossStreak = 0;
      currentStreakType = 'EVEN';
      currentStreakCount = 0;
    }
  }

  const expectancy = totalNet / sorted.length;
  const maxDrawdownPct = totalCostBasis > 0 ? (maxDrawdownUsd / totalCostBasis) * 100 : 0;

  return {
    expectancy: Number(expectancy.toFixed(2)),
    maxDrawdownUsd: Number((-maxDrawdownUsd).toFixed(2)), // negative or 0
    maxDrawdownPct: Number((-maxDrawdownPct).toFixed(2)), // negative or 0
    bestTrade,
    worstTrade,
    avgHoldWinSec: winHoldCount > 0 ? Math.round(winHoldSum / winHoldCount) : 0,
    avgHoldLossSec: lossHoldCount > 0 ? Math.round(lossHoldSum / lossHoldCount) : 0,
    maxWinStreak,
    maxLossStreak,
    currentStreakType,
    currentStreakCount,
  };
}

export function buildDimensionBreakdown(trades = [], dimension = 'mode') {
  if (!Array.isArray(trades) || trades.length === 0) return [];
  const map = new Map();

  for (const t of trades) {
    let key = 'UNKNOWN';
    if (dimension === 'mode') {
      key = getTradeMode(t);
    } else if (dimension === 'side') {
      key = String(t?.side || 'LONG').trim().toUpperCase() || 'LONG';
    } else if (dimension === 'source') {
      key = getTradeSourceCategory(t) === 'MANUAL' ? 'Manual' : 'Auto';
    }

    const net = getTradeNetPnl(t);
    const feesRaw = Number(t?.fees_usd);
    const fees = Number.isFinite(feesRaw) && feesRaw > 0 ? feesRaw : 0;
    const costRaw = Number(t?.total_cost);
    const cost = Number.isFinite(costRaw) && costRaw > 0 ? costRaw : 0;

    const cur = map.get(key) || {
      key,
      tradesCount: 0,
      wins: 0,
      losses: 0,
      even: 0,
      pnl: 0,
      fees: 0,
      costBasis: 0,
    };
    cur.tradesCount += 1;
    cur.pnl += net;
    cur.fees += fees;
    cur.costBasis += cost;
    if (net > 0) cur.wins += 1;
    else if (net < 0) cur.losses += 1;
    else cur.even += 1;
    map.set(key, cur);
  }

  return Array.from(map.values())
    .map((item) => ({
      key: item.key,
      tradesCount: item.tradesCount,
      wins: item.wins,
      losses: item.losses,
      even: item.even,
      winRate: item.tradesCount > 0 ? Number(((item.wins / item.tradesCount) * 100).toFixed(1)) : 0,
      pnl: Number(item.pnl.toFixed(2)),
      fees: Number(item.fees.toFixed(2)),
      feeDragPct: item.costBasis > 0 ? Number(((item.fees / item.costBasis) * 100).toFixed(2)) : 0,
    }))
    .sort((a, b) => b.pnl - a.pnl);
}

export function searchTrades(trades = [], query = '') {
  if (!Array.isArray(trades) || trades.length === 0) return [];
  const needle = String(query || '').trim().toLowerCase();
  if (!needle) return trades;

  return trades.filter((t) => {
    const td =
      t?.thesis_detail && typeof t.thesis_detail === 'object' && !Array.isArray(t.thesis_detail)
        ? t.thesis_detail
        : null;
    const haystack = [
      t?.symbol,
      t?.side,
      t?.id,
      t?.entry_order_id,
      t?.exit_order_id,
      t?.source,
      getTradeExitTrigger(t),
      t?.thesis,
      t?.trade_rationale,
      t?.executive_summary,
      td?.thesis,
      td?.trade_rationale,
      td?.executive_summary,
    ]
      .filter(Boolean)
      .join(' ')
      .toLowerCase();
    return haystack.includes(needle);
  });
}
