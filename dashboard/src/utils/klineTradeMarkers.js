const NY_TIME_ZONE = 'America/New_York';

const INTERVAL_SECONDS = {
  '1m': 60,
  '5m': 300,
  '15m': 900,
};

const nyDateFormatter = new Intl.DateTimeFormat('en-CA', {
  timeZone: NY_TIME_ZONE,
  year: 'numeric',
  month: '2-digit',
  day: '2-digit',
});

const nyPartsFormatter = new Intl.DateTimeFormat('en-US', {
  timeZone: NY_TIME_ZONE,
  year: 'numeric',
  month: '2-digit',
  day: '2-digit',
  hour: '2-digit',
  minute: '2-digit',
  second: '2-digit',
  hourCycle: 'h23',
});

function toFinitePositiveNumber(value) {
  if (value === null || value === undefined || typeof value === 'boolean') return null;
  if (typeof value === 'string' && value.trim() === '') return null;
  const num = Number(value);
  if (!Number.isFinite(num) || num <= 0) return null;
  return num;
}

function getNyWallTimeOffsetMs(utcMs) {
  const parts = nyPartsFormatter.formatToParts(new Date(utcMs));
  const map = {};
  for (const part of parts) {
    if (part.type !== 'literal') map[part.type] = Number(part.value);
  }
  const hour = map.hour === 24 ? 0 : map.hour;
  const asUtcMs = Date.UTC(map.year, map.month - 1, map.day, hour, map.minute, map.second);
  return asUtcMs - utcMs;
}

function nyWallTimeToUnix(year, month, day, hour = 0, minute = 0, second = 0) {
  if (
    month < 1 || month > 12 ||
    day < 1 || day > 31 ||
    hour < 0 || hour > 23 ||
    minute < 0 || minute > 59 ||
    second < 0 || second > 59
  ) {
    return null;
  }
  const guessUtcMs = Date.UTC(year, month - 1, day, hour, minute, second);
  const check = new Date(guessUtcMs);
  if (
    check.getUTCFullYear() !== year ||
    check.getUTCMonth() !== month - 1 ||
    check.getUTCDate() !== day ||
    check.getUTCHours() !== hour ||
    check.getUTCMinutes() !== minute ||
    check.getUTCSeconds() !== second
  ) {
    return null;
  }
  const offset1 = getNyWallTimeOffsetMs(guessUtcMs);
  let adjustedMs = guessUtcMs - offset1;
  const offset2 = getNyWallTimeOffsetMs(adjustedMs);
  if (offset2 !== offset1) {
    adjustedMs = guessUtcMs - offset2;
  }
  return Math.floor(adjustedMs / 1000);
}

/**
 * Normalize a ticker symbol by removing exchange prefix (e.g. `US.KSS` -> `KSS`).
 */
export function normalizeSymbolKey(symbol) {
  if (typeof symbol !== 'string') return '';
  const cleaned = symbol.trim().toUpperCase();
  if (!cleaned) return '';
  const parts = cleaned.split('.');
  return parts[parts.length - 1] || '';
}

/**
 * Format a Unix timestamp (seconds) as YYYY-MM-DD in America/New_York.
 */
export function formatUnixToNyDate(unixSec) {
  const num = toFinitePositiveNumber(unixSec);
  if (num === null) return null;
  return nyDateFormatter.format(new Date(num * 1000));
}

/**
 * Parse a timestamp (Unix seconds/ms, ISO-8601 with TZ, naive NY datetime, or YYYY-MM-DD)
 * into Unix epoch seconds. Returns null for invalid or empty values.
 */
export function parseNyTimestampToUnix(rawTs) {
  if (rawTs === null || rawTs === undefined || typeof rawTs === 'boolean') return null;

  if (typeof rawTs === 'number') {
    if (!Number.isFinite(rawTs) || rawTs <= 0) return null;
    const sec = rawTs > 1e12 ? Math.floor(rawTs / 1000) : Math.floor(rawTs);
    return sec > 0 ? sec : null;
  }

  if (typeof rawTs !== 'string') return null;
  const s = rawTs.trim();
  if (!s) return null;

  // Date-only: YYYY-MM-DD (treated as America/New_York midnight)
  const dateOnlyMatch = s.match(/^(\d{4})-(\d{2})-(\d{2})$/);
  if (dateOnlyMatch) {
    return nyWallTimeToUnix(
      Number(dateOnlyMatch[1]),
      Number(dateOnlyMatch[2]),
      Number(dateOnlyMatch[3]),
      0, 0, 0
    );
  }

  // Naive datetime: YYYY-MM-DD HH:MM(:SS)?(.sss)? or with T separator (treated as America/New_York)
  const naiveMatch = s.match(/^(\d{4})-(\d{2})-(\d{2})[ T](\d{2}):(\d{2})(?::(\d{2}))?(?:\.\d+)?$/);
  if (naiveMatch) {
    return nyWallTimeToUnix(
      Number(naiveMatch[1]),
      Number(naiveMatch[2]),
      Number(naiveMatch[3]),
      Number(naiveMatch[4]),
      Number(naiveMatch[5]),
      naiveMatch[6] ? Number(naiveMatch[6]) : 0
    );
  }

  // ISO-8601 with explicit timezone (Z or +/-HH:MM or +/-HHMM)
  if (/[zZ]$|[+-]\d{2}:?\d{2}$/.test(s)) {
    const parsedMs = Date.parse(s);
    if (!Number.isFinite(parsedMs) || parsedMs <= 0) return null;
    return Math.floor(parsedMs / 1000);
  }

  return null;
}

/**
 * Filter and normalize filled BUY/SELL orders for the target symbol.
 */
export function normalizeFilledOrders(orders, targetSymbol) {
  if (!Array.isArray(orders)) return [];
  const targetKey = normalizeSymbolKey(targetSymbol);
  if (!targetKey) return [];

  const result = [];
  for (const raw of orders) {
    if (!raw || typeof raw !== 'object') continue;
    if (normalizeSymbolKey(raw.symbol) !== targetKey) continue;

    const status = String(raw.status || '').trim().toUpperCase();
    if (status !== 'FILLED') continue;

    const side = String(raw.order_side || raw.side || '').trim().toUpperCase();
    if (side !== 'BUY' && side !== 'SELL') continue;

    const dealtPrice = toFinitePositiveNumber(raw.dealt_avg_price);
    const entryPrice = toFinitePositiveNumber(raw.entry_price);
    const price = dealtPrice ?? entryPrice;
    if (price === null) continue;

    const dealtQty = toFinitePositiveNumber(raw.dealt_qty);
    const orderQty = toFinitePositiveNumber(raw.quantity);
    const qty = dealtQty ?? orderQty;
    if (qty === null) continue;

    const rawTime = raw.filled_at ?? raw.executed_at ?? raw.created_at;
    const unixSec = parseNyTimestampToUnix(rawTime);
    if (unixSec === null) continue;

    result.push({
      id: raw.id ?? raw.order_id ?? `${side}-${unixSec}-${price}`,
      orderId: raw.order_id ?? null,
      symbol: raw.symbol,
      side,
      price,
      qty,
      unixSec,
      nyDate: formatUnixToNyDate(unixSec),
      createdAt: rawTime,
    });
  }

  result.sort((a, b) => a.unixSec - b.unixSec);
  return result;
}

function getIntervalSeconds(interval) {
  const key = String(interval || 'day').trim().toLowerCase();
  return INTERVAL_SECONDS[key] || null;
}

function findMatchingCandle(sortedCandles, order, isDaily, intervalSec) {
  if (!sortedCandles.length) return null;

  if (isDaily) {
    if (!order.nyDate) return null;
    for (const c of sortedCandles) {
      if (c.dateKey === order.nyDate) return c;
    }
    return null;
  }

  // Binary search for largest candle time <= order.unixSec
  let lo = 0;
  let hi = sortedCandles.length - 1;
  let candidate = null;
  while (lo <= hi) {
    const mid = (lo + hi) >> 1;
    const c = sortedCandles[mid];
    if (c.unixSec <= order.unixSec) {
      candidate = c;
      lo = mid + 1;
    } else {
      hi = mid - 1;
    }
  }
  if (!candidate) return null;
  if (order.unixSec < candidate.unixSec + intervalSec) {
    return candidate;
  }
  return null;
}

/**
 * Build lightweight-charts v5 series markers and candle-indexed trade map from
 * formatted candles and paper orders.
 */
export function buildTradeMarkers(candles, orders, targetSymbol, interval = 'day', options = {}) {
  const buyColor = options.buyColor || '#28C76F';
  const sellColor = options.sellColor || '#EA5455';

  const normalizedOrders = normalizeFilledOrders(orders, targetSymbol);
  const byCandleTime = new Map();

  if (!Array.isArray(candles) || candles.length === 0 || normalizedOrders.length === 0) {
    return {
      markers: [],
      byCandleTime,
      matchedCount: 0,
      outOfRangeCount: normalizedOrders.length,
    };
  }

  const intervalSec = getIntervalSeconds(interval);
  const isDaily = intervalSec === null;

  const indexedCandles = [];
  for (const c of candles) {
    if (!c || c.time === undefined || c.time === null) continue;
    if (isDaily) {
      const dateKey = typeof c.time === 'number'
        ? formatUnixToNyDate(c.time)
        : String(c.time).split(' ')[0];
      if (!dateKey || !/^\d{4}-\d{2}-\d{2}$/.test(dateKey)) continue;
      indexedCandles.push({ time: c.time, dateKey, sortKey: dateKey });
    } else {
      const unixSec = typeof c.time === 'number' ? c.time : parseNyTimestampToUnix(c.time);
      if (unixSec === null) continue;
      indexedCandles.push({ time: c.time, unixSec, sortKey: unixSec });
    }
  }

  indexedCandles.sort((a, b) => {
    if (a.sortKey < b.sortKey) return -1;
    if (a.sortKey > b.sortKey) return 1;
    return 0;
  });

  // Group matched fills by `${candleTime}::${side}`
  const groups = new Map();
  let matchedCount = 0;
  let outOfRangeCount = 0;

  for (const order of normalizedOrders) {
    const candle = findMatchingCandle(indexedCandles, order, isDaily, intervalSec);
    if (!candle) {
      outOfRangeCount += 1;
      continue;
    }
    matchedCount += 1;

    const candleKey = String(candle.time);
    if (!byCandleTime.has(candleKey)) {
      byCandleTime.set(candleKey, []);
    }
    byCandleTime.get(candleKey).push(order);

    const groupKey = `${candleKey}::${order.side}`;
    if (!groups.has(groupKey)) {
      groups.set(groupKey, {
        time: candle.time,
        sortKey: candle.sortKey,
        side: order.side,
        fills: [],
      });
    }
    groups.get(groupKey).fills.push(order);
  }

  const orderedGroups = Array.from(groups.values()).sort((a, b) => {
    if (a.sortKey < b.sortKey) return -1;
    if (a.sortKey > b.sortKey) return 1;
    if (a.side === b.side) return 0;
    return a.side === 'BUY' ? -1 : 1;
  });

  const markers = orderedGroups.map((g) => {
    const isBuy = g.side === 'BUY';
    const totalQty = g.fills.reduce((sum, f) => sum + f.qty, 0);
    const totalNotional = g.fills.reduce((sum, f) => sum + f.price * f.qty, 0);
    const avgPrice = totalQty > 0 ? totalNotional / totalQty : g.fills[0].price;
    const prefix = isBuy ? 'B' : 'S';
    const qtyLabel = Number.isInteger(totalQty) ? String(totalQty) : totalQty.toFixed(2);
    const text = g.fills.length > 1
      ? `${prefix} x${g.fills.length} (${qtyLabel}) @ $${avgPrice.toFixed(2)}`
      : `${prefix} ${qtyLabel} @ $${avgPrice.toFixed(2)}`;

    return {
      time: g.time,
      position: isBuy ? 'belowBar' : 'aboveBar',
      color: isBuy ? buyColor : sellColor,
      shape: isBuy ? 'arrowUp' : 'arrowDown',
      text,
    };
  });

  return {
    markers,
    byCandleTime,
    matchedCount,
    outOfRangeCount,
  };
}
