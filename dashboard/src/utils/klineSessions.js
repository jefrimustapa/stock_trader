import { parseNyTimestampToUnix } from './klineTradeMarkers.js';

import { formatDualDateTime } from './timeFormat.js';

export const NY_TIME_ZONE = 'America/New_York';

// Regular and extended US equity session bounds in minutes since midnight (America/New_York)
const PRE_MARKET_START_MIN = 4 * 60;       // 04:00 NY
const RTH_START_MIN = 9 * 60 + 30;         // 09:30 NY
const RTH_END_MIN = 16 * 60;               // 16:00 NY
const POST_MARKET_END_MIN = 20 * 60;       // 20:00 NY

const nyDateFormatter = new Intl.DateTimeFormat('en-CA', {
  timeZone: NY_TIME_ZONE,
  year: 'numeric',
  month: '2-digit',
  day: '2-digit',
});

const nyHourMinuteFormatter = new Intl.DateTimeFormat('en-US', {
  timeZone: NY_TIME_ZONE,
  month: '2-digit',
  day: '2-digit',
  hour: '2-digit',
  minute: '2-digit',
  hourCycle: 'h23',
});

function toValidUnixSec(timeVal) {
  if (timeVal === null || timeVal === undefined || typeof timeVal === 'boolean') return null;
  if (typeof timeVal === 'string' && /^\d{4}-\d{2}-\d{2}$/.test(timeVal.trim())) {
    return null;
  }
  return typeof timeVal === 'number'
    ? (Number.isFinite(timeVal) && timeVal > 0 ? (timeVal > 1e12 ? Math.floor(timeVal / 1000) : Math.floor(timeVal)) : null)
    : parseNyTimestampToUnix(timeVal);
}

/**
 * Resolve next progressive candle limit for zero-quota scroll loading.
 * Tiers: 150 -> 350 -> 650 -> 1000.
 * Returns null if inputs are invalid, returnedCount < currentLimit, or limit >= 1000.
 */
export const KLINE_CANDLE_LIMIT_TIERS = [150, 350, 650, 1000];

export function getNextKlineCandleLimit(currentLimit, returnedCount) {
  if (
    typeof currentLimit !== 'number' ||
    typeof returnedCount !== 'number' ||
    !Number.isFinite(currentLimit) ||
    !Number.isFinite(returnedCount) ||
    currentLimit <= 0 ||
    returnedCount < 0
  ) {
    return null;
  }
  if (currentLimit >= 1000 || returnedCount < currentLimit) {
    return null;
  }
  for (const tier of KLINE_CANDLE_LIMIT_TIERS) {
    if (tier > currentLimit) return tier;
  }
  return null;
}

/**
 * Resolve default K-Line chart interval from active trading mode.
 * - DAY -> '15m'
 * - SWING -> 'day'
 * - Empty / unknown -> 'day' (safe default)
 */
export function getDefaultKlineInterval(tradingMode) {
  if (typeof tradingMode !== 'string') return 'day';
  const normalized = tradingMode.trim().toUpperCase();
  if (normalized === 'DAY') return '15m';
  if (normalized === 'SWING') return 'day';
  return 'day';
}

/**
 * Classify a candle timestamp into a US equity market session in America/New_York time.
 * Returns 'PRE' | 'RTH' | 'POST' | 'OVN' | null.
 */
export function getUsMarketSession(timeVal) {
  const unixSec = toValidUnixSec(timeVal);
  if (unixSec === null) return null;

  const parts = nyHourMinuteFormatter.formatToParts(new Date(unixSec * 1000));
  let hour = NaN;
  let minute = NaN;
  for (const part of parts) {
    if (part.type === 'hour') hour = Number(part.value);
    if (part.type === 'minute') minute = Number(part.value);
  }
  if (!Number.isFinite(hour) || !Number.isFinite(minute)) return null;
  if (hour === 24) hour = 0;

  const mins = hour * 60 + minute;
  if (mins >= PRE_MARKET_START_MIN && mins < RTH_START_MIN) return 'PRE';
  if (mins >= RTH_START_MIN && mins < RTH_END_MIN) return 'RTH';
  if (mins >= RTH_END_MIN && mins < POST_MARKET_END_MIN) return 'POST';
  return 'OVN';
}

/**
 * Format a valid candle timestamp as YYYY-MM-DD in America/New_York.
 */
export function getNyDateKey(timeVal) {
  const unixSec = toValidUnixSec(timeVal);
  if (unixSec === null) return null;
  return nyDateFormatter.format(new Date(unixSec * 1000));
}

/**
 * Group chronologically ordered intraday candles into contiguous session segments,
 * splitting whenever the market session OR America/New_York calendar date changes.
 * Invalid bars act as segment breaks without throwing or merging unrelated blocks.
 */
export function groupCandlesBySession(candles) {
  if (!Array.isArray(candles) || candles.length === 0) return [];
  const segments = [];
  let current = null;

  for (let i = 0; i < candles.length; i += 1) {
    const c = candles[i];
    const timeVal = c?.time ?? c?.timestamp ?? c?.time_str;
    const session = getUsMarketSession(timeVal);
    const nyDate = getNyDateKey(timeVal);

    if (!session || !nyDate) {
      if (current) {
        segments.push(current);
        current = null;
      }
      continue;
    }

    if (current && current.session === session && current.nyDate === nyDate) {
      current.endIndex = i;
      current.endTime = timeVal;
    } else {
      if (current) segments.push(current);
      current = {
        session,
        nyDate,
        startIndex: i,
        endIndex: i,
        startTime: timeVal,
        endTime: timeVal,
      };
    }
  }

  if (current) segments.push(current);
  return segments;
}

/**
 * Return visual styling metadata for a US market session code.
 */
export function getSessionMeta(sessionCode, isDark = false) {
  switch (sessionCode) {
    case 'PRE':
      return {
        code: 'PRE',
        label: 'Pre-Market',
        shortLabel: 'PRE',
        bgColor: isDark ? 'rgba(255, 171, 0, 0.13)' : 'rgba(255, 171, 0, 0.15)',
        dividerColor: isDark ? 'rgba(255, 196, 70, 0.42)' : 'rgba(217, 138, 0, 0.42)',
        pillBg: isDark ? 'rgba(255, 171, 0, 0.22)' : 'rgba(255, 171, 0, 0.18)',
        pillBorder: isDark ? 'rgba(255, 196, 70, 0.45)' : 'rgba(217, 138, 0, 0.45)',
        badgeBg: isDark ? 'rgba(255, 171, 0, 0.20)' : 'rgba(255, 171, 0, 0.18)',
        badgeColor: isDark ? '#FFCA55' : '#A66C00',
        swatchColor: isDark ? 'rgba(255, 171, 0, 0.65)' : 'rgba(255, 171, 0, 0.72)',
      };
    case 'POST':
      return {
        code: 'POST',
        label: 'After-Hours',
        shortLabel: 'POST',
        bgColor: isDark ? 'rgba(105, 108, 255, 0.14)' : 'rgba(105, 108, 255, 0.12)',
        dividerColor: isDark ? 'rgba(145, 148, 255, 0.44)' : 'rgba(78, 81, 217, 0.38)',
        pillBg: isDark ? 'rgba(105, 108, 255, 0.24)' : 'rgba(105, 108, 255, 0.16)',
        pillBorder: isDark ? 'rgba(145, 148, 255, 0.48)' : 'rgba(78, 81, 217, 0.40)',
        badgeBg: isDark ? 'rgba(105, 108, 255, 0.22)' : 'rgba(105, 108, 255, 0.16)',
        badgeColor: isDark ? '#B2B5FF' : '#4E51D9',
        swatchColor: isDark ? 'rgba(105, 108, 255, 0.65)' : 'rgba(105, 108, 255, 0.60)',
      };
    case 'OVN':
      return {
        code: 'OVN',
        label: 'Overnight',
        shortLabel: 'OVN',
        bgColor: isDark ? 'rgba(148, 163, 184, 0.12)' : 'rgba(100, 116, 139, 0.12)',
        dividerColor: isDark ? 'rgba(148, 163, 184, 0.40)' : 'rgba(71, 85, 105, 0.35)',
        pillBg: isDark ? 'rgba(148, 163, 184, 0.20)' : 'rgba(100, 116, 139, 0.16)',
        pillBorder: isDark ? 'rgba(148, 163, 184, 0.42)' : 'rgba(71, 85, 105, 0.36)',
        badgeBg: isDark ? 'rgba(148, 163, 184, 0.20)' : 'rgba(100, 116, 139, 0.16)',
        badgeColor: isDark ? '#CBD5E1' : '#475569',
        swatchColor: isDark ? 'rgba(148, 163, 184, 0.55)' : 'rgba(100, 116, 139, 0.52)',
      };
    case 'RTH':
      return {
        code: 'RTH',
        label: 'Regular Hours',
        shortLabel: 'RTH',
        bgColor: 'rgba(0, 0, 0, 0)',
        dividerColor: isDark ? 'rgba(40, 199, 111, 0.40)' : 'rgba(30, 142, 82, 0.36)',
        pillBg: isDark ? 'rgba(40, 199, 111, 0.18)' : 'rgba(40, 199, 111, 0.14)',
        pillBorder: isDark ? 'rgba(88, 214, 141, 0.40)' : 'rgba(30, 142, 82, 0.35)',
        badgeBg: isDark ? 'rgba(40, 199, 111, 0.18)' : 'rgba(40, 199, 111, 0.14)',
        badgeColor: isDark ? '#58D68D' : '#1E8E52',
        swatchColor: 'transparent',
      };
    default:
      return null;
  }
}

/**
 * Format a chart time-axis tick mark in America/New_York time for intraday intervals.
 */
export function formatNyTickMark(timeVal) {
  if (timeVal === null || timeVal === undefined) return '';
  if (typeof timeVal === 'number' && Number.isFinite(timeVal) && timeVal > 0) {
    const sec = timeVal > 1e12 ? Math.floor(timeVal / 1000) : Math.floor(timeVal);
    const parts = nyHourMinuteFormatter.formatToParts(new Date(sec * 1000));
    const map = {};
    for (const part of parts) {
      if (part.type !== 'literal') map[part.type] = part.value;
    }
    const hour = map.hour === '24' ? '00' : map.hour;
    if (hour === '00' && map.minute === '00') {
      return `${map.month}/${map.day}`;
    }
    return `${hour}:${map.minute}`;
  }
  return String(timeVal);
}

/**
 * Format a candle timestamp in dual NY | MYT time for intraday chart HUD display.
 */
export function formatNyCrosshairTime(timeVal, interval = 'day') {
  if (timeVal === null || timeVal === undefined) return '';
  if (typeof timeVal === 'string') {
    const cleaned = timeVal.replace(/\s*00:00:00$/, '').trim();
    if (String(interval).toLowerCase() === 'day') return cleaned;
    const parsed = parseNyTimestampToUnix(cleaned);
    if (parsed === null) return cleaned;
    return formatNyCrosshairTime(parsed, interval);
  }
  if (typeof timeVal !== 'number' || !Number.isFinite(timeVal) || timeVal <= 0) return '';
  const sec = timeVal > 1e12 ? Math.floor(timeVal / 1000) : Math.floor(timeVal);
  if (String(interval).toLowerCase() === 'day') {
    const parts = nyHourMinuteFormatter.formatToParts(new Date(sec * 1000));
    const map = {};
    for (const part of parts) {
      if (part.type !== 'literal') map[part.type] = part.value;
    }
    return `${map.month}/${map.day}`;
  }
  return formatDualDateTime(sec, {
    includeYear: false,
    includeSeconds: false,
    nyFirst: true,
    fallback: '',
  });
}
