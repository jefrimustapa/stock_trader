const assert = require('assert');

(async () => {
  const {
    AGENT_FILTER_OPTIONS,
    toggleAgentSelection,
    matchesAgentFilter,
    filterLogsByAgents,
    hasActiveFilters,
  } = await import('./src/utils/logAgentFilter.js');

  console.log('--- Running BVA & Branch Coverage Unit Tests for logAgentFilter ---');

  // 1. AGENT_FILTER_OPTIONS structure check
  assert.strictEqual(AGENT_FILTER_OPTIONS.length, 7, 'Expected 7 agent filter options');
  const expectedIds = ['dispatcher', 'tariq', 'nawwar', 'haziq', 'danial', 'bridge_order', 'exit_sentinel'];
  assert.deepStrictEqual(
    AGENT_FILTER_OPTIONS.map((o) => o.id),
    expectedIds,
    'Expected exact 7 agent filter option IDs'
  );

  // 2. toggleAgentSelection BVA & branches
  assert.deepStrictEqual(toggleAgentSelection([], 'tariq'), ['tariq']);
  assert.deepStrictEqual(toggleAgentSelection(['tariq'], 'haziq'), ['tariq', 'haziq']);
  assert.deepStrictEqual(toggleAgentSelection(['tariq', 'haziq'], 'tariq'), ['haziq']);
  assert.deepStrictEqual(toggleAgentSelection(['haziq'], 'haziq'), []);
  assert.deepStrictEqual(toggleAgentSelection(['tariq', 'haziq'], 'all'), []);
  assert.deepStrictEqual(toggleAgentSelection(['tariq'], ''), []);
  assert.deepStrictEqual(toggleAgentSelection(['tariq'], 'unknown_agent'), []);
  assert.deepStrictEqual(toggleAgentSelection(null, 'tariq'), ['tariq']);

  // 3. matchesAgentFilter BVA & case-insensitive tag matching
  assert.strictEqual(matchesAgentFilter('any message', []), true);
  assert.strictEqual(matchesAgentFilter('any message', null), true);
  assert.strictEqual(matchesAgentFilter('', ['tariq']), false);
  assert.strictEqual(matchesAgentFilter(null, ['tariq']), false);
  assert.strictEqual(matchesAgentFilter(undefined, ['tariq']), false);
  assert.strictEqual(matchesAgentFilter('[tariq] Evaluating AAPL', ['tariq']), true);
  assert.strictEqual(matchesAgentFilter('[TARIQ] Evaluating AAPL', ['tariq']), true);
  assert.strictEqual(matchesAgentFilter('[Nawwar] Macro check', ['tariq']), false);
  assert.strictEqual(matchesAgentFilter('[Nawwar] Macro check', ['tariq', 'nawwar']), true);
  assert.strictEqual(matchesAgentFilter('[Dispatcher] Routing NVDA', ['dispatcher']), true);
  assert.strictEqual(matchesAgentFilter('[Haziq] Score 82', ['haziq']), true);
  assert.strictEqual(matchesAgentFilter('[Danial] Risk approved', ['danial']), true);
  assert.strictEqual(matchesAgentFilter('Audit Danial passed', ['danial']), true);
  assert.strictEqual(matchesAgentFilter('[BridgeL4] Submitting order', ['bridge_order']), true);
  assert.strictEqual(matchesAgentFilter('[Bridge] Connected', ['bridge_order']), true);
  assert.strictEqual(matchesAgentFilter('[Order] Filled 10 shares', ['bridge_order']), true);
  assert.strictEqual(matchesAgentFilter('Order placed AAPL', ['bridge_order']), true);
  assert.strictEqual(matchesAgentFilter('[ExitSentinel] Checking SL', ['exit_sentinel']), true);
  assert.strictEqual(matchesAgentFilter('[Exit Sentinel] Triggered TP', ['exit_sentinel']), true);
  assert.strictEqual(matchesAgentFilter('EXIT SENTINEL active', ['exit_sentinel']), true);
  assert.strictEqual(matchesAgentFilter('[Tariq] test', ['unknown_id']), false);

  // 4. filterLogsByAgents BVA & container bypass
  const sampleLogs = [
    { level: 'INFO', message: '[Dispatcher] Dispatching AAPL' },
    { level: 'INFO', message: '[Tariq] Tech score 78' },
    { level: 'INFO', message: '[Haziq] Final verdict BUY' },
    { level: 'WARN', message: '[ExitSentinel] Trailing stop armed' },
    { level: 'INFO', message: null },
    { level: 'INFO', message: 'Generic startup log' },
  ];

  assert.deepStrictEqual(filterLogsByAgents(null, ['tariq'], 'bridge'), []);
  assert.deepStrictEqual(filterLogsByAgents([], ['tariq'], 'bridge'), []);
  assert.strictEqual(filterLogsByAgents(sampleLogs, [], 'bridge').length, 6);
  assert.strictEqual(filterLogsByAgents(sampleLogs, ['tariq'], 'bridge').length, 1);
  assert.strictEqual(filterLogsByAgents(sampleLogs, ['tariq', 'haziq'], 'bridge').length, 2);
  assert.strictEqual(filterLogsByAgents(sampleLogs, ['tariq'], 'daemon').length, 6, 'Non-bridge container must bypass agent filter');
  assert.strictEqual(filterLogsByAgents(sampleLogs, ['tariq'], 'dashboard').length, 6);
  assert.strictEqual(filterLogsByAgents(sampleLogs, ['tariq'], 'opend').length, 6);

  // 5. hasActiveFilters boundary cases
  assert.strictEqual(hasActiveFilters(), false);
  assert.strictEqual(hasActiveFilters({ selectedAgents: [], logLevel: 'ALL', searchTerm: '', selectedContainer: 'bridge' }), false);
  assert.strictEqual(hasActiveFilters({ selectedAgents: [], logLevel: 'ALL', searchTerm: '   ', selectedContainer: 'bridge' }), false);
  assert.strictEqual(hasActiveFilters({ selectedAgents: ['tariq'], logLevel: 'ALL', searchTerm: '', selectedContainer: 'bridge' }), true);
  assert.strictEqual(hasActiveFilters({ selectedAgents: ['tariq'], logLevel: 'ALL', searchTerm: '', selectedContainer: 'daemon' }), false);
  assert.strictEqual(hasActiveFilters({ selectedAgents: [], logLevel: 'ERROR', searchTerm: '', selectedContainer: 'daemon' }), true);
  assert.strictEqual(hasActiveFilters({ selectedAgents: [], logLevel: 'ALL', searchTerm: 'AAPL', selectedContainer: 'opend' }), true);

  console.log('✓ All logAgentFilter BVA & branch coverage tests passed!');
})().catch((err) => {
  console.error('Unit test failed:', err);
  process.exit(1);
});
