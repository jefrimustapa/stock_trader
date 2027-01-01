/**
 * Pure helper utilities for the K-Line Quota dashboard (#/quota).
 * Unified thresholds: WARNING >= 75%, CRITICAL >= 90%.
 */
import { formatDualDateTime, parseTimestampToDate } from './timeFormat.js';

export const QUOTA_WARNING_THRESHOLD = 75;
export const QUOTA_CRITICAL_THRESHOLD = 90;

export function toFiniteNumber(value) {
  if (value === null || value === undefined || typeof value === 'boolean') {
    return null;
  }
  if (typeof value === 'string' && value.trim() === '') {
    return null;
  }
  const num = Number(value);
  return Number.isFinite(num) ? num : null;
}

/**
 * Resolve unified quota status badge metadata from connection state and percent used.
 */
export function getQuotaStatusMeta(isConnected, percentUsed) {
  if (!isConnected) {
    return { level: 'unavailable', label: 'UNAVAILABLE', tone: 'error', severityLabel: 'Unavailable' };
  }
  const pct = toFiniteNumber(percentUsed);
  const safePct = pct === null ? 0 : Math.max(0, pct);
  if (safePct >= QUOTA_CRITICAL_THRESHOLD) {
    return { level: 'critical', label: 'CRITICAL', tone: 'error', severityLabel: 'High' };
  }
  if (safePct >= QUOTA_WARNING_THRESHOLD) {
    return { level: 'warning', label: 'WARNING', tone: 'warning', severityLabel: 'Moderate' };
  }
  return { level: 'healthy', label: 'HEALTHY', tone: 'success', severityLabel: 'Low' };
}

/**
 * Normalize a single quota counter row's expiry status and numeric days remaining.
 */
export function isCounterExpired(row) {
  if (!row) return false;
  if (row.status === 'EXPIRED') return true;
  const days = toFiniteNumber(row.days_remaining);
  return days !== null && days <= 0;
}

/**
 * Compute summary metrics across retrieved Moomoo K-line symbols.
 */
export function computeQuotaSummary(counters) {
  const list = Array.isArray(counters) ? counters : [];
  let inWatchlist = 0;
  let removed = 0;
  let expired = 0;
  let due3d = 0;
  let due4to7d = 0;
  let due8to14d = 0;
  let due15to30d = 0;
  let nearestExpiry = null;

  for (const row of list) {
    if (!row) continue;
    if (row.in_watchlist) {
      inWatchlist += 1;
    } else {
      removed += 1;
    }

    const days = toFiniteNumber(row.days_remaining);
    if (isCounterExpired(row)) {
      expired += 1;
      continue;
    }
    if (days === null) continue;

    if (days <= 3) due3d += 1;
    else if (days <= 7) due4to7d += 1;
    else if (days <= 14) due8to14d += 1;
    else due15to30d += 1;

    if (nearestExpiry === null || days < nearestExpiry.daysRemaining) {
      nearestExpiry = {
        symbol: row.symbol || row.code || '-',
        daysRemaining: days,
        expiresAt: row.expires_at || null,
      };
    }
  }

  return {
    total: list.length,
    inWatchlist,
    removed,
    expired,
    expiring7d: due3d + due4to7d,
    buckets: {
      due3d,
      due4to7d,
      due8to14d,
      due15to30d,
      expired,
    },
    nearestExpiry,
  };
}

/**
 * Filter and sort quota counter rows safely without mutating the input array.
 */
export function filterAndSortCounters(counters, options = {}) {
  const list = Array.isArray(counters) ? counters : [];
  const {
    query = '',
    filter = 'all',
    sortBy = 'days_remaining',
    sortDir = 'asc',
  } = options;

  const q = String(query || '').trim().toUpperCase();

  const filtered = list.filter((item) => {
    if (!item) return false;
    const expired = isCounterExpired(item);
    const days = toFiniteNumber(item.days_remaining);

    if (filter === 'in_watchlist' && !item.in_watchlist) return false;
    if (filter === 'removed' && item.in_watchlist) return false;
    if (filter === 'expired' && !expired) return false;
    if (filter === 'expiring_3d' && (expired || days === null || days > 3)) return false;
    if (filter === 'expiring_4_7d' && (expired || days === null || days <= 3 || days > 7)) return false;
    if (filter === 'expiring_7d' && (expired || days === null || days > 7)) return false;
    if (filter === 'expiring_8_14d' && (expired || days === null || days <= 7 || days > 14)) return false;
    if (filter === 'expiring_15_30d' && (expired || days === null || days <= 14)) return false;

    if (!q) return true;
    const sym = String(item.symbol || item.code || '').toUpperCase();
    const name = String(item.name || '').toUpperCase();
    return sym.includes(q) || name.includes(q);
  });

  const dir = sortDir === 'desc' ? -1 : 1;

  const parseTime = (val) => {
    if (!val) return null;
    const ms = new Date(val).getTime();
    return Number.isFinite(ms) ? ms : null;
  };

  return filtered.slice().sort((a, b) => {
    if (sortBy === 'symbol') {
      const sa = String(a.symbol || a.code || '');
      const sb = String(b.symbol || b.code || '');
      return sa.localeCompare(sb) * dir;
    }
    if (sortBy === 'request_time') {
      const ta = parseTime(a.request_time);
      const tb = parseTime(b.request_time);
      if (ta === null && tb === null) return 0;
      if (ta === null) return 1;
      if (tb === null) return -1;
      return (ta - tb) * dir;
    }
    if (sortBy === 'expires_at') {
      const ea = parseTime(a.expires_at);
      const eb = parseTime(b.expires_at);
      if (ea === null && eb === null) return 0;
      if (ea === null) return 1;
      if (eb === null) return -1;
      return (ea - eb) * dir;
    }
    if (sortBy === 'watchlist') {
      const wa = a.in_watchlist ? 1 : 0;
      const wb = b.in_watchlist ? 1 : 0;
      if (wa !== wb) return (wa - wb) * dir;
      return String(a.symbol || a.code || '').localeCompare(String(b.symbol || b.code || ''));
    }
    // Default: days_remaining (nulls always last)
    const da = toFiniteNumber(a.days_remaining);
    const db = toFiniteNumber(b.days_remaining);
    if (da === null && db === null) return 0;
    if (da === null) return 1;
    if (db === null) return -1;
    if (da !== db) return (da - db) * dir;
    return String(a.symbol || a.code || '').localeCompare(String(b.symbol || b.code || ''));
  });
}

/**
 * Format ISO or timestamp string with dual MYT | NY label by default.
 * Pass `timeZone` explicitly to format in a single timezone.
 */
export function formatQuotaDate(isoStr, timeZone = undefined) {
  if (!isoStr) return '-';
  if (!timeZone) {
    return formatDualDateTime(isoStr, {
      includeSeconds: true,
      naiveTimezone: 'UTC',
      fallback: String(isoStr),
    });
  }
  try {
    const d = parseTimestampToDate(isoStr, { naiveTimezone: 'UTC' });
    if (!d) return String(isoStr);
    const opts = {
      year: 'numeric',
      month: 'short',
      day: '2-digit',
      hour: '2-digit',
      minute: '2-digit',
      second: '2-digit',
      hour12: false,
      timeZoneName: 'short',
      timeZone,
    };
    return d.toLocaleString('en-US', opts);
  } catch (e) {
    return String(isoStr);
  }
}

/**
 * Escape a CSV cell value and neutralize spreadsheet formula injection (=, +, -, @, tab, CR).
 */
export function escapeCsvCell(value) {
  if (value === null || value === undefined) return '';
  let str = String(value);
  if (/^[=+\-@\t\r]/.test(str)) {
    str = `'${str}`;
  }
  if (/[",\n\r]/.test(str)) {
    return `"${str.replace(/"/g, '""')}"`;
  }
  return str;
}

/**
 * Build CSV string for the currently displayed K-line quota rows.
 */
export function buildQuotaCsv(rows) {
  const headers = [
    'Symbol',
    'Name',
    'Request Time',
    'Expiration Date',
    'Days Remaining',
    'Status',
    'Watchlist Status',
  ];
  const lines = [headers.map(escapeCsvCell).join(',')];
  const list = Array.isArray(rows) ? rows : [];

  for (const row of list) {
    if (!row) continue;
    const expired = isCounterExpired(row);
    const cells = [
      row.symbol || row.code || '',
      row.name && row.name !== 'N/A' ? row.name : '',
      row.request_time || '',
      row.expires_at || '',
      row.days_remaining === null || row.days_remaining === undefined ? '' : row.days_remaining,
      expired ? 'EXPIRED' : (row.status || 'ACTIVE'),
      row.in_watchlist ? 'IN WATCHLIST' : 'REMOVED',
    ];
    lines.push(cells.map(escapeCsvCell).join(','));
  }

  return lines.join('\n');
}
