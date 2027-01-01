import assert from 'node:assert/strict';
import {
  MY_TIME_ZONE,
  NY_TIME_ZONE,
  parseTimestampToDate,
  formatDualParts,
  formatDualDateTime,
  formatDualTime,
} from './src/utils/timeFormat.js';

let passed = 0;
function check(name, fn) {
  fn();
  passed += 1;
}

check('exports expected IANA timezone constants', () => {
  assert.equal(MY_TIME_ZONE, 'Asia/Kuala_Lumpur');
  assert.equal(NY_TIME_ZONE, 'America/New_York');
});

check('BVA: empty, null, undefined, boolean, NaN, Infinity, invalid return fallback', () => {
  for (const bad of ['', '   ', null, undefined, true, false, NaN, Infinity, -Infinity, 0, -100, 'not-a-date', '2026-12-31', new Date('invalid'), {}]) {
    assert.equal(parseTimestampToDate(bad), null, `Expected null for ${String(bad)}`);
    assert.equal(formatDualDateTime(bad), '-');
    assert.equal(formatDualDateTime(bad, { fallback: 'N/A' }), 'N/A');
    assert.equal(formatDualTime(bad, { fallback: '—' }), '—');
  }
});

check('winter EST (-05:00): 13-hour gap and midnight day rollover', () => {
  // 2026-12-31 23:40:19 UTC == 2027-01-01 07:40:19 MYT == 2026-12-31 18:40:19 NY
  const iso = '2026-12-31T23:40:19Z';
  assert.equal(
    formatDualDateTime(iso, { includeSeconds: true }),
    '2027-01-01 07:40:19 MYT | 2026-12-31 18:40:19 NY'
  );
  assert.equal(
    formatDualDateTime(iso),
    '2027-01-01 07:40 MYT | 2026-12-31 18:40 NY'
  );
  assert.equal(
    formatDualTime(iso),
    '07:40:19 MYT | 18:40:19 NY'
  );
  assert.equal(
    formatDualDateTime(iso, { includeYear: false, nyFirst: true }),
    '12/31 18:40 NY | 01/01 07:40 MYT'
  );
});

check('summer EDT (-04:00): 12-hour gap', () => {
  // 2026-07-15 13:30:00 UTC == 2026-07-15 21:30:00 MYT == 2026-07-15 09:30:00 NY
  const iso = '2026-07-15T13:30:00Z';
  assert.equal(
    formatDualDateTime(iso),
    '2026-07-15 21:30 MYT | 2026-07-15 09:30 NY'
  );
});

check('naiveTimezone NY vs UTC produces distinct instants', () => {
  const naive = '2026-12-31 09:30:00';
  assert.equal(
    formatDualDateTime(naive, { naiveTimezone: 'NY' }),
    '2026-12-31 22:30 MYT | 2026-12-31 09:30 NY'
  );
  assert.equal(
    formatDualDateTime(naive, { naiveTimezone: 'UTC' }),
    '2026-12-31 17:30 MYT | 2026-12-31 04:30 NY'
  );
});

check('hourCycle h23 outputs 00:xx, never 24:xx', () => {
  // 2026-12-31 16:00:00 UTC == 2027-01-01 00:00:00 MYT
  const iso = '2026-12-31T16:00:00Z';
  const result = formatDualDateTime(iso, { includeSeconds: true });
  assert.ok(result.startsWith('2027-01-01 00:00:00 MYT'), `Got: ${result}`);
  assert.ok(!result.includes('24:00'), `Unexpected 24:00 in ${result}`);
});

check('Unix seconds vs milliseconds and Date instances', () => {
  const sec = Math.floor(Date.parse('2026-12-31T23:40:19Z') / 1000);
  const ms = Date.parse('2026-12-31T23:40:19Z');
  const expected = '2027-01-01 07:40:19 MYT | 2026-12-31 18:40:19 NY';
  assert.equal(formatDualDateTime(sec, { includeSeconds: true }), expected);
  assert.equal(formatDualDateTime(ms, { includeSeconds: true }), expected);
  assert.equal(formatDualDateTime(new Date(ms), { includeSeconds: true }), expected);
});

check('future clock-skew timestamps format cleanly', () => {
  const future = '2035-06-15T12:00:00Z';
  const parts = formatDualParts(future);
  assert.ok(parts.date instanceof Date);
  assert.equal(parts.myt, '2035-06-15 20:00 MYT');
  assert.equal(parts.ny, '2035-06-15 08:00 NY');
});

check('DST transition boundary (US spring forward 2026-03-08)', () => {
  // 01:30 EST -> 06:30 UTC; 03:30 EDT -> 07:30 UTC
  assert.equal(
    formatDualDateTime('2026-03-08 01:30:00', { naiveTimezone: 'NY' }),
    '2026-03-08 14:30 MYT | 2026-03-08 01:30 NY'
  );
  assert.equal(
    formatDualDateTime('2026-03-08 03:30:00', { naiveTimezone: 'NY' }),
    '2026-03-08 15:30 MYT | 2026-03-08 03:30 NY'
  );
});

check('DST transition boundary (US fall back 2026-11-01)', () => {
  // 00:30 EDT -> 04:30 UTC (12h gap); 02:30 EST -> 07:30 UTC (13h gap)
  assert.equal(
    formatDualDateTime('2026-11-01 00:30:00', { naiveTimezone: 'NY' }),
    '2026-11-01 12:30 MYT | 2026-11-01 00:30 NY'
  );
  assert.equal(
    formatDualDateTime('2026-11-01 02:30:00', { naiveTimezone: 'NY' }),
    '2026-11-01 15:30 MYT | 2026-11-01 02:30 NY'
  );
});

console.log(`PASS: test_time_format_bva.mjs (${passed} checks passed)`);
