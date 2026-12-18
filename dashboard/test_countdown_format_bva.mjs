import assert from 'node:assert/strict';
import { formatDurationMmSs, formatIntervalLabel } from './src/utils/timeFormat.js';

// BVA for formatDurationMmSs
assert.equal(formatDurationMmSs(0), '00:00');
assert.equal(formatDurationMmSs(-5), '00:00');
assert.equal(formatDurationMmSs(NaN), '00:00');
assert.equal(formatDurationMmSs(59), '00:59');
assert.equal(formatDurationMmSs(60), '01:00');
assert.equal(formatDurationMmSs(187), '03:07');
assert.equal(formatDurationMmSs(300), '05:00');
assert.equal(formatDurationMmSs(600), '10:00');
assert.equal(formatDurationMmSs(3600), '60:00');

// BVA for formatIntervalLabel
assert.equal(formatIntervalLabel(300), '5-Minute / 300s');
assert.equal(formatIntervalLabel(600), '10-Minute / 600s');
assert.equal(formatIntervalLabel(90), '01:30 / 90s');
assert.equal(formatIntervalLabel(0), '5-Minute / 300s');

console.log('ALL_COUNTDOWN_FORMAT_BVA_PASSED');
