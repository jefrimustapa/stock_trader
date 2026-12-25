/**
 * l0Helpers.js
 * Pure formatting, filtering, sorting, and normalization helpers for the L0 Screener page.
 */

export function toFiniteNumber(val) {
  if (val === null || val === undefined || typeof val === 'boolean') {
    return null;
  }
  if (typeof val === 'string' && val.trim() === '') {
    return null;
  }
  const num = Number(val);
  return Number.isFinite(num) ? num : null;
}

export function isNear52WeekHigh(val, threshold = 5.0) {
  const num = toFiniteNumber(val);
  return num !== null && Math.abs(num) <= threshold;
}

export function formatAdv(val) {
  const num = toFiniteNumber(val);
  if (num === null || num < 0) {
    return '-';
  }
  if (num >= 999950) {
    return `${(num / 1000000).toFixed(1)}M`;
  }
  if (num >= 1000) {
    return `${(num / 1000).toFixed(1)}K`;
  }
  if (num === 0) {
    return '0';
  }
  return num % 1 === 0 ? String(num) : num.toFixed(1);
}

export function formatMarketStatusLabel(marketStatus) {
  const raw = String(marketStatus ?? '').trim().toUpperCase();
  if (raw === 'OPEN') {
    return { raw: 'OPEN', label: 'Open', color: 'success' };
  }
  if (raw === 'PRE_POST') {
    return { raw: 'PRE_POST', label: 'Pre/Post', color: 'warning' };
  }
  if (raw === 'CLOSED') {
    return { raw: 'CLOSED', label: 'Closed', color: 'secondary' };
  }
  return { raw: raw || 'UNKNOWN', label: 'Unknown', color: 'secondary' };
}

export function formatExchangeLabel(exchange) {
  const raw = String(exchange ?? '').trim().toUpperCase();
  if (!raw) return '';
  return raw.replace(/^US_/, '');
}

export function filterWatchlistItems(items, laneFilter = 'ALL', searchQuery = '') {
  if (!Array.isArray(items)) return [];
  const targetLane = String(laneFilter || 'ALL').trim().toUpperCase();
  const q = String(searchQuery || '').trim().toUpperCase();

  return items.filter((item) => {
    if (!item || typeof item !== 'object') return false;
    const itemLane = String(item.lane || '').trim().toUpperCase();
    const matchesLane = targetLane === 'ALL' || itemLane === targetLane;
    if (!matchesLane) return false;
    if (!q) return true;

    const fields = [
      item.symbol,
      item.name || item.company,
      item.exchange,
      formatExchangeLabel(item.exchange),
      itemLane,
      item.interest_zone,
    ];
    return fields.some((f) => String(f ?? '').toUpperCase().includes(q));
  });
}

function getNumericField(item, key) {
  if (!item || typeof item !== 'object') return null;
  let raw;
  switch (key) {
    case 'lane_score':
      raw = item.lane_score;
      break;
    case 'price':
      raw = item.price ?? item.last_price;
      break;
    case 'change_pct':
      raw = item.change_pct ?? item.change;
      break;
    case 'adv_20':
      raw = item.adv_20 ?? item.adv20 ?? item.adv;
      break;
    case 'rs_spy':
      raw = item.rs_spy ?? item.rs_vs_spy ?? item.rs;
      break;
    case 'rvol_15m':
      raw = item.rvol_15m ?? item.rvol15m ?? item.rvol;
      break;
    case 'dist_52w_high': {
      const dist = toFiniteNumber(item.setup_metrics?.dist_to_52w_high_pct ?? item.dist_to_52w_high_pct ?? item.dist_52w_high);
      // Backend SetupMetrics emits positive magnitude (1.80 = 1.8% below high); normalize with Math.abs
      return dist !== null ? Math.abs(dist) : null;
    }
    default:
      return null;
  }
  return toFiniteNumber(raw);
}

const STRING_SORT_KEYS = new Set(['symbol', 'lane']);

export function sortWatchlistItems(items, sortKey = '', sortDir = 'desc') {
  if (!Array.isArray(items)) return [];
  if (!sortKey) return items.slice();
  const dir = sortDir === 'asc' ? 1 : -1;

  return items
    .map((item, idx) => ({ item, idx }))
    .sort((a, b) => {
      if (STRING_SORT_KEYS.has(sortKey)) {
        const av = String(a.item?.[sortKey] ?? '').trim().toUpperCase();
        const bv = String(b.item?.[sortKey] ?? '').trim().toUpperCase();
        if (!av && !bv) return a.idx - b.idx;
        if (!av) return 1;
        if (!bv) return -1;
        const cmp = av.localeCompare(bv);
        return cmp !== 0 ? cmp * dir : a.idx - b.idx;
      }

      const av = getNumericField(a.item, sortKey);
      const bv = getNumericField(b.item, sortKey);
      if (av === null && bv === null) return a.idx - b.idx;
      if (av === null) return 1;
      if (bv === null) return -1;
      if (av === bv) return a.idx - b.idx;
      return av < bv ? -dir : dir;
    })
    .map((entry) => entry.item);
}

export function normalizeDroppedReasons(rawList) {
  if (!Array.isArray(rawList)) return [];
  return rawList
    .filter((entry) => entry && typeof entry === 'object')
    .map((entry) => {
      const actualNum = toFiniteNumber(entry.actual_value);
      const thresholdNum = toFiniteNumber(entry.threshold);

      return {
        symbol: String(entry.symbol || '-').trim(),
        stage: String(entry.stage || 'UNKNOWN').trim(),
        reason: String(entry.reason || '-').trim(),
        actual_value: actualNum,
        threshold: thresholdNum,
      };
    });
}
