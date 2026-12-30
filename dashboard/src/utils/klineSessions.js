import { parseNyTimestampToUnix } from './klineTradeMarkers.js';

export const NY_TIME_ZONE = 'America/New_York';

// Regular and extended US equity session bounds in minutes since midnight (America/New_York)
const PRE_MARKET_START_MIN = 4 * 60;       // 04:00 NY
const RTH_START_MIN = 9 * 60 + 30;         // 09:30 NY
const RTH_END_MIN = 16 * 60;               // 16:00 NY
const POST_MARKET_END_MIN = 20 * 60;       // 20:00 NY

const nyHourMinuteFormatter = new Intl.DateTimeFormat('en-US', {
  timeZone: NY_TIME_ZONE,
  month: '2-digit',
  day: '2-digit',
  hour: '2-digit',
  minute: '2-digit',
  hourCycle: 'h23',
});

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
  if (timeVal === null || timeVal === undefined || typeof timeVal === 'boolean') return null;
  if (typeof timeVal === 'string' && /^\d{4}-\d{2}-\d{2}$/.test(timeVal.trim())) {
    return null;
  }
  const unixSec = typeof timeVal === 'number'
    ? (Number.isFinite(timeVal) && timeVal > 0 ? (timeVal > 1e12 ? Math.floor(timeVal / 1000) : Math.floor(timeVal)) : null)
    : parseNyTimestampToUnix(timeVal);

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
 * Return visual styling metadata for a US market session code.
 */
export function getSessionMeta(sessionCode, isDark = false) {
  switch (sessionCode) {
    case 'PRE':
      return {
        code: 'PRE',
        label: 'Pre-Market',
        shortLabel: 'PRE',
        bgColor: isDark ? 'rgba(255, 171, 0, 0.11)' : 'rgba(255, 171, 0, 0.14)',
        badgeBg: isDark ? 'rgba(255, 171, 0, 0.18)' : 'rgba(255, 171, 0, 0.16)',
        badgeColor: isDark ? '#FFCA55' : '#B87A00',
        swatchColor: isDark ? 'rgba(255, 171, 0, 0.55)' : 'rgba(255, 171, 0, 0.65)',
      };
    case 'POST':
      return {
        code: 'POST',
        label: 'After-Hours',
        shortLabel: 'POST',
        bgColor: isDark ? 'rgba(105, 108, 255, 0.12)' : 'rgba(105, 108, 255, 0.11)',
        badgeBg: isDark ? 'rgba(105, 108, 255, 0.22)' : 'rgba(105, 108, 255, 0.14)',
        badgeColor: isDark ? '#A5A8FF' : '#4E51D9',
        swatchColor: isDark ? 'rgba(105, 108, 255, 0.55)' : 'rgba(105, 108, 255, 0.55)',
      };
    case 'OVN':
      return {
        code: 'OVN',
        label: 'Overnight',
        shortLabel: 'OVN',
        bgColor: isDark ? 'rgba(148, 163, 184, 0.10)' : 'rgba(100, 116, 139, 0.10)',
        badgeBg: isDark ? 'rgba(148, 163, 184, 0.18)' : 'rgba(100, 116, 139, 0.14)',
        badgeColor: isDark ? '#CBD5E1' : '#475569',
        swatchColor: isDark ? 'rgba(148, 163, 184, 0.5)' : 'rgba(100, 116, 139, 0.45)',
      };
    case 'RTH':
      return {
        code: 'RTH',
        label: 'Regular Hours',
        shortLabel: 'RTH',
        bgColor: 'rgba(0, 0, 0, 0)',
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
 * Format a candle timestamp in America/New_York time for chart HUD display.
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
  const parts = nyHourMinuteFormatter.formatToParts(new Date(sec * 1000));
  const map = {};
  for (const part of parts) {
    if (part.type !== 'literal') map[part.type] = part.value;
  }
  const hour = map.hour === '24' ? '00' : map.hour;
  if (String(interval).toLowerCase() === 'day') {
    return `${map.month}/${map.day}`;
  }
  return `${map.month}/${map.day} ${hour}:${map.minute} NY`;
}
