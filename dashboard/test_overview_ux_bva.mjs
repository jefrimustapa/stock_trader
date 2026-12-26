import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { createRequire } from 'node:module';
import esbuild from 'esbuild';
import React from 'react';
import { renderToString } from 'react-dom/server';

const require = createRequire(import.meta.url);
const { ThemeProvider } = require('@mui/material/styles');

const __dirname = path.dirname(fileURLToPath(import.meta.url));

async function loadModule(relPath) {
  const entry = path.join(__dirname, relPath);
  const result = await esbuild.build({
    entryPoints: [entry],
    bundle: true,
    format: 'cjs',
    platform: 'node',
    write: false,
    external: ['react', 'react-dom', '@mui/*', '@emotion/*'],
  });
  const code = result.outputFiles[0].text;
  const mod = { exports: {} };
  const fn = new Function('require', 'module', 'exports', '__dirname', '__filename', code);
  fn(require, mod, mod.exports, __dirname, entry);
  return mod.exports;
}

let passed = 0;
function test(name, fn) {
  fn();
  passed += 1;
  console.log(`  PASS: ${name}`);
}

console.log('Running Overview UX BVA & Branch Tests...');

const { KpiCards, formatCurrency, formatSignedCurrency, maskAccountId, parseFinite, isOpendConnectedStatus } = await loadModule('src/components/KpiCards.jsx');
const { OverviewPage, deriveDiagnostics, formatLastUpdated } = await loadModule('src/pages/OverviewPage.jsx');
const { Layout, navItems, navGroups } = await loadModule('src/components/Layout.jsx');
const { resolveL0TabFromHash } = await loadModule('src/pages/L0Page.jsx');
const { getTheme } = await loadModule('src/theme.js');

// 1. Source hygiene: no dark-only sneatTokens left in OverviewPage / KpiCards
test('OverviewPage & KpiCards use dynamic getMoomooTokens instead of sneatTokens', () => {
  const overviewSrc = fs.readFileSync(path.join(__dirname, 'src/pages/OverviewPage.jsx'), 'utf8');
  const kpiSrc = fs.readFileSync(path.join(__dirname, 'src/components/KpiCards.jsx'), 'utf8');
  assert.ok(!overviewSrc.includes('sneatTokens'), 'OverviewPage must not import sneatTokens');
  assert.ok(!kpiSrc.includes('sneatTokens'), 'KpiCards must not import sneatTokens');
  assert.ok(!overviewSrc.includes('System Normal'), 'OverviewPage must not hardcode System Normal');
  assert.ok(overviewSrc.includes('getMoomooTokens'), 'OverviewPage must use getMoomooTokens');
  assert.ok(kpiSrc.includes('getMoomooTokens'), 'KpiCards must use getMoomooTokens');
  const layoutSrc = fs.readFileSync(path.join(__dirname, 'src/components/Layout.jsx'), 'utf8');
  assert.ok(!layoutSrc.includes('moomooTokens'), 'Layout must use dynamic tokens instead of static moomooTokens');
});

// 2. Formatting & Account ID masking BVA
test('formatCurrency & formatSignedCurrency handle BVA values', () => {
  assert.strictEqual(formatCurrency(null), 'N/A');
  assert.strictEqual(formatCurrency(undefined), 'N/A');
  assert.strictEqual(formatCurrency(''), 'N/A');
  assert.strictEqual(formatCurrency(NaN), 'N/A');
  assert.strictEqual(formatCurrency(Infinity), 'N/A');
  assert.strictEqual(formatCurrency(true), 'N/A');
  assert.strictEqual(formatCurrency(false), 'N/A');
  assert.strictEqual(formatCurrency(0), '$0.00');
  assert.strictEqual(formatCurrency(1234.5), '$1,234.50');
  assert.strictEqual(formatCurrency(-42.1), '-$42.10');

  assert.strictEqual(formatSignedCurrency(0), '$0.00');
  assert.strictEqual(formatSignedCurrency(15.25), '+$15.25');
  assert.strictEqual(formatSignedCurrency(-8.9), '-$8.90');
  assert.strictEqual(formatSignedCurrency(NaN), 'N/A');
  assert.strictEqual(formatSignedCurrency(true), 'N/A');
  assert.strictEqual(formatSignedCurrency(false), 'N/A');
  assert.strictEqual(parseFinite(''), null);
  assert.strictEqual(parseFinite('   '), null);
  assert.strictEqual(parseFinite(true), null);
  assert.strictEqual(parseFinite(Infinity), null);
});

test('isOpendConnectedStatus rejects transitional and error states', () => {
  assert.strictEqual(isOpendConnectedStatus('CONNECTED'), true);
  assert.strictEqual(isOpendConnectedStatus('CONNECTED (SIMULATE)'), true);
  assert.strictEqual(isOpendConnectedStatus('NOT CONNECTED'), false);
  assert.strictEqual(isOpendConnectedStatus('CONNECTING'), false);
  assert.strictEqual(isOpendConnectedStatus('RECONNECTING'), false);
  assert.strictEqual(isOpendConnectedStatus('DISCONNECTED'), false);
  assert.strictEqual(isOpendConnectedStatus('CONNECT_ERROR'), false);
  assert.strictEqual(isOpendConnectedStatus(''), false);
  assert.strictEqual(isOpendConnectedStatus(null), false);
});

test('deriveDiagnostics treats NaN/Infinity remain_quota as unavailable', () => {
  const dNaN = deriveDiagnostics(
    { status: 'healthy', bridge: { status: 'ok', opend_status: 'CONNECTED' } },
    { status: 'HEALTHY', connected: true, remain_quota: NaN, used_quota: 10, total_quota: 100 }
  );
  assert.strictEqual(dNaN.overall.label, 'Degraded');
  assert.strictEqual(dNaN.quota.label, 'UNAVAILABLE');
  const dInf = deriveDiagnostics(
    { status: 'healthy', bridge: { status: 'ok', opend_status: 'CONNECTED' } },
    { status: 'HEALTHY', connected: true, remain_quota: Infinity, used_quota: 10, total_quota: 100 }
  );
  assert.strictEqual(dInf.overall.label, 'Degraded');
  assert.strictEqual(dInf.quota.label, 'UNAVAILABLE');
  const dConnecting = deriveDiagnostics(
    { status: 'healthy', bridge: { status: 'ok', opend_status: 'CONNECTING' } },
    { status: 'HEALTHY', connected: true, remain_quota: 90, used_quota: 10, total_quota: 100 }
  );
  assert.strictEqual(dConnecting.overall.label, 'Degraded');
  assert.strictEqual(dConnecting.opend.tone, 'warning');
});

test('maskAccountId handles empty, short, and long IDs', () => {
  assert.strictEqual(maskAccountId(''), 'N/A');
  assert.strictEqual(maskAccountId(null), 'N/A');
  assert.strictEqual(maskAccountId('12345'), '12345');
  assert.strictEqual(maskAccountId('123456'), '123456');
  assert.strictEqual(maskAccountId('SIMULATED-ACC'), 'SIMULATED-ACC');
  assert.strictEqual(maskAccountId('286260081353664825'), '••64825');
});

// 3. Dynamic diagnostics branches
test('deriveDiagnostics returns Healthy only when all dependencies healthy', () => {
  const diag = deriveDiagnostics(
    { status: 'healthy', bridge: { status: 'ok', opend_status: 'CONNECTED' } },
    { status: 'HEALTHY', connected: true, remain_quota: 90, used_quota: 10, total_quota: 100 }
  );
  assert.strictEqual(diag.overall.label, 'System Healthy');
  assert.strictEqual(diag.overall.tone, 'success');
  assert.strictEqual(diag.bridge.label, 'ACTIVE');
  assert.strictEqual(diag.db.label, 'API OK');
  assert.strictEqual(diag.quota.label, '90 REMAINING');
});

test('deriveDiagnostics returns Degraded when OpenD disconnected or quota unavailable/high', () => {
  const d1 = deriveDiagnostics(
    { status: 'healthy', bridge: { status: 'ok', opend_status: 'DISCONNECTED' } },
    { status: 'HEALTHY', connected: true, remain_quota: 90, used_quota: 10, total_quota: 100 }
  );
  assert.strictEqual(d1.overall.label, 'Degraded');
  assert.strictEqual(d1.overall.tone, 'warning');

  const d2 = deriveDiagnostics(
    { status: 'healthy', bridge: { status: 'ok', opend_status: 'CONNECTED' } },
    null
  );
  assert.strictEqual(d2.overall.label, 'Degraded');
  assert.strictEqual(d2.quota.label, 'UNAVAILABLE');

  const d3 = deriveDiagnostics(
    { status: 'healthy', bridge: { status: 'ok', opend_status: 'CONNECTED' } },
    { status: 'HEALTHY', connected: true, remain_quota: 18, used_quota: 82, total_quota: 100 }
  );
  assert.strictEqual(d3.overall.label, 'Degraded');
  assert.strictEqual(d3.quota.tone, 'error');
});

test('deriveDiagnostics returns System Offline when bridge unavailable or DB unhealthy', () => {
  const d1 = deriveDiagnostics(
    { status: 'healthy', bridge: { status: 'unavailable', error: 'ECONNREFUSED' } },
    null
  );
  assert.strictEqual(d1.overall.label, 'System Offline');
  assert.strictEqual(d1.bridge.label, 'UNAVAILABLE');

  const d2 = deriveDiagnostics(null, null);
  assert.strictEqual(d2.overall.label, 'System Offline');
  assert.strictEqual(d2.db.label, 'UNKNOWN');
});

// 4. Last updated formatter BVA
test('formatLastUpdated handles invalid and valid timestamps', () => {
  assert.strictEqual(formatLastUpdated(null), null);
  assert.strictEqual(formatLastUpdated('not-a-date'), null);
  const formatted = formatLastUpdated('2026-12-26T04:15:30.000Z');
  assert.ok(typeof formatted === 'string' && formatted.includes(':'));
});

// 5. L0 hash tab parsing
test('resolveL0TabFromHash parses query tabs and legacy hashes', () => {
  assert.strictEqual(resolveL0TabFromHash('#/l0?tab=funnel'), 'funnel');
  assert.strictEqual(resolveL0TabFromHash('#/l0?tab=watchlist'), 'watchlist');
  assert.strictEqual(resolveL0TabFromHash('#/l0?tab=INVALID'), null);
  assert.strictEqual(resolveL0TabFromHash('#/funnel'), 'funnel');
  assert.strictEqual(resolveL0TabFromHash('#/watchlist'), 'watchlist');
  assert.strictEqual(resolveL0TabFromHash('#/overview'), null);
  assert.strictEqual(resolveL0TabFromHash(''), null);
});

// 6. Sidebar grouping covers every navItem exactly once
test('Layout navGroups partition all 12 navItems with zero duplicates', () => {
  assert.strictEqual(navItems.length, 12);
  assert.strictEqual(navGroups.length, 3);
  const groupedIds = navGroups.flatMap((g) => g.ids);
  const allIds = navItems.map((n) => n.id);
  assert.strictEqual(groupedIds.length, allIds.length);
  assert.strictEqual(new Set(groupedIds).size, allIds.length);
  for (const id of allIds) {
    assert.ok(groupedIds.includes(id), `Missing nav item ${id} in navGroups`);
  }
});

// 7. SSR render checks in Dark and Light modes (empty + populated + stale)
test('OverviewPage & KpiCards render cleanly with null/empty data in dark & light mode', () => {
  for (const mode of ['dark', 'light']) {
    const theme = getTheme(mode);
    const html = renderToString(
      React.createElement(
        ThemeProvider,
        { theme },
        React.createElement(OverviewPage, {
          statusData: null,
          dataPayload: null,
          portfolioData: null,
          onNavigate: () => {},
        })
      )
    );
    assert.ok(html.includes('page-overview'));
    assert.ok(html.includes('kpi-card-positions'));
    assert.ok(html.includes('kpi-card-kline-quota'));
    assert.ok(html.includes('overview-kline-quota-row'));
    assert.ok(html.includes('btn-nav-opend'));
    assert.ok(html.includes('btn-nav-funnel'));
    assert.ok(html.includes('btn-nav-watchlist'));
    assert.ok(html.includes('btn-nav-settings'));
    assert.ok(html.includes('System Offline'));
    assert.ok(html.includes('AUTO-TRADE: UNKNOWN'));
  }
});

test('OverviewPage renders exact server.js /api/portfolio position fields safely', () => {
  const theme = getTheme('light');
  const html = renderToString(
    React.createElement(
      ThemeProvider,
      { theme },
      React.createElement(OverviewPage, {
        statusData: {
          status: 'healthy',
          trading_mode: 'SWING',
          trading_enabled: false,
          timestamp: '2026-12-26T04:15:30.000Z',
          bridge: { status: 'ok', opend_status: 'CONNECTED', total_equity: 1200.5, cash_balance: 500, buying_power: 500, account_id: '286260081353664825' },
        },
        dataPayload: {
          moomoo_quota: { status: 'HEALTHY', connected: true, remain_quota: 88, used_quota: 12, total_quota: 100 },
          watchlist: {
            watchlist: [
              { symbol: 'US.AAPL', name: 'Apple Inc Very Long Name That Must Truncate Cleanly', lane: 'MOMENTUM', price: 190.5, change_pct: -2.35, rvol_15m: 1.45 },
              { symbol: 'US.NULLW', name: 'Missing Metrics Row', lane: 'SETUP', price: 12.0, change_pct: null, rvol_15m: '' },
            ],
          },
        },
        portfolioData: {
          is_stale: true,
          summary: { position_count: 2, total_net_pl: -12.34, total_gross_pl: -10.0, total_estimated_fees: 2.34, total_net_pl_pct: -3.2 },
          positions: [
            { position_id: '1', symbol: 'US.MSFT', stock_name: 'Microsoft Corp', qty: 2, bought_price: 400, current_price: 395, unrealized_pl: -10.0, net_unrealized_pl: -12.34, net_pl_pct: -1.54 },
            { position_id: '2', symbol: 'US.EMPTY', stock_name: 'Empty Edge', qty: 'bad', bought_price: 10, current_price: 10, unrealized_pl: '', net_unrealized_pl: null, net_pl_pct: '' },
          ],
        },
        onNavigate: () => {},
      })
    )
  );
  assert.ok(html.includes('AUTO-TRADE: PAUSED'));
  assert.ok(html.includes('••64825'));
  assert.ok(html.includes('US.MSFT'));
  assert.ok(html.includes('-$12.34 (-1.54%)'));
  assert.ok(html.includes('US.EMPTY'));
  assert.ok(html.includes('US.NULLW'));
  assert.ok(!html.includes('0.00x'));
  assert.ok(!html.includes('NaN'));
  assert.ok(html.includes('US.AAPL'));
  assert.ok(html.includes('System Healthy'));
  assert.ok(html.includes('Stale'));
});

test('KpiCards partial moomoo_quota never renders literal null / null Used', () => {
  const theme = getTheme('dark');
  const html = renderToString(
    React.createElement(
      ThemeProvider,
      { theme },
      React.createElement(KpiCards, {
        statusData: { status: 'healthy', bridge: { opend_status: 'CONNECTED' } },
        dataPayload: {
          moomoo_quota: { status: 'HEALTHY', connected: true, remain_quota: 42, used_quota: null, total_quota: null },
        },
        portfolioData: { summary: { total_net_pl: null, total_net_pl_pct: -1.25 }, positions: [] },
        onNavigate: () => {},
      })
    )
  );
  assert.ok(!html.includes('null / null'), 'Must never render null / null Used');
  assert.ok(html.includes('42 Left'), 'Expected clean 42 Left fallback label');
});

test('Layout renders grouped headers and preserves nav-item-* IDs', () => {
  const theme = getTheme('dark');
  const html = renderToString(
    React.createElement(
      ThemeProvider,
      { theme },
      React.createElement(Layout, {
        currentPage: 'overview',
        currentMode: 'dark',
        onNavigate: () => {},
        onToggleMode: () => {},
        statusData: { trading_mode: 'DAY', market_status: { label: 'Closed', category: 'closed' }, bridge: { opend_status: 'CONNECTED' } },
      }, React.createElement('div', null, 'child'))
    )
  );
  assert.ok(html.includes('Trading'));
  assert.ok(html.includes('Strategy &amp; Research'));
  assert.ok(html.includes('System'));
  for (const item of navItems) {
    assert.ok(html.includes(`nav-item-${item.id}`), `Missing nav-item-${item.id}`);
  }
});

console.log(`\nAll ${passed} Overview UX tests PASSED.`);
