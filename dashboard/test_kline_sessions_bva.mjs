import assert from 'node:assert/strict';
import {
  getDefaultKlineInterval,
  getUsMarketSession,
  getNyDateKey,
  groupCandlesBySession,
  getNextKlineCandleLimit,
  getSessionMeta,
  formatNyCrosshairTime,
  formatNyTickMark,
} from './src/utils/klineSessions.js';

// 1. Default interval by trading mode (BVA)
assert.equal(getDefaultKlineInterval('DAY'), '15m');
assert.equal(getDefaultKlineInterval('day'), '15m');
assert.equal(getDefaultKlineInterval(' Day '), '15m');
assert.equal(getDefaultKlineInterval('SWING'), 'day');
assert.equal(getDefaultKlineInterval('swing'), 'day');
assert.equal(getDefaultKlineInterval(''), 'day');
assert.equal(getDefaultKlineInterval(null), 'day');
assert.equal(getDefaultKlineInterval(undefined), 'day');
assert.equal(getDefaultKlineInterval('UNKNOWN'), 'day');
assert.equal(getDefaultKlineInterval(123), 'day');

// 2. US market session boundaries in EST (winter: 2026-12-30, UTC-5)
assert.equal(getUsMarketSession('2026-12-30 03:59:00'), 'OVN');
assert.equal(getUsMarketSession('2026-12-30 04:00:00'), 'PRE');
assert.equal(getUsMarketSession('2026-12-30 09:29:00'), 'PRE');
assert.equal(getUsMarketSession('2026-12-30 09:30:00'), 'RTH');
assert.equal(getUsMarketSession('2026-12-30 15:59:00'), 'RTH');
assert.equal(getUsMarketSession('2026-12-30 16:00:00'), 'POST');
assert.equal(getUsMarketSession('2026-12-30 19:59:00'), 'POST');
assert.equal(getUsMarketSession('2026-12-30 20:00:00'), 'OVN');
assert.equal(getUsMarketSession('2026-12-30 00:00:00'), 'OVN');

// 3. US market session boundaries in EDT (summer DST: 2026-07-15, UTC-4)
const jul0930EdtUtcSec = Math.floor(Date.parse('2026-07-15T13:30:00Z') / 1000);
const jul0929EdtUtcSec = jul0930EdtUtcSec - 60;
const jul1600EdtUtcSec = Math.floor(Date.parse('2026-07-15T20:00:00Z') / 1000);
const jul1559EdtUtcSec = jul1600EdtUtcSec - 60;
assert.equal(getUsMarketSession(jul0929EdtUtcSec), 'PRE');
assert.equal(getUsMarketSession(jul0930EdtUtcSec), 'RTH');
assert.equal(getUsMarketSession(jul1559EdtUtcSec), 'RTH');
assert.equal(getUsMarketSession(jul1600EdtUtcSec), 'POST');

// 4. Invalid / date-only / zero / negative inputs
assert.equal(getUsMarketSession('2026-12-30'), null);
assert.equal(getUsMarketSession(''), null);
assert.equal(getUsMarketSession(null), null);
assert.equal(getUsMarketSession(undefined), null);
assert.equal(getUsMarketSession(0), null);
assert.equal(getUsMarketSession(-100), null);
assert.equal(getUsMarketSession(NaN), null);
assert.equal(getUsMarketSession(true), null);

// 5. NY date keys include year (no cross-year collisions)
assert.equal(getNyDateKey('2025-12-30 10:00:00'), '2025-12-30');
assert.equal(getNyDateKey('2026-12-30 10:00:00'), '2026-12-30');
assert.equal(getNyDateKey('2026-12-30'), null);

// 6. groupCandlesBySession BVA
assert.deepEqual(groupCandlesBySession([]), []);
assert.deepEqual(groupCandlesBySession(null), []);
assert.deepEqual(groupCandlesBySession('bad'), []);

const singleSeg = groupCandlesBySession([{ time: '2026-12-30 10:00:00' }]);
assert.equal(singleSeg.length, 1);
assert.equal(singleSeg[0].session, 'RTH');
assert.equal(singleSeg[0].startIndex, 0);
assert.equal(singleSeg[0].endIndex, 0);

const seqSegs = groupCandlesBySession([
  { time: '2026-12-30 08:30:00' },
  { time: '2026-12-30 09:00:00' },
  { time: '2026-12-30 09:30:00' },
  { time: '2026-12-30 15:45:00' },
  { time: '2026-12-30 16:00:00' },
  { time: '2026-12-30 20:00:00' },
]);
assert.deepEqual(
  seqSegs.map((s) => [s.session, s.startIndex, s.endIndex]),
  [
    ['PRE', 0, 1],
    ['RTH', 2, 3],
    ['POST', 4, 4],
    ['OVN', 5, 5],
  ]
);

// Multi-day RTH -> RTH splits on NY calendar day boundary
const multiDay = groupCandlesBySession([
  { time: '2026-12-29 10:00:00' },
  { time: '2026-12-30 10:00:00' },
]);
assert.equal(multiDay.length, 2);
assert.equal(multiDay[0].nyDate, '2026-12-29');
assert.equal(multiDay[1].nyDate, '2026-12-30');

// Invalid bar between valid bars acts as clean break without merging
const withInvalid = groupCandlesBySession([
  { time: '2026-12-30 10:00:00' },
  { time: null },
  { time: '2026-12-30 10:15:00' },
]);
assert.equal(withInvalid.length, 2);
assert.equal(withInvalid[0].endIndex, 0);
assert.equal(withInvalid[1].startIndex, 2);

// 7. Session metadata
for (const code of ['PRE', 'RTH', 'POST', 'OVN']) {
  const metaLight = getSessionMeta(code, false);
  const metaDark = getSessionMeta(code, true);
  assert.equal(metaLight.code, code);
  assert.equal(metaDark.code, code);
  assert.ok(metaLight.shortLabel.length > 0);
  assert.ok(metaDark.dividerColor.length > 0);
  assert.ok(metaDark.pillBorder.length > 0);
}
assert.equal(getSessionMeta('INVALID', false), null);

// 8. getNextKlineCandleLimit BVA (150 -> 350 -> 650 -> 1000)
assert.equal(getNextKlineCandleLimit(150, 150), 350);
assert.equal(getNextKlineCandleLimit(350, 350), 650);
assert.equal(getNextKlineCandleLimit(650, 650), 1000);
assert.equal(getNextKlineCandleLimit(1000, 1000), null);
assert.equal(getNextKlineCandleLimit(150, 120), null);
assert.equal(getNextKlineCandleLimit(350, 200), null);
assert.equal(getNextKlineCandleLimit(0, 150), null);
assert.equal(getNextKlineCandleLimit(-1, 150), null);
assert.equal(getNextKlineCandleLimit(NaN, 150), null);
assert.equal(getNextKlineCandleLimit(null, 150), null);
assert.equal(getNextKlineCandleLimit(150, -5), null);
assert.equal(getNextKlineCandleLimit(150, NaN), null);
assert.equal(getNextKlineCandleLimit('150', 150), null);

// 9. NY crosshair & tick-mark formatting
assert.equal(formatNyCrosshairTime(jul0930EdtUtcSec, '15m'), '07/15 09:30 NY | 07/15 21:30 MYT');
assert.equal(formatNyCrosshairTime('2026-12-30 00:00:00', 'day'), '2026-12-30');
assert.equal(formatNyCrosshairTime('', '15m'), '');
assert.equal(formatNyTickMark(jul0930EdtUtcSec), '09:30');
assert.equal(formatNyTickMark(jul1600EdtUtcSec), '16:00');
assert.equal(formatNyTickMark('2026-12-30'), '2026-12-30');
assert.equal(formatNyTickMark(null), '');

console.log('PASS: test_kline_sessions_bva.mjs (all assertions passed)');
