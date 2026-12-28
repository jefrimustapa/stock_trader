import assert from 'node:assert/strict';
import {
  normalizeSymbolKey,
  parseNyTimestampToUnix,
  formatUnixToNyDate,
  normalizeFilledOrders,
  buildTradeMarkers,
} from './src/utils/klineTradeMarkers.js';

let passed = 0;
function test(name, fn) {
  fn();
  passed += 1;
  console.log(`PASS: ${name}`);
}

test('normalizeSymbolKey strips US prefix and uppercases', () => {
  assert.equal(normalizeSymbolKey('US.kss'), 'KSS');
  assert.equal(normalizeSymbolKey('  aapl '), 'AAPL');
  assert.equal(normalizeSymbolKey(''), '');
  assert.equal(normalizeSymbolKey(null), '');
});

test('parseNyTimestampToUnix handles EST, EDT, ISO, naive NY, date-only, and invalid inputs', () => {
  // Winter EST (UTC-5): 2026-12-23 16:45:00 NY == 2026-12-23T21:45:00Z
  const nyWinter = parseNyTimestampToUnix('2026-12-23 16:45:00');
  const utcWinter = parseNyTimestampToUnix('2026-12-23T21:45:00Z');
  assert.equal(nyWinter, utcWinter);
  assert.equal(formatUnixToNyDate(nyWinter), '2026-12-23');

  // Summer EDT (UTC-4): 2026-07-15 10:00:00 NY == 2026-07-15T14:00:00Z
  const nySummer = parseNyTimestampToUnix('2026-07-15 10:00:00');
  const utcSummer = parseNyTimestampToUnix('2026-07-15T14:00:00Z');
  assert.equal(nySummer, utcSummer);

  // Offset ISO (+08:00 MYT): 2026-12-24T05:45:00+08:00 == 2026-12-23T21:45:00Z
  assert.equal(parseNyTimestampToUnix('2026-12-24T05:45:00+08:00'), utcWinter);

  // Date-only
  const d = parseNyTimestampToUnix('2026-12-23');
  assert.equal(formatUnixToNyDate(d), '2026-12-23');

  // Unix ms vs seconds
  assert.equal(parseNyTimestampToUnix(utcWinter * 1000), utcWinter);
  assert.equal(parseNyTimestampToUnix(utcWinter), utcWinter);

  // Invalid / boundary inputs
  assert.equal(parseNyTimestampToUnix(''), null);
  assert.equal(parseNyTimestampToUnix('   '), null);
  assert.equal(parseNyTimestampToUnix(null), null);
  assert.equal(parseNyTimestampToUnix(undefined), null);
  assert.equal(parseNyTimestampToUnix(true), null);
  assert.equal(parseNyTimestampToUnix(false), null);
  assert.equal(parseNyTimestampToUnix(NaN), null);
  assert.equal(parseNyTimestampToUnix(Infinity), null);
  assert.equal(parseNyTimestampToUnix(-100), null);
  assert.equal(parseNyTimestampToUnix(0), null);
  assert.equal(parseNyTimestampToUnix('2026-02-31 10:00:00'), null);
  assert.equal(parseNyTimestampToUnix('2026-13-01'), null);
  assert.equal(parseNyTimestampToUnix('not-a-date'), null);
});

test('normalizeFilledOrders enforces FILLED status, symbol match, finite positive price & qty', () => {
  const orders = [
    { id: 1, symbol: 'KSS', order_side: 'BUY', status: 'FILLED', quantity: 10, dealt_qty: 8, entry_price: 22.0, dealt_avg_price: 22.15, created_at: '2026-12-23T15:00:00Z' },
    { id: 2, symbol: 'US.KSS', order_side: 'SELL', status: 'SUBMITTED', quantity: 5, entry_price: 23.0, created_at: '2026-12-23T16:00:00Z' },
    { id: 3, symbol: 'AAPL', order_side: 'BUY', status: 'FILLED', quantity: 5, entry_price: 200.0, created_at: '2026-12-23T16:00:00Z' },
    { id: 4, symbol: 'US.KSS', order_side: 'BUY', status: 'FILLED', quantity: 0, entry_price: 22.0, created_at: '2026-12-23T16:00:00Z' },
    { id: 5, symbol: 'US.KSS', order_side: 'BUY', status: 'FILLED', quantity: 5, entry_price: NaN, created_at: '2026-12-23T16:00:00Z' },
    { id: 6, symbol: 'US.KSS', order_side: 'BUY', status: 'FILLED', quantity: true, entry_price: 22.0, created_at: '2026-12-23T16:00:00Z' },
    { id: 7, symbol: 'US.KSS', order_side: 'BUY', status: 'FILLED', quantity: 5, entry_price: Infinity, created_at: '2026-12-23T16:00:00Z' },
    { id: 8, symbol: 'US.KSS', order_side: 'HOLD', status: 'FILLED', quantity: 5, entry_price: 22.0, created_at: '2026-12-23T16:00:00Z' },
    { id: 9, symbol: 'US.KSS', order_side: 'SELL', status: 'FILLED', quantity: 4, dealt_qty: 0, entry_price: 23.5, dealt_avg_price: 0, created_at: '2026-12-23 11:30:00' },
  ];
  const res = normalizeFilledOrders(orders, 'US.KSS');
  assert.equal(res.length, 2);
  assert.equal(res[0].id, 1);
  assert.equal(res[0].qty, 8);
  assert.equal(res[0].price, 22.15);
  assert.equal(res[1].id, 9);
  assert.equal(res[1].qty, 4);
  assert.equal(res[1].price, 23.5);
});

test('buildTradeMarkers aligns daily candles by NY date including late-evening UTC timestamps', () => {
  const candles = [
    { time: '2026-12-23', open: 22.0, high: 22.8, low: 21.9, close: 22.5 },
    { time: '2026-12-24', open: 22.5, high: 23.2, low: 22.1, close: 23.1 },
  ];
  const orders = [
    // 2026-12-24T00:30:00Z == 2026-12-23 19:30:00 NY (must match 2026-12-23!)
    { id: 1, symbol: 'US.KSS', order_side: 'BUY', status: 'FILLED', quantity: 10, entry_price: 22.2, created_at: '2026-12-24T00:30:00Z' },
    { id: 2, symbol: 'US.KSS', order_side: 'SELL', status: 'FILLED', quantity: 10, entry_price: 23.1, created_at: '2026-12-24 10:00:00' },
    { id: 3, symbol: 'US.KSS', order_side: 'BUY', status: 'FILLED', quantity: 5, entry_price: 21.0, created_at: '2026-12-20 10:00:00' },
  ];
  const out = buildTradeMarkers(candles, orders, 'US.KSS', 'day');
  assert.equal(out.matchedCount, 2);
  assert.equal(out.outOfRangeCount, 1);
  assert.equal(out.markers.length, 2);
  assert.equal(out.markers[0].time, '2026-12-23');
  assert.equal(out.markers[0].position, 'belowBar');
  assert.equal(out.markers[0].shape, 'arrowUp');
  assert.equal(out.markers[0].text, 'B 10 @ $22.20');
  assert.equal(out.markers[1].time, '2026-12-24');
  assert.equal(out.markers[1].position, 'aboveBar');
  assert.equal(out.markers[1].shape, 'arrowDown');
  assert.equal(out.markers[1].text, 'S 10 @ $23.10');
});

test('buildTradeMarkers aligns 15m intraday candles and groups same-candle same-side fills', () => {
  const t1 = parseNyTimestampToUnix('2026-12-23 10:00:00');
  const t2 = parseNyTimestampToUnix('2026-12-23 10:15:00');
  const candles = [
    { time: t1, open: 22.0, high: 22.5, low: 21.9, close: 22.4 },
    { time: t2, open: 22.4, high: 23.0, low: 22.3, close: 22.9 },
  ];
  const orders = [
    { id: 1, symbol: 'US.KSS', order_side: 'BUY', status: 'FILLED', quantity: 10, entry_price: 22.0, created_at: '2026-12-23 10:02:00' },
    // Same candle via UTC ISO equivalent of 10:14:59 NY
    { id: 2, symbol: 'KSS', order_side: 'BUY', status: 'FILLED', quantity: 10, entry_price: 22.2, created_at: '2026-12-23T15:14:59Z' },
    // Same candle SELL -> separate marker after BUY
    { id: 3, symbol: 'US.KSS', order_side: 'SELL', status: 'FILLED', quantity: 5, entry_price: 22.4, created_at: '2026-12-23 10:10:00' },
    // Exactly at t2 boundary belongs to t2, not t1
    { id: 4, symbol: 'US.KSS', order_side: 'SELL', status: 'FILLED', quantity: 15, entry_price: 22.9, created_at: '2026-12-23 10:15:00' },
    // Out of range after t2 + 15m
    { id: 5, symbol: 'US.KSS', order_side: 'BUY', status: 'FILLED', quantity: 5, entry_price: 23.0, created_at: '2026-12-23 10:30:00' },
  ];
  const out = buildTradeMarkers(candles, orders, 'US.KSS', '15m');
  assert.equal(out.matchedCount, 4);
  assert.equal(out.outOfRangeCount, 1);
  assert.equal(out.markers.length, 3);
  assert.equal(out.markers[0].time, t1);
  assert.equal(out.markers[0].text, 'B x2 (20) @ $22.10');
  assert.equal(out.markers[1].time, t1);
  assert.equal(out.markers[1].text, 'S 5 @ $22.40');
  assert.equal(out.markers[2].time, t2);
  assert.equal(out.markers[2].text, 'S 15 @ $22.90');
  assert.equal(out.byCandleTime.get(String(t1)).length, 3);
  assert.equal(out.byCandleTime.get(String(t2)).length, 1);
});

test('buildTradeMarkers handles numeric Unix daily candle times and empty inputs cleanly', () => {
  const dayUnix = parseNyTimestampToUnix('2026-12-23 12:00:00');
  const dailyNumRes = buildTradeMarkers(
    [{ time: dayUnix, open: 22, high: 23, low: 21, close: 22.5 }],
    [{ id: 1, symbol: 'US.KSS', order_side: 'BUY', status: 'FILLED', quantity: 5, entry_price: 22.1, created_at: '2026-12-23T18:00:00Z' }],
    'US.KSS',
    'day'
  );
  assert.equal(dailyNumRes.matchedCount, 1);
  assert.equal(dailyNumRes.markers[0].time, dayUnix);

  assert.deepEqual(buildTradeMarkers([], [], 'US.KSS', 'day').markers, []);
  const res = buildTradeMarkers([{ time: '2026-12-23' }], null, 'US.KSS', 'day');
  assert.equal(res.matchedCount, 0);
  assert.equal(res.outOfRangeCount, 0);
});

console.log(`ALL ${passed} TESTS PASSED`);
