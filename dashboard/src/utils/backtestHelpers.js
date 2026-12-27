/**
 * Pure helper utilities for Phase 3 Backtest UI page.
 * Kept framework-free so Node can import and unit-test them directly.
 */

export const MAX_DATE_RANGE_DAYS = 90;
export const MAX_FETCH_LIMIT = 50;

function toFiniteNumber(value) {
  if (typeof value !== 'number' && typeof value !== 'string') return null;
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

const ACTIVE_RUN_STATUSES = new Set(['PENDING', 'RUNNING']);

function normalizeRunStatus(status) {
  return String(status || '').trim().toUpperCase();
}

export function isRunActive(status) {
  return ACTIVE_RUN_STATUSES.has(normalizeRunStatus(status));
}

/**
 * Deduplicates incoming run rows by run_id while preserving order.
 */
export function dedupeRunsById(existingRuns, incomingRuns) {
  const seen = new Set();
  const merged = [];
  for (const list of [existingRuns, incomingRuns]) {
    if (!Array.isArray(list)) continue;
    for (const run of list) {
      if (!run || typeof run !== 'object') continue;
      const id = String(run.run_id || '').trim();
      if (!id || seen.has(id)) continue;
      seen.add(id);
      merged.push(run);
    }
  }
  return merged;
}

/**
 * Computes compact overview metrics for the loaded Run History rows.
 */
export function summarizeRuns(runs) {
  const list = Array.isArray(runs) ? runs : [];
  let completed = 0;
  let active = 0;
  let failed = 0;
  let profitable = 0;
  let bestNetPnl = null;

  for (const run of list) {
    if (!run || typeof run !== 'object') continue;
    const status = normalizeRunStatus(run.status);
    if (status === 'COMPLETED') {
      completed += 1;
      const pnl = toFiniteNumber(run.summary?.net_pnl);
      if (pnl !== null) {
        if (pnl > 0) profitable += 1;
        if (bestNetPnl === null || pnl > bestNetPnl) bestNetPnl = pnl;
      }
    } else if (ACTIVE_RUN_STATUSES.has(status)) {
      active += 1;
    } else if (status === 'FAILED') {
      failed += 1;
    }
  }

  return {
    total: list.length,
    completed,
    active,
    failed,
    profitable,
    bestNetPnl,
  };
}

/**
 * Filters and sorts Run History rows safely without mutating the input array.
 * Null/NaN metrics are always sorted last regardless of direction.
 */
export function filterAndSortRuns(
  runs,
  { status = 'ALL', engineMode = 'ALL', search = '', sortBy = 'newest' } = {}
) {
  const list = Array.isArray(runs) ? runs : [];
  const normStatus = String(status || 'ALL').trim().toUpperCase();
  const normMode = String(engineMode || 'ALL').trim().toLowerCase();
  const query = String(search || '').trim().toLowerCase();
  const normSort = String(sortBy || 'newest').trim().toLowerCase();

  const filtered = list.filter((run) => {
    if (!run || typeof run !== 'object') return false;
    const runStatus = normalizeRunStatus(run.status);

    if (normStatus === 'ACTIVE') {
      if (!ACTIVE_RUN_STATUSES.has(runStatus)) return false;
    } else if (normStatus !== 'ALL' && runStatus !== normStatus) {
      return false;
    }

    const params = run.params && typeof run.params === 'object' ? run.params : {};
    const runEngineMode = String(params.engine_mode || 'replay').trim().toLowerCase();
    if (normMode !== 'all' && runEngineMode !== normMode) {
      return false;
    }

    if (query) {
      const symbols = Array.isArray(params.symbols) ? params.symbols.join(' ') : '';
      const haystackParts = [
        run.run_id,
        runStatus,
        params.from_date,
        params.to_date,
        runEngineMode,
        runEngineMode === 'full_system' ? 'full system' : 'replay',
        params.trading_mode,
        params.source,
        params.interval,
        symbols,
      ];
      if (runEngineMode === 'full_system') {
        haystackParts.push(
          params.data_provider,
          params.data_provider === 'moomoo_subscribed' ? 'moomoo opend' : 'yahoo',
          params.decision_engine,
          params.decision_engine === 'llm' ? 'llm' : 'rule-based rule based'
        );
      }
      const haystack = haystackParts.filter(Boolean).join(' ').toLowerCase();
      if (!haystack.includes(query)) return false;
    }

    return true;
  });

  const parseMs = (iso) => {
    if (!iso) return null;
    const ms = Date.parse(String(iso));
    return Number.isFinite(ms) ? ms : null;
  };

  const compareNullableNum = (aVal, bVal, desc) => {
    const aValid = aVal !== null;
    const bValid = bVal !== null;
    if (!aValid && !bValid) return 0;
    if (!aValid) return 1;
    if (!bValid) return -1;
    return desc ? bVal - aVal : aVal - bVal;
  };

  return [...filtered].sort((a, b) => {
    let cmp = 0;
    if (normSort === 'oldest') {
      cmp = compareNullableNum(parseMs(a.created_at), parseMs(b.created_at), false);
    } else if (normSort === 'pnl_desc') {
      cmp = compareNullableNum(toFiniteNumber(a.summary?.net_pnl), toFiniteNumber(b.summary?.net_pnl), true);
    } else if (normSort === 'pnl_asc') {
      cmp = compareNullableNum(toFiniteNumber(a.summary?.net_pnl), toFiniteNumber(b.summary?.net_pnl), false);
    } else if (normSort === 'trades_desc') {
      cmp = compareNullableNum(toFiniteNumber(a.summary?.executed_trades), toFiniteNumber(b.summary?.executed_trades), true);
    } else if (normSort === 'win_rate_desc') {
      cmp = compareNullableNum(toFiniteNumber(a.summary?.win_rate_pct), toFiniteNumber(b.summary?.win_rate_pct), true);
    } else {
      cmp = compareNullableNum(parseMs(a.created_at), parseMs(b.created_at), true);
    }
    if (cmp !== 0) return cmp;
    return String(b.run_id || '').localeCompare(String(a.run_id || ''));
  });
}

/**
 * Formats a run duration between startedAt and finishedAt as e.g. "45s", "2m 14s", "1h 05m".
 * Returns "—" for missing, invalid, or negative spans.
 */
export function computeRunDuration(startedAt, finishedAt) {
  if (!startedAt || !finishedAt) return '—';
  const startMs = Date.parse(String(startedAt));
  const endMs = Date.parse(String(finishedAt));
  if (!Number.isFinite(startMs) || !Number.isFinite(endMs) || endMs < startMs) return '—';
  const totalSec = Math.round((endMs - startMs) / 1000);
  if (totalSec < 60) return `${totalSec}s`;
  const totalMin = Math.floor(totalSec / 60);
  const remSec = totalSec % 60;
  if (totalMin < 60) return `${totalMin}m ${String(remSec).padStart(2, '0')}s`;
  const hours = Math.floor(totalMin / 60);
  const remMin = totalMin % 60;
  return `${hours}h ${String(remMin).padStart(2, '0')}m`;
}

/**
 * Formats an ISO timestamp into a compact relative label.
 * Guards against invalid values and future clock skew.
 */
export function formatRelativeTime(isoString, nowMs = Date.now()) {
  if (!isoString) return '—';
  const ms = Date.parse(String(isoString));
  if (!Number.isFinite(ms) || !Number.isFinite(nowMs)) return '—';
  const diffSec = Math.floor((nowMs - ms) / 1000);
  if (diffSec < 0) return 'just now';
  if (diffSec < 60) return `${diffSec}s ago`;
  const diffMin = Math.floor(diffSec / 60);
  if (diffMin < 60) return `${diffMin}m ago`;
  const diffHr = Math.floor(diffMin / 60);
  if (diffHr < 24) return `${diffHr}h ago`;
  const diffDays = Math.floor(diffHr / 24);
  if (diffDays < 30) return `${diffDays}d ago`;
  return new Date(ms).toISOString().slice(0, 10);
}

/**
 * Summarizes the current multi-selection against loaded runs for bulk actions.
 */
export function getBulkSelectionSummary(runs, selectedIds) {
  const list = Array.isArray(runs) ? runs : [];
  const idSet = new Set(Array.isArray(selectedIds) ? selectedIds.map((id) => String(id)) : []);
  if (idSet.size === 0) {
    return {
      selectedCount: 0,
      deletableIds: [],
      activeIds: [],
      completedIds: [],
      canCompare: false,
      canDelete: false,
    };
  }

  const deletableIds = [];
  const activeIds = [];
  const completedIds = [];
  let selectedCount = 0;

  for (const run of list) {
    if (!run || typeof run !== 'object') continue;
    const id = String(run.run_id || '');
    if (!idSet.has(id)) continue;
    selectedCount += 1;
    const status = normalizeRunStatus(run.status);
    if (ACTIVE_RUN_STATUSES.has(status)) {
      activeIds.push(id);
    } else {
      deletableIds.push(id);
    }
    if (status === 'COMPLETED') {
      completedIds.push(id);
    }
  }

  return {
    selectedCount,
    deletableIds,
    activeIds,
    completedIds,
    canCompare: selectedCount === 2 && completedIds.length === 2,
    canDelete: deletableIds.length > 0,
  };
}
