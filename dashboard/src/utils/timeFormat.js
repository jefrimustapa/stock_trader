export const MY_TIME_ZONE = 'Asia/Kuala_Lumpur';
export const NY_TIME_ZONE = 'America/New_York';

const NAIVE_DATETIME_RE = /^(\d{4}-\d{2}-\d{2})[ T](\d{2}:\d{2})(?::(\d{2}(?:\.\d+)?))?$/;
const DATE_ONLY_RE = /^\d{4}-\d{2}-\d{2}$/;

const formatterCache = new Map();
const offsetFormatterCache = new Map();

function getDateTimeFormatter(timeZone) {
  let fmt = formatterCache.get(timeZone);
  if (!fmt) {
    fmt = new Intl.DateTimeFormat('en-CA', {
      timeZone,
      year: 'numeric',
      month: '2-digit',
      day: '2-digit',
      hour: '2-digit',
      minute: '2-digit',
      second: '2-digit',
      hourCycle: 'h23',
    });
    formatterCache.set(timeZone, fmt);
  }
  return fmt;
}

function getTzOffsetSuffix(date, timeZone) {
  let fmt = offsetFormatterCache.get(timeZone);
  if (!fmt) {
    fmt = new Intl.DateTimeFormat('en-US', {
      timeZone,
      timeZoneName: 'shortOffset',
    });
    offsetFormatterCache.set(timeZone, fmt);
  }
  const parts = fmt.formatToParts(date);
  const tzPart = parts.find((p) => p.type === 'timeZoneName')?.value || 'GMT+0';
  const match = tzPart.match(/GMT([+-])(\d{1,2})(?::?(\d{2}))?/);
  if (!match) return '+00:00';
  const sign = match[1];
  const hrs = match[2].padStart(2, '0');
  const mins = (match[3] || '00').padStart(2, '0');
  return `${sign}${hrs}:${mins}`;
}

function extractParts(date, timeZone) {
  const parts = getDateTimeFormatter(timeZone).formatToParts(date);
  const map = {};
  for (const part of parts) {
    if (part.type !== 'literal') map[part.type] = part.value;
  }
  const hour = map.hour === '24' ? '00' : map.hour;
  return {
    year: map.year,
    month: map.month,
    day: map.day,
    hour,
    minute: map.minute,
    second: map.second,
  };
}

function formatZoneParts(date, timeZone, label, { includeSeconds = false, timeOnly = false, includeYear = true } = {}) {
  const p = extractParts(date, timeZone);
  const timeStr = includeSeconds ? `${p.hour}:${p.minute}:${p.second}` : `${p.hour}:${p.minute}`;
  if (timeOnly) return `${timeStr} ${label}`;
  const dateStr = includeYear ? `${p.year}-${p.month}-${p.day}` : `${p.month}/${p.day}`;
  return `${dateStr} ${timeStr} ${label}`;
}

/**
 * Parse a timestamp into a Date object safely.
 * Handles Date instances, Unix seconds/ms numbers, ISO strings, RFC date strings,
 * and naive `YYYY-MM-DD HH:MM(:SS)` strings using `naiveTimezone` ('NY' or 'UTC').
 */
export function parseTimestampToDate(rawTs, { naiveTimezone = 'NY' } = {}) {
  if (rawTs === null || rawTs === undefined || typeof rawTs === 'boolean') return null;

  if (rawTs instanceof Date) {
    return Number.isNaN(rawTs.getTime()) ? null : new Date(rawTs.getTime());
  }

  if (typeof rawTs === 'number') {
    if (!Number.isFinite(rawTs) || rawTs <= 0) return null;
    const ms = rawTs > 1e12 ? rawTs : rawTs * 1000;
    const d = new Date(ms);
    return Number.isNaN(d.getTime()) ? null : d;
  }

  if (typeof rawTs !== 'string') return null;
  const s = rawTs.trim();
  if (!s || DATE_ONLY_RE.test(s)) return null;

  const naiveMatch = s.match(NAIVE_DATETIME_RE);
  if (naiveMatch) {
    const datePart = naiveMatch[1];
    const timePart = naiveMatch[3] ? `${naiveMatch[2]}:${naiveMatch[3]}` : `${naiveMatch[2]}:00`;
    if (String(naiveTimezone).toUpperCase() === 'UTC') {
      const utcDate = new Date(`${datePart}T${timePart}Z`);
      return Number.isNaN(utcDate.getTime()) ? null : utcDate;
    }
    const utcGuess = new Date(`${datePart}T${timePart}Z`);
    if (Number.isNaN(utcGuess.getTime())) return null;
    const offset1 = getTzOffsetSuffix(utcGuess, NY_TIME_ZONE);
    let nyDate = new Date(`${datePart}T${timePart}${offset1}`);
    if (Number.isNaN(nyDate.getTime())) return null;
    const offset2 = getTzOffsetSuffix(nyDate, NY_TIME_ZONE);
    if (offset2 !== offset1) {
      const adjusted = new Date(`${datePart}T${timePart}${offset2}`);
      if (!Number.isNaN(adjusted.getTime())) nyDate = adjusted;
    }
    return nyDate;
  }

  const parsed = new Date(s);
  return Number.isNaN(parsed.getTime()) ? null : parsed;
}

/**
 * Format a timestamp into dual MYT and NY parts.
 * Default format: `YYYY-MM-DD HH:mm MYT | YYYY-MM-DD HH:mm NY`.
 */
export function formatDualParts(rawTs, options = {}) {
  const {
    includeSeconds = false,
    timeOnly = false,
    includeYear = true,
    naiveTimezone = 'NY',
    separator = ' | ',
    nyFirst = false,
    fallback = '-',
  } = options;

  const date = parseTimestampToDate(rawTs, { naiveTimezone });
  if (!date) {
    return { date: null, myt: fallback, ny: fallback, full: fallback };
  }

  const myt = formatZoneParts(date, MY_TIME_ZONE, 'MYT', { includeSeconds, timeOnly, includeYear });
  const ny = formatZoneParts(date, NY_TIME_ZONE, 'NY', { includeSeconds, timeOnly, includeYear });
  const full = nyFirst ? `${ny}${separator}${myt}` : `${myt}${separator}${ny}`;
  return { date, myt, ny, full };
}

/**
 * Format a timestamp with both date and time in MYT and NY.
 * Example: `2027-01-01 07:40 MYT | 2026-12-31 18:40 NY`
 */
export function formatDualDateTime(rawTs, options = {}) {
  return formatDualParts(rawTs, options).full;
}

/**
 * Format a timestamp as time-only in MYT and NY.
 * Example: `07:40:19 MYT | 18:40:19 NY`
 */
export function formatDualTime(rawTs, options = {}) {
  return formatDualParts(rawTs, {
    ...options,
    timeOnly: true,
    includeSeconds: options.includeSeconds ?? true,
  }).full;
}

/**
 * Format duration in seconds to consistent `mm:ss` (zero-padded).
 */
export function formatDurationMmSs(totalSeconds) {
  const num = Number(totalSeconds);
  const safe = Number.isFinite(num) && num > 0 ? Math.floor(num) : 0;
  const mins = Math.floor(safe / 60);
  const secs = safe % 60;
  return `${String(mins).padStart(2, '0')}:${String(secs).padStart(2, '0')}`;
}

/**
 * Format scan interval seconds to human-readable label (e.g. `10-Minute / 600s` or `01:30 / 90s`).
 */
export function formatIntervalLabel(intervalSeconds) {
  const num = Number(intervalSeconds);
  const safe = Number.isFinite(num) && num > 0 ? Math.floor(num) : 300;
  if (safe % 60 === 0) {
    return `${safe / 60}-Minute / ${safe}s`;
  }
  return `${formatDurationMmSs(safe)} / ${safe}s`;
}
