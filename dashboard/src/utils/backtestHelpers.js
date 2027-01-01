/**
 * Pure helper utilities for Phase 3 Backtest UI page.
 * Kept framework-free so Node can import and unit-test them directly.
 */

export const MAX_DATE_RANGE_DAYS = 90;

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
 * Formats a Date object as YYYY-MM-DD in America/New_York timezone.
 */
export function nyTodayStr(now = new Date()) {
  const dateObj = now instanceof Date ? now : new Date(now);
  try {
    return new Intl.DateTimeFormat('en-CA', {
      timeZone: 'America/New_York',
      year: 'numeric',
      month: '2-digit',
      day: '2-digit',
    }).format(dateObj);
  } catch {
    return dateObj.toISOString().slice(0, 10);
  }
}

/**
 * Shifts a valid YYYY-MM-DD date string by deltaDays using UTC calendar math (DST-safe).
 */
export function shiftIsoDateDays(isoDate, deltaDays) {
  const ms = parseIsoDateUtcMs(isoDate);
  if (ms === null || !Number.isFinite(deltaDays)) return null;
  const shifted = new Date(ms + Math.trunc(deltaDays) * 86400000);
  return shifted.toISOString().slice(0, 10);
}

/**
 * Returns { hour, minute } in America/New_York using 24-hour clock (0-23).
 * Returns null on formatting failure so callers can fail closed.
 */
function nyHourMinute(now = new Date()) {
  const dateObj = now instanceof Date ? now : new Date(now);
  if (Number.isNaN(dateObj.getTime())) return null;
  try {
    const parts = new Intl.DateTimeFormat('en-US', {
      timeZone: 'America/New_York',
      hour: '2-digit',
      minute: '2-digit',
      hourCycle: 'h23',
    }).formatToParts(dateObj);
    const hour = Number(parts.find((p) => p.type === 'hour')?.value);
    const minute = Number(parts.find((p) => p.type === 'minute')?.value);
    if (!Number.isFinite(hour) || !Number.isFinite(minute)) return null;
    return { hour, minute };
  } catch {
    return null;
  }
}

/**
 * Returns the latest allowed completed NY trade date (YYYY-MM-DD).
 * Allows today's NY date once US regular trading hours close (16:00 ET);
 * otherwise (or if NY time cannot be determined) returns yesterday's NY date.
 */
export function maxPastTradeDate(now = new Date()) {
  const todayNy = nyTodayStr(now);
  const nyHm = nyHourMinute(now);
  if (nyHm && nyHm.hour >= 16) {
    return todayNy;
  }
  return shiftIsoDateDays(todayNy, -1);
}

/**
 * Validates form values and builds a strict payload for POST /api/backtest/run.
 * Returns `{ payload, error }`.
 */
export function buildBacktestPayload(form = {}, { now } = {}) {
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
  const maxDate = maxPastTradeDate(now ?? new Date());
  if (fromDate > maxDate || toDate > maxDate) {
    return { payload: null, error: `Only completed NY trading dates are allowed (on or before ${maxDate}).` };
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

  const rawInterval = String(form.interval ?? '').trim().toLowerCase();
  const isFullSystemEarly = String(form.engine_mode || 'replay').trim().toLowerCase() === 'full_system';
  const isAutoFullSystemDay = isFullSystemEarly && tradingMode !== 'SWING' && rawInterval === '';
  const interval = isAutoFullSystemDay
    ? null
    : (rawInterval || (tradingMode === 'SWING' ? 'day' : (isFullSystemEarly ? null : '5m')));
  if (interval !== null && !['1m', '5m', '15m', 'day'].includes(interval)) {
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

  const isBlank = (v) => v === '' || v === null || v === undefined || (typeof v === 'string' && !v.trim());

  let minRvol = null;
  if (!isBlank(form.min_rvol)) {
    const parsedRvol = toFiniteNumber(form.min_rvol);
    if (parsedRvol === null || parsedRvol < 0) {
      return { payload: null, error: 'Min RVOL must be a non-negative number.' };
    }
    minRvol = parsedRvol;
  }

  let maxRvol = null;
  if (!isBlank(form.max_rvol)) {
    if (typeof form.max_rvol === 'boolean') {
      return { payload: null, error: 'Max RVOL must be a number.' };
    }
    const parsedMaxRvol = toFiniteNumber(form.max_rvol);
    if (parsedMaxRvol === null || parsedMaxRvol < 0.1 || parsedMaxRvol > 100) {
      return { payload: null, error: 'Max RVOL must be between 0.1 and 100.' };
    }
    maxRvol = parsedMaxRvol;
  }
  if (minRvol !== null && maxRvol !== null && minRvol > maxRvol) {
    return { payload: null, error: 'Min RVOL must be less than or equal to Max RVOL.' };
  }

  let minPrice = null;
  if (!isBlank(form.min_price)) {
    if (typeof form.min_price === 'boolean') {
      return { payload: null, error: 'Min price must be a number.' };
    }
    const parsedMinPrice = toFiniteNumber(form.min_price);
    if (parsedMinPrice === null || parsedMinPrice < 5 || parsedMinPrice > 10000) {
      return { payload: null, error: 'Min price must be between $5.00 and $10,000.00 (Rule 4 floor).' };
    }
    minPrice = parsedMinPrice;
  }

  let minVolume = null;
  if (!isBlank(form.min_volume)) {
    if (typeof form.min_volume === 'boolean') {
      return { payload: null, error: 'Min volume must be a number.' };
    }
    const parsedMinVol = toFiniteNumber(form.min_volume);
    if (parsedMinVol === null || parsedMinVol < 50000 || parsedMinVol > 1000000000) {
      return { payload: null, error: 'Min volume must be between 50,000 and 1,000,000,000.' };
    }
    minVolume = parsedMinVol;
  }

  let maxCandidatesPerLane = null;
  if (!isBlank(form.max_candidates_per_lane)) {
    if (typeof form.max_candidates_per_lane === 'boolean') {
      return { payload: null, error: 'Max candidates per lane must be an integer.' };
    }
    const parsedLane = toFiniteNumber(form.max_candidates_per_lane);
    if (parsedLane === null || !Number.isInteger(parsedLane) || parsedLane < 1 || parsedLane > 20) {
      return { payload: null, error: 'Max candidates per lane must be an integer between 1 and 20.' };
    }
    maxCandidatesPerLane = parsedLane;
  }

  let maxNewFetches = null;
  if (!isBlank(form.max_new_fetches)) {
    if (typeof form.max_new_fetches === 'boolean') {
      return { payload: null, error: 'Max fetches must be an integer.' };
    }
    const maxNewFetchesRaw = toFiniteNumber(form.max_new_fetches);
    if (maxNewFetchesRaw === null || !Number.isInteger(maxNewFetchesRaw) || maxNewFetchesRaw < 0) {
      return { payload: null, error: 'Max fetches must be a non-negative integer.' };
    }
    maxNewFetches = maxNewFetchesRaw;
  }

  const startingEquity = toFiniteNumber(form.starting_equity ?? 10000);
  if (startingEquity === null || startingEquity <= 0) {
    return { payload: null, error: 'Starting equity must be positive.' };
  }

  let modeExitEnforcement = null;
  if (form.mode_exit_enforcement_enabled !== null && form.mode_exit_enforcement_enabled !== undefined) {
    if (typeof form.mode_exit_enforcement_enabled !== 'boolean') {
      return { payload: null, error: 'Mode-specific exit rules must be a boolean.' };
    }
    modeExitEnforcement = form.mode_exit_enforcement_enabled;
  }

  let allowScaleIn = null;
  if (form.allow_scale_in !== null && form.allow_scale_in !== undefined) {
    if (typeof form.allow_scale_in !== 'boolean') {
      return { payload: null, error: 'Allow scale-in must be a boolean.' };
    }
    allowScaleIn = form.allow_scale_in;
  }

  let maxBuyingPower = null;
  if (!isBlank(form.max_buying_power)) {
    if (typeof form.max_buying_power === 'boolean') {
      return { payload: null, error: 'Maximum capital ceiling must be a number.' };
    }
    const parsedBp = toFiniteNumber(form.max_buying_power);
    if (parsedBp === null || parsedBp < 50 || parsedBp > 100000000) {
      return { payload: null, error: 'Maximum capital ceiling must be between $50 and $100,000,000.' };
    }
    maxBuyingPower = parsedBp;
  }

  let scanIntervalSeconds = null;
  if (!isBlank(form.scan_interval_seconds)) {
    if (typeof form.scan_interval_seconds === 'boolean') {
      return { payload: null, error: 'Scan interval must be an integer.' };
    }
    const parsedScan = toFiniteNumber(form.scan_interval_seconds);
    if (parsedScan === null || !Number.isInteger(parsedScan) || parsedScan < 60 || parsedScan > 3600) {
      return { payload: null, error: 'Scan interval must be an integer between 60 and 3600 seconds.' };
    }
    scanIntervalSeconds = parsedScan;
  }

  const engineMode = String(form.engine_mode || 'replay').trim().toLowerCase();
  if (engineMode !== 'replay' && engineMode !== 'full_system') {
    return { payload: null, error: 'Engine mode must be replay or full_system.' };
  }

  const dataProvider = String(form.data_provider || 'moomoo_subscribed').trim().toLowerCase();
  if (dataProvider !== 'moomoo_subscribed') {
    return { payload: null, error: 'Data provider must be moomoo_subscribed.' };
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

  const parseTimeNy = (raw) => {
    if (typeof raw !== 'string') return null;
    const m = raw.trim().match(/^(\d{2}):(\d{2})(?::(\d{2}))?$/);
    if (!m) return null;
    const hh = Number(m[1]);
    const mm = Number(m[2]);
    const ss = Number(m[3] || '0');
    if (hh > 23 || mm > 59 || ss > 59) return null;
    return `${String(hh).padStart(2, '0')}:${String(mm).padStart(2, '0')}:${String(ss).padStart(2, '0')}`;
  };
  const eodCutoffStr = parseTimeNy(String(form.eod_cutoff || '15:50:00')) || '15:50:00';

  const maxCutoffForMode = tradingMode === 'SWING' ? '16:00:00' : eodCutoffStr;
  let entryStart = null;
  if (!isBlank(form.entry_start)) {
    const normStart = parseTimeNy(String(form.entry_start));
    if (!normStart || normStart < '09:30:00' || normStart > maxCutoffForMode) {
      return { payload: null, error: `Entry start must be HH:MM or HH:MM:SS between 09:30:00 and ${maxCutoffForMode} NY.` };
    }
    if (tradingMode === 'DAY' && normStart >= eodCutoffStr) {
      return { payload: null, error: `Entry start must be earlier than EOD cutoff (${eodCutoffStr} NY).` };
    }
    entryStart = normStart;
  }

  let entryCutoff = null;
  if (!isBlank(form.entry_cutoff)) {
    const normCutoff = parseTimeNy(String(form.entry_cutoff));
    if (!normCutoff || normCutoff < '09:30:00' || normCutoff > maxCutoffForMode) {
      return { payload: null, error: `Entry cutoff must be HH:MM or HH:MM:SS between 09:30:00 and ${maxCutoffForMode} NY.` };
    }
    entryCutoff = normCutoff;
  }

  if (entryStart !== null && entryCutoff !== null && entryStart >= entryCutoff) {
    return { payload: null, error: 'Entry start must be earlier than entry cutoff.' };
  }

  return {
    error: null,
    payload: {
      engine_mode: engineMode,
      data_provider: dataProvider,
      decision_engine: decisionEngine,
      include_news: form.include_news === undefined || form.include_news === null ? true : Boolean(form.include_news),
      symbols,
      from_date: fromDate,
      to_date: toDate,
      source,
      trading_mode: tradingMode,
      interval,
      entry_start: entryStart,
      entry_cutoff: entryCutoff,
      eod_cutoff: eodCutoffStr,
      min_rvol: minRvol,
      max_rvol: maxRvol,
      min_price: minPrice,
      min_volume: minVolume,
      max_candidates_per_lane: maxCandidatesPerLane,
      sl_pct: slPct,
      tp_pct: tpPct,
      slippage_bps: slippageBps,
      starting_equity: startingEquity,
      mode_exit_enforcement_enabled: modeExitEnforcement,
      allow_scale_in: allowScaleIn,
      max_buying_power: maxBuyingPower,
      scan_interval_seconds: scanIntervalSeconds,
      allow_fetch: Boolean(form.allow_fetch),
      max_new_fetches: maxNewFetches,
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
  'max_rvol',
  'min_price',
  'min_volume',
  'max_candidates_per_lane',
  'slippage_bps',
  'starting_equity',
  'mode_exit_enforcement_enabled',
  'allow_scale_in',
  'max_buying_power',
  'scan_interval_seconds',
  'entry_start',
  'entry_cutoff',
];

const BOOL_OVERRIDE_KEYS = new Set(['mode_exit_enforcement_enabled', 'allow_scale_in']);
const NUMERIC_OVERRIDE_KEYS = new Set([
  'sl_pct',
  'tp_pct',
  'min_rvol',
  'max_rvol',
  'min_price',
  'min_volume',
  'max_candidates_per_lane',
  'starting_equity',
  'max_buying_power',
  'scan_interval_seconds',
]);

function toBoolSetting(value, fallback) {
  if (typeof value === 'boolean') return value;
  if (typeof value === 'number') {
    if (!Number.isFinite(value)) return fallback;
    return value !== 0;
  }
  if (typeof value === 'string') {
    const norm = value.trim().toLowerCase();
    if (['1', '1.0', 'true', 'yes'].includes(norm)) return true;
    if (['0', '0.0', 'false', 'no'].includes(norm)) return false;
  }
  return fallback;
}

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

  const defaultInterval = activeMode === 'SWING' ? 'day' : '';

  const rawMinRvol = toFiniteNumber(screenerConfig?.min_rvol);
  const liveMinRvol = rawMinRvol !== null && rawMinRvol >= 0 ? String(rawMinRvol) : '';

  const rawMaxRvol = toFiniteNumber(screenerConfig?.max_rvol);
  const liveMaxRvol = rawMaxRvol !== null && rawMaxRvol >= 0.1 && rawMaxRvol <= 100 ? String(rawMaxRvol) : '';

  const rawMinPrice = toFiniteNumber(screenerConfig?.min_price);
  const liveMinPrice = rawMinPrice !== null && rawMinPrice > 0
    ? String(Math.min(10000, Math.max(5, rawMinPrice)))
    : '10';

  const rawMinVolume = toFiniteNumber(screenerConfig?.min_volume);
  const liveMinVolume = rawMinVolume !== null && rawMinVolume >= 50000 && rawMinVolume <= 1000000000
    ? String(Math.round(rawMinVolume))
    : '1000000';

  const rawMaxLane = toFiniteNumber(screenerConfig?.max_candidates_per_lane);
  const liveMaxLane = rawMaxLane !== null && rawMaxLane >= 1 && rawMaxLane <= 20
    ? String(Math.round(rawMaxLane))
    : '5';

  const rawSlPct = toFiniteNumber(statusData?.bridge?.day_mode_max_sl_pct);
  const slFraction = rawSlPct !== null && rawSlPct > 0 && rawSlPct <= 20
    ? Number((rawSlPct / 100).toFixed(4))
    : 0.04;
  const tpFraction = Number((slFraction * 2).toFixed(4));

  const modeExitEnforcement = toBoolSetting(screenerConfig?.mode_exit_enforcement_enabled, false);
  const allowScaleIn = toBoolSetting(screenerConfig?.allow_scale_in, true);

  const rawMaxBp = toFiniteNumber(screenerConfig?.max_buying_power);
  const liveMaxBp = rawMaxBp !== null && rawMaxBp >= 50 && rawMaxBp <= 100000000
    ? String(rawMaxBp)
    : '100000';

  const rawScan = toFiniteNumber(screenerConfig?.scan_interval_seconds);
  const liveScan = rawScan !== null && rawScan >= 60 && rawScan <= 3600
    ? String(Math.round(rawScan))
    : '300';

  const normalizeHhMmSs = (raw) => {
    if (typeof raw !== 'string') return '';
    const m = raw.trim().match(/^(\d{2}):(\d{2})(?::(\d{2}))?$/);
    if (!m) return '';
    const hh = Number(m[1]);
    const mm = Number(m[2]);
    const ss = Number(m[3] || '0');
    if (hh > 23 || mm > 59 || ss > 59) return '';
    return `${String(hh).padStart(2, '0')}:${String(mm).padStart(2, '0')}:${String(ss).padStart(2, '0')}`;
  };
  const normLiveStart = normalizeHhMmSs(screenerConfig?.entry_start);
  const normLiveCutoff = normalizeHhMmSs(screenerConfig?.entry_cutoff);
  const liveEntryStart = activeMode === 'DAY' ? (normLiveStart || '09:45:00') : '';
  const liveEntryCutoff = activeMode === 'DAY' ? (normLiveCutoff || '14:45:00') : '';

  return {
    active_mode: activeMode,
    source: 'orders',
    trading_mode: activeMode,
    equity_source: liveEquity !== null ? 'live' : 'fallback',
    interval: defaultInterval,
    sl_pct: String(slFraction),
    tp_pct: String(tpFraction),
    min_rvol: liveMinRvol,
    max_rvol: liveMaxRvol,
    min_price: liveMinPrice,
    min_volume: liveMinVolume,
    max_candidates_per_lane: liveMaxLane,
    slippage_bps: '0',
    starting_equity: liveEquity !== null ? liveEquity.toFixed(2) : '10000.00',
    mode_exit_enforcement_enabled: modeExitEnforcement,
    allow_scale_in: allowScaleIn,
    max_buying_power: liveMaxBp,
    scan_interval_seconds: liveScan,
    entry_start: liveEntryStart,
    entry_cutoff: liveEntryCutoff,
  };
}

/**
 * Returns true when any override field differs from system defaults.
 */
export function hasStrategyOverrides(form, defaults) {
  if (!form || !defaults) return false;
  const normTime = (s) => {
    const m = String(s || '').trim().match(/^(\d{2}):(\d{2})(?::(\d{2}))?$/);
    if (!m) return String(s || '').trim();
    const hh = Number(m[1]);
    const mm = Number(m[2]);
    const ss = Number(m[3] || '0');
    if (hh > 23 || mm > 59 || ss > 59) return String(s || '').trim();
    return `${String(hh).padStart(2, '0')}:${String(mm).padStart(2, '0')}:${String(ss).padStart(2, '0')}`;
  };
  return OVERRIDE_KEYS.some((key) => {
    if (BOOL_OVERRIDE_KEYS.has(key)) {
      return Boolean(form[key]) !== Boolean(defaults[key]);
    }
    const a = String(form[key] ?? '').trim();
    const b = String(defaults[key] ?? '').trim();
    if (key === 'entry_start' || key === 'entry_cutoff') {
      return normTime(a) !== normTime(b);
    }
    if (NUMERIC_OVERRIDE_KEYS.has(key)) {
      const nA = toFiniteNumber(a);
      const nB = toFiniteNumber(b);
      if (nA !== null && nB !== null) {
        if (key === 'starting_equity') return nA.toFixed(2) !== nB.toFixed(2);
        return nA !== nB;
      }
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
  let cancelled = 0;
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
    } else if (status === 'CANCELLED') {
      cancelled += 1;
    }
  }

  return {
    total: list.length,
    completed,
    active,
    failed,
    cancelled,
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
          String(params.data_provider || '').trim().toLowerCase() === 'moomoo_subscribed' ? 'moomoo opend' : 'yahoo',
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
