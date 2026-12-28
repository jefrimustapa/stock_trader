export function toFiniteNumber(value) {
  if (typeof value === 'number') {
    return Number.isFinite(value) ? value : null;
  }
  if (typeof value === 'string') {
    const trimmed = value.trim();
    if (trimmed === '') return null;
    const num = Number(trimmed);
    return Number.isFinite(num) ? num : null;
  }
  return null;
}

export function toFinitePositivePrice(value) {
  const num = toFiniteNumber(value);
  return num !== null && num > 0 ? num : null;
}

function getCandleSortKey(candle) {
  if (!candle || typeof candle !== 'object') return null;
  const raw = candle.timestamp ?? candle.time;
  if (typeof raw === 'number' && Number.isFinite(raw)) return raw;
  if (typeof raw === 'string' && raw.trim() !== '') {
    const parsed = Date.parse(raw);
    if (Number.isFinite(parsed)) return parsed;
  }
  return null;
}

function sortCandlesChronologically(candles) {
  if (!Array.isArray(candles)) return [];
  return candles
    .filter((c) => c && typeof c === 'object')
    .map((c, idx) => ({ candle: c, key: getCandleSortKey(c), idx }))
    .sort((a, b) => {
      if (a.key !== null && b.key !== null && a.key !== b.key) {
        return a.key - b.key;
      }
      return a.idx - b.idx;
    })
    .map((item) => item.candle);
}

/**
 * Compute daily percent change from chronologically sorted candles:
 * ((latest.close - previous.close) / previous.close) * 100.
 * Returns null if fewer than 2 valid positive closes exist.
 */
export function computeDailyChangeFromCandles(candles) {
  const sorted = sortCandlesChronologically(candles);
  const validCloses = sorted
    .map((c) => toFinitePositivePrice(c.close))
    .filter((p) => p !== null);

  if (validCloses.length < 2) return null;
  const latest = validCloses[validCloses.length - 1];
  const prev = validCloses[validCloses.length - 2];
  if (prev <= 0) return null;

  const pct = ((latest - prev) / prev) * 100;
  return Number.isFinite(pct) ? pct : null;
}

/**
 * Resolve K-Line drawer header price and change percent.
 * Prefers loaded healthy candle close over caller stock.price (which may be a stale order fill price).
 * Returns changePct=null when no real daily baseline or caller change_pct exists (so UI hides fake +0.00%).
 */
export function computeKlineHeaderMetrics({
  stock,
  klineData,
  interval = 'day',
  cachedDailyChangePct = null,
} = {}) {
  const targetSym = typeof stock?.symbol === 'string' ? stock.symbol.trim().toUpperCase() : '';
  const dataSym = typeof klineData?.symbol === 'string' ? klineData.symbol.trim().toUpperCase() : '';
  const symbolMatches = !targetSym || !dataSym || targetSym === dataSym || targetSym.split('.').pop() === dataSym.split('.').pop();

  const isHealthy =
    symbolMatches &&
    klineData?.status === 'HEALTHY' &&
    Array.isArray(klineData.candles) &&
    klineData.candles.length > 0;

  const sortedCandles = isHealthy ? sortCandlesChronologically(klineData.candles) : [];
  let latestClose = null;
  for (let i = sortedCandles.length - 1; i >= 0; i -= 1) {
    const p = toFinitePositivePrice(sortedCandles[i]?.close);
    if (p !== null) {
      latestClose = p;
      break;
    }
  }

  const callerPrice =
    toFinitePositivePrice(stock?.price) ??
    toFinitePositivePrice(stock?.close) ??
    0;
  const price = latestClose ?? callerPrice;

  const callerChange =
    toFiniteNumber(stock?.change_pct) ??
    toFiniteNumber(stock?.change);

  let changePct = null;
  const normInterval = String(interval || 'day').trim().toLowerCase();
  if (normInterval === 'day') {
    changePct = isHealthy
      ? computeDailyChangeFromCandles(sortedCandles) ?? callerChange
      : callerChange;
  } else {
    const cached = toFiniteNumber(cachedDailyChangePct);
    changePct = cached ?? callerChange;
  }

  return {
    price,
    changePct,
    isPositive: changePct !== null ? changePct >= 0 : true,
    source: latestClose !== null ? 'kline' : 'caller',
  };
}
