/**
 * Pure helper utilities for Phase 3 Backtest UI page.
 * Kept framework-free so Node can import and unit-test them directly.
 */

export const MAX_DATE_RANGE_DAYS = 90;
export const MAX_FETCH_LIMIT = 50;

function toFiniteNumber(value) {
  if (value === null || value === undefined || typeof value === 'boolean') return null;
  if (typeof value === 'string' && !value.trim()) return null;
  const num = Number(value);
  return Number.isFinite(num) ? num : null;
}

function parseIsoDateUtcMs(dateStr) {
  if (typeof dateStr !== 'string' || !/^\d{4}-\d{2}-\d{2}$/.test(dateStr.trim())) return null;
  const ms = Date.parse(`${dateStr.trim()}T00:00:00Z`);
  if (!Number.isFinite(ms)) return null;
  const roundTrip = new Date(ms).toISOString().slice(0, 10);
  return roundTrip === dateStr.trim() ? ms : null;
}

/**
 * Validates form values and builds a strict payload for POST /api/backtest/run.
 * Returns `{ payload, error }`.
 */
export function buildBacktestPayload(form = {}) {
  const fromDate = String(form.from_date || '').trim();
  const toDate = String(form.to_date || '').trim();
  const fromMs = parseIsoDateUtcMs(fromDate);
  const toMs = parseIsoDateUtcMs(toDate);

  if (fromMs === null || toMs === null) {
    return { payload: null, error: 'Dates must be valid YYYY-MM-DD values.' };
  }
  if (fromMs > toMs) {
    return { payload: null, error: 'Start date must be on or before end date.' };
  }
  const spanDays = Math.round((toMs - fromMs) / 86400000);
  if (spanDays > MAX_DATE_RANGE_DAYS) {
    return { payload: null, error: `Date range (${spanDays} days) exceeds maximum (${MAX_DATE_RANGE_DAYS} days).` };
  }

  const source = String(form.source || 'orders').trim().toLowerCase();
  if (source !== 'orders' && source !== 'candidates') {
    return { payload: null, error: 'Source must be orders or candidates.' };
  }

  const tradingMode = String(form.trading_mode || 'ALL').trim().toUpperCase();
  if (!['ALL', 'DAY', 'SWING'].includes(tradingMode)) {
    return { payload: null, error: 'Trading mode must be ALL, DAY, or SWING.' };
  }

  const interval = String(form.interval || (tradingMode === 'SWING' ? 'day' : '15m')).trim().toLowerCase();
  if (!['1m', '5m', '15m', 'day'].includes(interval)) {
    return { payload: null, error: 'Interval must be 1m, 5m, 15m, or day.' };
  }
  if (tradingMode === 'DAY' && interval === 'day') {
    return { payload: null, error: 'DAY mode cannot use daily bars (no intraday post-entry bars).' };
  }

  const slPct = toFiniteNumber(form.sl_pct);
  if (slPct === null || slPct <= 0 || slPct >= 1) {
    return { payload: null, error: 'Stop-loss fraction must be between 0 and 1 (exclusive).' };
  }

  const tpPct = toFiniteNumber(form.tp_pct);
  if (tpPct === null || tpPct <= 0 || tpPct >= 1) {
    return { payload: null, error: 'Take-profit fraction must be between 0 and 1 (exclusive).' };
  }

  const slippageBps = toFiniteNumber(form.slippage_bps ?? 0);
  if (slippageBps === null || slippageBps < 0 || slippageBps >= 10000) {
    return { payload: null, error: 'Slippage (bps) must be in [0, 10000).' };
  }

  let minRvol = null;
  if (form.min_rvol !== '' && form.min_rvol !== null && form.min_rvol !== undefined) {
    const parsedRvol = toFiniteNumber(form.min_rvol);
    if (parsedRvol === null || parsedRvol < 0) {
      return { payload: null, error: 'Min RVOL must be a non-negative number.' };
    }
    minRvol = parsedRvol;
  }

  const maxNewFetchesRaw = toFiniteNumber(form.max_new_fetches ?? 20);
  if (
    maxNewFetchesRaw === null ||
    !Number.isInteger(maxNewFetchesRaw) ||
    maxNewFetchesRaw < 0 ||
    maxNewFetchesRaw > MAX_FETCH_LIMIT
  ) {
    return { payload: null, error: `Max fetches must be an integer in [0, ${MAX_FETCH_LIMIT}].` };
  }

  const defaultQtyRaw = toFiniteNumber(form.default_quantity ?? 10);
  if (defaultQtyRaw === null || !Number.isInteger(defaultQtyRaw) || defaultQtyRaw <= 0) {
    return { payload: null, error: 'Default quantity must be a positive integer.' };
  }

  const startingEquity = toFiniteNumber(form.starting_equity ?? 10000);
  if (startingEquity === null || startingEquity <= 0) {
    return { payload: null, error: 'Starting equity must be positive.' };
  }

  const engineMode = String(form.engine_mode || 'replay').trim().toLowerCase();
  if (engineMode !== 'replay' && engineMode !== 'full_system') {
    return { payload: null, error: 'Engine mode must be replay or full_system.' };
  }

  const dataProvider = String(form.data_provider || 'yahoo').trim().toLowerCase();
  if (dataProvider !== 'yahoo' && dataProvider !== 'moomoo_subscribed') {
    return { payload: null, error: 'Data provider must be yahoo or moomoo_subscribed.' };
  }

  const decisionEngine = String(form.decision_engine || 'rule_based').trim().toLowerCase();
  if (decisionEngine !== 'rule_based' && decisionEngine !== 'llm') {
    return { payload: null, error: 'Decision engine must be rule_based or llm.' };
  }

  let symbols = null;
  if (engineMode === 'full_system') {
    const rawSyms = Array.isArray(form.symbols)
      ? form.symbols.join(',')
      : String(form.symbols || '').trim();
    if (rawSyms) {
      const cleaned = rawSyms
        .split(/[\s,;]+/)
        .map((s) => s.trim().toUpperCase())
        .filter(Boolean);
      const unique = [...new Set(cleaned)];
      if (unique.length > 20) {
        return { payload: null, error: 'Symbols list is capped at 20 tickers per run.' };
      }
      symbols = unique.length > 0 ? unique : null;
    }
  }

  return {
    error: null,
    payload: {
      engine_mode: engineMode,
      data_provider: dataProvider,
      decision_engine: decisionEngine,
      include_news: Boolean(form.include_news),
      symbols,
      from_date: fromDate,
      to_date: toDate,
      source,
      trading_mode: tradingMode,
      interval,
      eod_cutoff: String(form.eod_cutoff || '15:50:00').trim() || '15:50:00',
      min_rvol: minRvol,
      sl_pct: slPct,
      tp_pct: tpPct,
      slippage_bps: slippageBps,
      default_quantity: defaultQtyRaw,
      starting_equity: startingEquity,
      allow_fetch: engineMode === 'full_system' && dataProvider === 'yahoo' ? true : Boolean(form.allow_fetch),
      max_new_fetches: maxNewFetchesRaw,
    },
  };
}

/**
 * Normalizes equity_curve entries to strictly ascending Unix-second points
 * required by lightweight-charts (`AreaSeries` / `LineSeries`).
 */
export function normalizeEquityPoints(equityCurve) {
  if (!Array.isArray(equityCurve) || equityCurve.length === 0) return [];
  const parsed = [];
  for (const row of equityCurve) {
    if (!row || typeof row !== 'object') continue;
    const eq = toFiniteNumber(row.equity);
    if (eq === null) continue;
    const ms = Date.parse(String(row.time || ''));
    if (!Number.isFinite(ms)) continue;
    parsed.push({ time: Math.floor(ms / 1000), value: eq });
  }
  if (parsed.length === 0) return [];
  parsed.sort((a, b) => a.time - b.time);

  // Deduplicate identical Unix seconds by keeping the latest equity value at that second.
  const dedup = [];
  for (const pt of parsed) {
    if (dedup.length > 0 && dedup[dedup.length - 1].time === pt.time) {
      dedup[dedup.length - 1] = pt;
    } else {
      dedup.push(pt);
    }
  }
  return dedup;
}

/**
 * Computes side-by-side KPI deltas (runB - runA) for comparison mode.
 * Returns null if either run lacks a summary object.
 */
export function computeRunComparison(runA, runB) {
  const sA = runA?.summary;
  const sB = runB?.summary;
  if (!sA || !sB || typeof sA !== 'object' || typeof sB !== 'object') return null;

  const num = (obj, key) => {
    const v = toFiniteNumber(obj[key]);
    return v === null ? 0 : v;
  };
  const diff = (key) => Number((num(sB, key) - num(sA, key)).toFixed(4));

  return {
    runAId: runA.run_id || 'Run A',
    runBId: runB.run_id || 'Run B',
    net_pnl: { a: num(sA, 'net_pnl'), b: num(sB, 'net_pnl'), delta: diff('net_pnl') },
    gross_pnl: { a: num(sA, 'gross_pnl'), b: num(sB, 'gross_pnl'), delta: diff('gross_pnl') },
    est_fees: { a: num(sA, 'est_fees'), b: num(sB, 'est_fees'), delta: diff('est_fees') },
    win_rate_pct: { a: num(sA, 'win_rate_pct'), b: num(sB, 'win_rate_pct'), delta: diff('win_rate_pct') },
    max_drawdown_usd: { a: num(sA, 'max_drawdown_usd'), b: num(sB, 'max_drawdown_usd'), delta: diff('max_drawdown_usd') },
    executed_trades: { a: num(sA, 'executed_trades'), b: num(sB, 'executed_trades'), delta: diff('executed_trades') },
  };
}

export function formatCurrency(value, { signed = false } = {}) {
  const num = toFiniteNumber(value);
  if (num === null) return '—';
  const abs = Math.abs(num).toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  if (num < 0) return `-$${abs}`;
  if (signed && num > 0) return `+$${abs}`;
  return `$${abs}`;
}

export function formatPercent(value, digits = 2) {
  const num = toFiniteNumber(value);
  if (num === null) return '—';
  return `${num.toFixed(digits)}%`;
}

export function formatProfitFactor(value) {
  const num = toFiniteNumber(value);
  if (num === null) return '—';
  return num.toFixed(2);
}

const OVERRIDE_KEYS = [
  'source',
  'trading_mode',
  'interval',
  'sl_pct',
  'tp_pct',
  'min_rvol',
  'slippage_bps',
  'default_quantity',
  'starting_equity',
  'max_new_fetches',
];

/**
 * Resolves default Backtest Replay parameters from the active system context.
 * Uses the first strictly positive finite equity candidate without `??` short-circuiting.
 */
export function resolveSystemStrategyDefaults({ statusData, screenerConfig, portfolioData } = {}) {
  const activeMode = (
    String(statusData?.trading_mode ?? '').trim() ||
    String(screenerConfig?.trading_mode ?? '').trim() ||
    'DAY'
  ).toUpperCase();

  const equityCandidates = [
    statusData?.bridge?.total_equity,
    statusData?.bridge?.account_info?.total_equity,
    portfolioData?.summary?.net_asset_value,
  ];
  let liveEquity = null;
  for (const candidate of equityCandidates) {
    const num = toFiniteNumber(candidate);
    if (num !== null && num > 0) {
      liveEquity = num;
      break;
    }
  }

  const defaultInterval = activeMode === 'SWING' ? 'day' : '15m';

  const rawMinRvol = toFiniteNumber(screenerConfig?.min_rvol);
  const liveMinRvol = rawMinRvol !== null && rawMinRvol > 0 ? String(rawMinRvol) : '';

  const rawSlPct = toFiniteNumber(statusData?.bridge?.day_mode_max_sl_pct);
  const slFraction = rawSlPct !== null && rawSlPct > 0 && rawSlPct <= 20
    ? Number((rawSlPct / 100).toFixed(4))
    : 0.04;
  const tpFraction = Number((slFraction * 2).toFixed(4));

  return {
    active_mode: activeMode,
    source: 'orders',
    trading_mode: activeMode,
    equity_source: liveEquity !== null ? 'live' : 'fallback',
    interval: defaultInterval,
    sl_pct: String(slFraction),
    tp_pct: String(tpFraction),
    min_rvol: liveMinRvol,
    slippage_bps: '0',
    default_quantity: '10',
    starting_equity: liveEquity !== null ? liveEquity.toFixed(2) : '10000.00',
    max_new_fetches: '20',
  };
}

/**
 * Returns true when any of the 10 override fields differs from system defaults.
 */
export function hasStrategyOverrides(form, defaults) {
  if (!form || !defaults) return false;
  return OVERRIDE_KEYS.some((key) => {
    const a = String(form[key] ?? '').trim();
    const b = String(defaults[key] ?? '').trim();
    if (key === 'starting_equity') {
      const nA = toFiniteNumber(a);
      const nB = toFiniteNumber(b);
      if (nA !== null && nB !== null) return nA.toFixed(2) !== nB.toFixed(2);
    }
    return a !== b;
  });
}
