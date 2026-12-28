import assert from 'node:assert/strict';
import {
  toFiniteNumber,
  toFinitePositivePrice,
  computeDailyChangeFromCandles,
  computeKlineHeaderMetrics,
} from './src/utils/klineHeaderMetrics.js';

let passed = 0;
function test(name, fn) {
  fn();
  passed += 1;
  console.log(`PASS: ${name}`);
}

test('regression: AgentsPage order fill price 23.13 is overridden by 1D candle close 22.97 and daily %', () => {
  const res = computeKlineHeaderMetrics({
    stock: { symbol: 'US.KSS', name: 'US.KSS', price: 23.13 },
    klineData: {
      status: 'HEALTHY',
      candles: [
        { time: '2026-12-27', close: 22.0 },
        { time: '2026-12-28', close: 22.97 },
      ],
    },
    interval: 'day',
    cachedDailyChangePct: null,
  });
  assert.equal(res.price, 22.97);
  assert.equal(res.source, 'kline');
  assert.ok(Math.abs(res.changePct - 4.409090909) < 1e-6);
  assert.equal(res.isPositive, true);
});

test('computeDailyChangeFromCandles sorts unsorted candles chronologically', () => {
  const pct = computeDailyChangeFromCandles([
    { time: '2026-12-28', close: 22.97 },
    { time: '2026-12-27', close: 22.0 },
  ]);
  assert.ok(Math.abs(pct - 4.409090909) < 1e-6);
});

test('intraday keeps latest candle close and uses cached 1D change %, or null when missing', () => {
  const withCache = computeKlineHeaderMetrics({
    stock: { symbol: 'US.KSS', price: 23.13 },
    klineData: {
      status: 'HEALTHY',
      candles: [
        { time: 1798038000, close: 22.9 },
        { time: 1798038900, close: 23.05 },
      ],
    },
    interval: '15m',
    cachedDailyChangePct: -1.25,
  });
  assert.equal(withCache.price, 23.05);
  assert.equal(withCache.changePct, -1.25);
  assert.equal(withCache.isPositive, false);

  const withoutCache = computeKlineHeaderMetrics({
    stock: { symbol: 'US.KSS', price: 23.13 },
    klineData: {
      status: 'HEALTHY',
      candles: [
        { time: 1798038000, close: 22.9 },
        { time: 1798038900, close: 23.05 },
      ],
    },
    interval: '15m',
    cachedDailyChangePct: null,
  });
  assert.equal(withoutCache.price, 23.05);
  assert.equal(withoutCache.changePct, null);
});

test('boundary values reject bool, NaN, Infinity, empty, zero/negative prices', () => {
  assert.equal(toFinitePositivePrice(0), null);
  assert.equal(toFinitePositivePrice(-5), null);
  assert.equal(toFinitePositivePrice(true), null);
  assert.equal(toFinitePositivePrice(NaN), null);
  assert.equal(toFinitePositivePrice(Infinity), null);
  assert.equal(toFinitePositivePrice(''), null);
  assert.equal(toFiniteNumber(false), null);
  assert.equal(toFiniteNumber('   '), null);
  assert.equal(toFiniteNumber([]), null);
  assert.equal(toFiniteNumber([5]), null);
  assert.equal(toFiniteNumber({}), null);
  assert.equal(toFiniteNumber(0), 0);

  assert.equal(computeDailyChangeFromCandles([]), null);
  assert.equal(computeDailyChangeFromCandles([{ time: '2026-12-28', close: 22.97 }]), null);

  // HEALTHY with empty candles falls back to caller
  const healthyEmpty = computeKlineHeaderMetrics({
    stock: { symbol: 'US.KSS', price: 23.13, change_pct: 1.5 },
    klineData: { status: 'HEALTHY', candles: [] },
    interval: 'day',
  });
  assert.equal(healthyEmpty.price, 23.13);
  assert.equal(healthyEmpty.changePct, 1.5);
  assert.equal(healthyEmpty.source, 'caller');

  // Single 1D candle falls back to caller change_pct
  const singleCandleCaller = computeKlineHeaderMetrics({
    stock: { symbol: 'US.KSS', price: 23.13, change_pct: 2.25 },
    klineData: { status: 'HEALTHY', symbol: 'US.KSS', candles: [{ time: '2026-12-28', close: 22.97 }] },
    interval: 'day',
  });
  assert.equal(singleCandleCaller.price, 22.97);
  assert.equal(singleCandleCaller.changePct, 2.25);

  // Cross-symbol klineData is ignored
  const wrongSym = computeKlineHeaderMetrics({
    stock: { symbol: 'US.AAPL', price: 185.0, change_pct: 0.75 },
    klineData: { status: 'HEALTHY', symbol: 'US.KSS', candles: [{ time: '2026-12-28', close: 22.97 }] },
    interval: 'day',
  });
  assert.equal(wrongSym.price, 185.0);
  assert.equal(wrongSym.changePct, 0.75);
  assert.equal(wrongSym.source, 'caller');

  const fallback = computeKlineHeaderMetrics({
    stock: { symbol: 'US.KSS', price: 23.13, change_pct: -0.5 },
    klineData: { status: 'UNAVAILABLE', candles: [] },
    interval: 'day',
  });
  assert.equal(fallback.price, 23.13);
  assert.equal(fallback.changePct, -0.5);
  assert.equal(fallback.source, 'caller');
});

console.log(`ALL ${passed} TESTS PASSED`);
