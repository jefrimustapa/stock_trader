const assert = require('assert');

(async () => {
  const utils = await import('./src/components/settings/settingsUtils.js');
  const {
    DEFAULT_CONFIG,
    SCREENER_FIELDS,
    validateField,
    formatCurrency,
    formatCompactNumber,
    formatTimestamp,
    formatBytes,
    computeConfigDiff,
    formatAuditDiff,
    getAuditCategory,
  } = utils;

  // --- BVA: empty / invalid values ---
  for (const field of SCREENER_FIELDS.concat(['max_buying_power'])) {
    assert.strictEqual(validateField(field, ''), 'Value cannot be empty.');
    assert.strictEqual(validateField(field, '   '), 'Value cannot be empty.');
    assert.strictEqual(validateField(field, null), 'Value cannot be empty.');
    assert.strictEqual(validateField(field, undefined), 'Value cannot be empty.');
    assert.strictEqual(validateField(field, 'abc'), 'Value must be a valid number');
    assert.strictEqual(validateField(field, NaN), 'Value must be a valid number');
    assert.strictEqual(validateField(field, Infinity), 'Value must be a valid number');
  }

  // --- BVA: min_price ---
  assert.ok(validateField('min_price', 0.99));
  assert.strictEqual(validateField('min_price', 1), null);
  assert.strictEqual(validateField('min_price', 10000), null);
  assert.ok(validateField('min_price', 10000.01));

  // --- BVA: min_market_cap ---
  assert.ok(validateField('min_market_cap', 9999999));
  assert.strictEqual(validateField('min_market_cap', 10000000), null);
  assert.strictEqual(validateField('min_market_cap', 10000000000000), null);
  assert.ok(validateField('min_market_cap', 10000000000001));

  // --- BVA: min_volume ---
  assert.ok(validateField('min_volume', 49999));
  assert.strictEqual(validateField('min_volume', 50000), null);
  assert.strictEqual(validateField('min_volume', 1000000000), null);
  assert.ok(validateField('min_volume', 1000000001));

  // --- BVA: min_rvol & max_rvol ---
  assert.ok(validateField('min_rvol', -0.01));
  assert.strictEqual(validateField('min_rvol', 0), null);
  assert.strictEqual(validateField('min_rvol', 50), null);
  assert.ok(validateField('min_rvol', 50.01));

  assert.ok(validateField('max_rvol', 0.09));
  assert.strictEqual(validateField('max_rvol', 0.1), null);
  assert.strictEqual(validateField('max_rvol', 100), null);
  assert.ok(validateField('max_rvol', 100.01));

  // --- BVA: integers ---
  assert.ok(validateField('max_candidates_per_lane', 0));
  assert.ok(validateField('max_candidates_per_lane', 1.5));
  assert.strictEqual(validateField('max_candidates_per_lane', 1), null);
  assert.strictEqual(validateField('max_candidates_per_lane', 20), null);
  assert.ok(validateField('max_candidates_per_lane', 21));

  assert.ok(validateField('max_cloud_results', 99));
  assert.strictEqual(validateField('max_cloud_results', 100), null);
  assert.ok(validateField('max_cloud_results', 1000.5));
  assert.strictEqual(validateField('max_cloud_results', 10000), null);
  assert.ok(validateField('max_cloud_results', 10001));

  assert.ok(validateField('scan_interval_seconds', 59));
  assert.strictEqual(validateField('scan_interval_seconds', 60), null);
  assert.ok(validateField('scan_interval_seconds', 300.5));
  assert.strictEqual(validateField('scan_interval_seconds', 3600), null);
  assert.ok(validateField('scan_interval_seconds', 3601));

  // --- BVA: max_buying_power ---
  assert.ok(validateField('max_buying_power', 49.99));
  assert.strictEqual(validateField('max_buying_power', 50), null);
  assert.strictEqual(validateField('max_buying_power', 100000000), null);
  assert.ok(validateField('max_buying_power', 100000000.01));

  // --- BVA: retention days ---
  assert.ok(validateField('deliberations_retention_days', 0));
  assert.strictEqual(validateField('deliberations_retention_days', 1), null);
  assert.strictEqual(validateField('deliberations_retention_days', 365), null);
  assert.ok(validateField('deliberations_retention_days', 366));
  assert.ok(validateField('cycles_retention_days', 14.5));

  // --- Formatters ---
  assert.strictEqual(formatCurrency(100000), '$100,000');
  assert.strictEqual(formatCurrency(1000000), '$1.00M');
  assert.strictEqual(formatCurrency(1000000000), '$1.00B');
  assert.strictEqual(formatCurrency(2000000000000), '$2.00T');
  assert.strictEqual(formatCurrency(50), '$50.00');
  assert.strictEqual(formatCurrency(''), 'N/A');
  assert.strictEqual(formatCurrency(NaN), 'N/A');

  assert.strictEqual(formatCompactNumber(1000000), '1.0M');
  assert.strictEqual(formatCompactNumber(500000), '500K');
  assert.strictEqual(formatCompactNumber(1250000), '1.25M');
  assert.strictEqual(formatCompactNumber(null), 'N/A');

  assert.strictEqual(formatBytes(0), '0 B');
  assert.strictEqual(formatBytes(1024), '1.00 KB');
  assert.strictEqual(formatBytes(1048576), '1.00 MB');

  assert.strictEqual(formatTimestamp(null), 'N/A');
  assert.strictEqual(formatTimestamp('not-a-date'), 'not-a-date');
  assert.strictEqual(
    formatTimestamp('2026-12-26T06:00:00Z'),
    '2026-12-26 14:00:00 MYT | 2026-12-26 01:00:00 NY'
  );

  // --- computeConfigDiff ---
  assert.deepStrictEqual(computeConfigDiff(DEFAULT_CONFIG, DEFAULT_CONFIG, SCREENER_FIELDS), []);
  // Numeric string coercion should NOT report dirty
  assert.deepStrictEqual(
    computeConfigDiff(DEFAULT_CONFIG, { ...DEFAULT_CONFIG, min_price: '10.0' }, SCREENER_FIELDS),
    []
  );
  const diffs = computeConfigDiff(
    DEFAULT_CONFIG,
    { ...DEFAULT_CONFIG, min_price: '5', scan_interval_seconds: '120' },
    SCREENER_FIELDS
  );
  assert.strictEqual(diffs.length, 2);
  assert.strictEqual(diffs[0].text, undefined);
  assert.strictEqual(diffs[0].from, '$10.00');
  assert.strictEqual(diffs[0].to, '$5.00');
  assert.strictEqual(diffs[1].from, '300s');
  assert.strictEqual(diffs[1].to, '120s');

  // --- Regression: formatAuditDiff partial PATCH & booleans (no undefined!) ---
  const scaleInDiff = formatAuditDiff(
    JSON.stringify({ allow_scale_in: true }),
    JSON.stringify({ allow_scale_in: false })
  );
  assert.strictEqual(scaleInDiff.length, 1);
  assert.strictEqual(scaleInDiff[0].text, 'Allow Scale-In: ON → OFF');

  const noOpDiff = formatAuditDiff(
    JSON.stringify({ min_price: 10 }),
    JSON.stringify({ min_price: 10, updated_at: '2026-01-01' })
  );
  assert.strictEqual(noOpDiff.length, 0);

  const partialNoOld = formatAuditDiff(null, JSON.stringify({ scan_interval_seconds: 120 }));
  assert.strictEqual(partialNoOld.length, 1);
  assert.strictEqual(partialNoOld[0].text, 'Scan Interval: 120s');
  assert.ok(!partialNoOld[0].text.includes('undefined'));

  assert.deepStrictEqual(formatAuditDiff('{bad', '{bad'), []);
  assert.strictEqual(formatAuditDiff(JSON.stringify({}), JSON.stringify({ finnhub_api_key: 'abc' }))[0].text, 'Finnhub API Key: updated');
  assert.strictEqual(utils.formatFieldValue('min_price', ''), '—');
  assert.strictEqual(utils.formatFieldValue('scan_interval_seconds', ''), '—');

  // --- getAuditCategory ---
  assert.strictEqual(getAuditCategory({ new_values: JSON.stringify({ min_price: 5 }) }), 'screener');
  assert.strictEqual(getAuditCategory({ new_values: JSON.stringify({ max_buying_power: 50000 }) }), 'risk');
  assert.strictEqual(getAuditCategory({ new_values: JSON.stringify({ allow_scale_in: false }) }), 'risk');
  assert.strictEqual(getAuditCategory({ new_values: JSON.stringify({ retention_enabled: true }) }), 'retention');
  assert.strictEqual(getAuditCategory({ new_values: JSON.stringify({ finnhub_api_key: 'x' }) }), 'api');
  assert.strictEqual(getAuditCategory({ new_values: JSON.stringify({ agent_orders_per_page: 25 }) }), 'display');
  assert.strictEqual(getAuditCategory({ new_values: 'invalid' }), 'other');

  // --- Mutation sanity checks on key safety bounds ---
  assert.ok(validateField('min_price', 1.0 - 0.0001) !== null, 'Price below $1 must be rejected');
  assert.ok(validateField('scan_interval_seconds', 59) !== null, 'Interval below 60s must be rejected');

  // --- entry_start / entry_cutoff BVA, normalization, diff & audit category ---
  assert.strictEqual(validateField('entry_start', '09:30:00'), null);
  assert.strictEqual(validateField('entry_cutoff', '15:50:00'), null);
  assert.strictEqual(validateField('entry_start', '10:05'), null);
  assert.ok(validateField('entry_start', '09:29:59') !== null);
  assert.ok(validateField('entry_cutoff', '15:50:01') !== null);
  assert.ok(validateField('entry_cutoff', '16:00:00') !== null);
  assert.ok(validateField('entry_start', '25:00:00') !== null);
  assert.ok(validateField('entry_start', 'bad') !== null);
  assert.ok(validateField('entry_start', '') !== null);
  assert.strictEqual(utils.normalizeEntryTimeNy('09:45'), '09:45:00');
  assert.strictEqual(utils.normalizeEntryTimeNy('14:45:30'), '14:45:30');
  assert.strictEqual(utils.normalizeEntryTimeNy('24:00:00'), null);
  assert.strictEqual(getAuditCategory({ new_values: JSON.stringify({ entry_start: '10:00:00' }) }), 'risk');
  assert.strictEqual(getAuditCategory({ new_values: JSON.stringify({ entry_cutoff: '14:00:00' }) }), 'risk');
  const eqWindowDiff = computeConfigDiff(
    { entry_start: '09:45:00', entry_cutoff: '14:45:00' },
    { entry_start: '09:45', entry_cutoff: '14:45' },
    ['entry_start', 'entry_cutoff']
  );
  assert.strictEqual(eqWindowDiff.length, 0, 'HH:MM should match HH:MM:00 without dirty diff');

  console.log('PASS: test_settings_utils.js (all BVA, formatters, diff/audit, regression & mutation checks passed)');
})().catch((err) => {
  console.error('FAIL:', err);
  process.exit(1);
});
