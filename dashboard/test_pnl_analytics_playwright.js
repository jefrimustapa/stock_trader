const { chromium } = require('playwright');
const assert = require('assert');

const TARGET_URL = process.env.BETA_URL || 'https://hom-662-stock-trader-beta.julietmike.net/#/analytics';
const SCREENSHOT_PATH = process.env.SCREENSHOT_PATH || '/qa/hom662_analytics_beta.png';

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

  // 1. Verify all 6 KPI cards render
  const kpiIds = [
    'kpi-card-net-realized',
    'kpi-card-unrealized',
    'kpi-card-win-rate',
    'kpi-card-profit-factor',
    'kpi-card-avg-win-loss',
    'kpi-card-trades-fees',
  ];
  for (const id of kpiIds) {
    const visible = await page.isVisible(`[data-testid="${id}"]`);
    assert.strictEqual(visible, true, `Expected KPI card ${id} to be visible`);
  }
  console.log('[E2E] All 6 KPI cards verified.');

  // Wait for loading spinner to finish
  await page.waitForFunction(() => !document.querySelector('.MuiCircularProgress-root'), { timeout: 15000 });

  const hasLedger = await page.isVisible('[data-testid="trade-ledger-table"]');
  if (hasLedger) {
    // 2. Verify 4 charts render
    for (const cid of ['chart-equity-curve', 'chart-period-pnl', 'chart-symbol-pnl', 'chart-exit-distribution']) {
      assert.strictEqual(await page.isVisible(`[data-testid="${cid}"]`), true, `Expected ${cid} to be visible`);
    }
    console.log('[E2E] All 4 charts and trade ledger verified.');

    // Capture full-page screenshot of populated analytics
    await page.screenshot({ path: SCREENSHOT_PATH, fullPage: true });
    console.log(`[E2E] Screenshot saved to ${SCREENSHOT_PATH}`);

    // 3. Test CSV export download
    const [download] = await Promise.all([
      page.waitForEvent('download', { timeout: 10000 }),
      page.click('[data-testid="export-csv-btn"]'),
    ]);
    const filename = download.suggestedFilename();
    assert.ok(filename.endsWith('.csv'), `Expected .csv download, got ${filename}`);
    console.log(`[E2E] CSV export verified: ${filename}`);

    // 4. Test date preset toggle (7D -> All Time)
    await page.click('[data-testid="filter-date-7d"]');
    await page.click('[data-testid="filter-date-all"]');
  } else {
    console.log('[E2E] No closed trades in DB; verifying empty state.');
    assert.strictEqual(await page.isVisible('[data-testid="analytics-empty-state"]'), true);
    await page.screenshot({ path: SCREENSHOT_PATH, fullPage: true });
  }

  // 5. Trigger empty state explicitly via Custom invalid range (Start > End)
  await page.click('[data-testid="filter-date-custom"]');
  await page.fill('[data-testid="filter-custom-start"]', '2099-01-01');
  await page.fill('[data-testid="filter-custom-end"]', '2020-01-01');
  await page.waitForSelector('[data-testid="analytics-empty-state"]', { timeout: 5000 });
  console.log('[E2E] Empty state verified on non-matching filter.');

  // Reset filters
  await page.click('[data-testid="filter-reset-btn"]');

  assert.strictEqual(consoleErrors.length, 0, `Unexpected console errors: ${consoleErrors.join('; ')}`);
  console.log('[E2E] ALL PLAYWRIGHT E2E CHECKS PASSED!');

  await browser.close();
})();
