const { chromium } = require('playwright');
const assert = require('assert');

const TARGET_URL = process.env.BETA_URL || 'https://analytics-p23-beta.julietmike.net/#/analytics';
const BASE_ORIGIN = TARGET_URL.split('#')[0].replace(/\/$/, '');
const SCREENSHOT_DIR = process.env.SCREENSHOT_DIR || '/tmp';

(async () => {
  const browser = await chromium.launch({ headless: true });
  const context = await browser.newContext({ viewport: { width: 1440, height: 900 }, acceptDownloads: true, ignoreHTTPSErrors: true });
  const page = await context.newPage();

  const consoleErrors = [];
  page.on('console', (msg) => {
    if (msg.type() === 'error') consoleErrors.push(msg.text());
  });

  console.log(`[E2E] Navigating to ${TARGET_URL}`);
  await page.goto(TARGET_URL, { waitUntil: 'networkidle', timeout: 30000 });
  await page.waitForSelector('[data-testid="analytics-page"]', { timeout: 15000 });

  // 1. Filter bar above KPI grid & right padding check
  const filterBox = await page.locator('[data-testid="analytics-filter-bar"]').boundingBox();
  const kpiBox = await page.locator('[data-testid="analytics-kpi-grid"]').boundingBox();
  assert.ok(filterBox && kpiBox && filterBox.y < kpiBox.y, 'Expected Filter Bar above KPI grid');
  const padCheck = await page.evaluate(() => {
    const content = document.querySelector('[data-testid="analytics-filter-bar"] .MuiCardContent-root');
    const padRight = parseFloat(getComputedStyle(content).paddingRight) || 0;
    const maxRight = content.getBoundingClientRect().right - padRight + 1;
    const sideRight = document.querySelector('[data-testid="filter-side-select"]').closest('.MuiFormControl-root').getBoundingClientRect().right;
    const exitRight = document.querySelector('[data-testid="filter-exit-trigger-select"]').closest('.MuiFormControl-root').getBoundingClientRect().right;
    return { maxRight, sideRight, exitRight, padRight };
  });
  assert.ok(padCheck.sideRight <= padCheck.maxRight && padCheck.exitRight <= padCheck.maxRight, 'Filter control overflows CardContent right padding');
  console.log(`[E2E] Filter bar order & right padding verified (pad=${padCheck.padRight}px).`);

  // 2. KPI cards + Live Snapshot
  for (const id of [
    'kpi-card-net-realized',
    'kpi-card-unrealized',
    'kpi-card-win-rate',
    'kpi-card-profit-factor',
    'kpi-card-avg-win-loss',
    'kpi-card-trades-fees',
    'kpi-unrealized-scope',
  ]) {
    assert.strictEqual(await page.isVisible(`[data-testid="${id}"]`), true, `Expected ${id} visible`);
  }

  await page.waitForFunction(() => !document.querySelector('.MuiCircularProgress-root'), { timeout: 15000 });

  const hasTabs = await page.isVisible('[data-testid="analytics-section-tabs"]');
  if (hasTabs) {
    // 3. Overview tab: extended KPIs, equity, period, drawdown charts (no TV attribution logo)
    assert.strictEqual(await page.isVisible('[data-testid="analytics-extended-kpis"]'), true);
    assert.strictEqual(await page.isVisible('[data-testid="chart-equity-curve"]'), true);
    assert.strictEqual(await page.isVisible('[data-testid="chart-period-pnl"]'), true);
    assert.strictEqual(await page.isVisible('[data-testid="chart-drawdown-curve"]'), true);
    const hasTvLogo = await page.locator('#tv-attr-logo').count();
    assert.strictEqual(hasTvLogo, 0, 'Expected zero TradingView attribution logos');
    await page.screenshot({ path: `${SCREENSHOT_DIR}/p23_overview_desktop.png`, fullPage: true });
    console.log('[E2E] Overview tab (extended KPIs + Equity/Period/Drawdown, 0 TV logos) verified.');

    // 4. Switch to Attribution tab & verify breakdown cards + URL hash reload
    await page.click('[data-testid="analytics-tab-attribution"]');
    await page.waitForFunction(() => window.location.hash.includes('tab=attribution'), { timeout: 5000 });
    assert.strictEqual(await page.isVisible('[data-testid="attribution-mode-card"]'), true);
    assert.strictEqual(await page.isVisible('[data-testid="attribution-side-card"]'), true);
    assert.strictEqual(await page.isVisible('[data-testid="attribution-source-card"]'), true);
    for (const cid of ['attribution-mode-card', 'attribution-side-card', 'attribution-source-card']) {
      const box = await page.locator(`[data-testid="${cid}"] .MuiTableContainer-root`).evaluate((el) => ({
        scrollWidth: el.scrollWidth,
        clientWidth: el.clientWidth,
      }));
      assert.ok(box.scrollWidth <= box.clientWidth + 2, `${cid} table overflows horizontally (${box.scrollWidth} > ${box.clientWidth})`);
    }
    assert.strictEqual(await page.isVisible('[data-testid="chart-symbol-pnl"]'), true);
    assert.strictEqual(await page.isVisible('[data-testid="chart-exit-distribution"]'), true);
    const symbolText = await page.locator('[data-testid="chart-symbol-pnl"]').innerText();
    assert.ok(!symbolText.includes('(1 trades)'), 'Expected singular (1 trade)');
    await page.screenshot({ path: `${SCREENSHOT_DIR}/p23_attribution_desktop.png`, fullPage: true });

    // Click first symbol row to cross-filter
    const firstSymRow = page.locator('[data-testid^="symbol-row-"]').first();
    await firstSymRow.click();
    await page.waitForFunction(() => window.location.hash.includes('symbols='), { timeout: 5000 });
    console.log('[E2E] Attribution tab + symbol cross-filter verified.');
    await page.click('[data-testid="filter-reset-btn"]');

    // Reload persistence for tab=attribution
    await page.reload({ waitUntil: 'networkidle' });
    await page.waitForSelector('[data-testid="attribution-mode-card"]', { timeout: 15000 });
    console.log('[E2E] Attribution tab URL reload persistence verified.');

    // 5. Switch to Trade Ledger tab, test search, Fees sort, desktop fit, & Detail Drawer
    await page.click('[data-testid="analytics-tab-ledger"]');
    await page.waitForSelector('[data-testid="trade-ledger-table"]', { timeout: 10000 });
    const ledgerText = await page.locator('[data-testid="trade-ledger-table"]').textContent();
    assert.ok(ledgerText.includes('Fees ($)'), 'Expected Fees ($) column header');
    assert.ok(ledgerText.includes(' ET'), 'Expected ET suffix');
    const tableWrapBox = await page.locator('[data-testid="trade-ledger-table"] .MuiTableContainer-root').evaluate((el) => ({
      scrollWidth: el.scrollWidth,
      clientWidth: el.clientWidth,
    }));
    assert.ok(tableWrapBox.scrollWidth <= tableWrapBox.clientWidth + 4, `Ledger overflow (${tableWrapBox.scrollWidth} > ${tableWrapBox.clientWidth})`);

    // Search test
    const beforeCount = await page.locator('[data-testid="matching-trades-chip"]').innerText();
    await page.fill('[data-testid="ledger-search-input"]', 'MSFT');
    await page.waitForFunction(() => window.location.hash.includes('q=MSFT'), { timeout: 5000 });
    const msftRows = await page.locator('[data-testid="trade-ledger-table"] tbody tr').count();
    assert.ok(msftRows >= 1, 'Expected at least 1 row for MSFT search');
    await page.fill('[data-testid="ledger-search-input"]', '');
    await page.waitForFunction(() => !window.location.hash.includes('q='), { timeout: 5000 });
    console.log(`[E2E] Ledger search verified (before=${beforeCount}, MSFT rows=${msftRows}).`);

    // Sort by Fees ($)
    const feesHeader = page.locator('[data-testid="trade-ledger-table"] th', { hasText: 'Fees ($)' });
    await feesHeader.locator('.MuiTableSortLabel-root').click();
    assert.strictEqual(await feesHeader.getAttribute('aria-sort'), 'descending');
    await feesHeader.locator('.MuiTableSortLabel-root').click();
    assert.strictEqual(await feesHeader.getAttribute('aria-sort'), 'ascending');

    // Open Trade Detail Drawer
    await page.locator('[data-testid="trade-ledger-table"] tbody tr').first().click();
    await page.waitForSelector('[data-testid="trade-detail-drawer"]', { timeout: 5000 });
    const drawerText = await page.locator('[data-testid="trade-detail-drawer"]').innerText();
    assert.ok(drawerText.includes('EXECUTION & SLIPPAGE') && drawerText.includes('Order IDs') && drawerText.includes('TRADE RATIONALE & THESIS'), 'Drawer missing expected sections');
    await page.screenshot({ path: `${SCREENSHOT_DIR}/p23_drawer_desktop.png`, fullPage: false });
    await page.click('[data-testid="close-trade-drawer-btn"]');
    await page.waitForSelector('[data-testid="trade-detail-drawer"]', { state: 'hidden', timeout: 5000 });
    console.log('[E2E] Trade Detail Drawer open/content/close verified.');

    // 6. Verify Retrospective deep-link route loads cleanly and renders content
    await page.goto(`${BASE_ORIGIN}/#/retrospective?date=2026-12-24`, { waitUntil: 'networkidle', timeout: 20000 });
    await page.waitForFunction(() => !document.querySelector('.MuiCircularProgress-root'), { timeout: 15000 });
    const retroText = await page.innerText('body');
    assert.ok(retroText.toLowerCase().includes('retrospective'), 'Expected Retrospective page heading');
    console.log('[E2E] Retrospective deep-link route verified.');

    // 7. Return to analytics overview for mobile screenshot
    await page.goto(TARGET_URL, { waitUntil: 'networkidle', timeout: 20000 });
    await page.waitForSelector('[data-testid="analytics-extended-kpis"]', { timeout: 15000 });
    await page.setViewportSize({ width: 390, height: 844 });
    await page.waitForTimeout(500);
    assert.strictEqual(await page.locator('[data-testid="filter-date-custom"]').isVisible(), true);
    await page.screenshot({ path: `${SCREENSHOT_DIR}/p23_overview_mobile.png`, fullPage: true });
    console.log('[E2E] Mobile overview screenshot verified.');
  } else {
    assert.strictEqual(await page.isVisible('[data-testid="analytics-empty-state"]'), true);
    console.log('[E2E] Empty state verified (no closed trades).');
  }

  assert.strictEqual(consoleErrors.length, 0, `Unexpected console errors: ${consoleErrors.join('; ')}`);
  console.log('[E2E] ALL PHASE 2 & 3 PLAYWRIGHT E2E CHECKS PASSED!');
  await browser.close();
})();
