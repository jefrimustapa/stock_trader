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

  // 1. Verify Filter Bar renders ABOVE KPI grid
  const filterBox = await page.locator('[data-testid="analytics-filter-bar"]').boundingBox();
  const kpiBox = await page.locator('[data-testid="analytics-kpi-grid"]').boundingBox();
  assert.ok(filterBox && kpiBox, 'Expected filter bar and KPI grid to be visible');
  assert.ok(filterBox.y < kpiBox.y, `Expected Filter Bar (y=${filterBox.y}) above KPI grid (y=${kpiBox.y})`);
  console.log('[E2E] Filter bar above KPI grid verified.');

  // 2. Verify all 6 KPI cards & Live Snapshot label render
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
  assert.strictEqual(await page.isVisible('[data-testid="kpi-unrealized-scope"]'), true, 'Expected Live Snapshot badge');
  console.log('[E2E] All 6 KPI cards + Live Snapshot verified.');

  // Wait for loading spinner to finish
  await page.waitForFunction(() => !document.querySelector('.MuiCircularProgress-root'), { timeout: 15000 });

  const hasLedger = await page.isVisible('[data-testid="trade-ledger-table"]');
  if (hasLedger) {
    // 2. Verify 4 charts + Fees ($) column + ET timestamps render
    for (const cid of ['chart-equity-curve', 'chart-period-pnl', 'chart-symbol-pnl', 'chart-exit-distribution']) {
      assert.strictEqual(await page.isVisible(`[data-testid="${cid}"]`), true, `Expected ${cid} to be visible`);
    }
    const ledgerText = await page.locator('[data-testid="trade-ledger-table"]').textContent();
    assert.ok(ledgerText.includes('Fees ($)'), 'Expected Fees ($) column header in Trade Ledger');
    assert.ok(ledgerText.includes(' ET'), 'Expected ET timezone suffix in Trade Ledger timestamps');
    console.log('[E2E] All 4 charts, Fees ($) column, ET timestamps, and trade ledger verified.');

    // Capture full-page screenshot of populated analytics
    await page.screenshot({ path: SCREENSHOT_PATH, fullPage: true });
    console.log(`[E2E] Screenshot saved to ${SCREENSHOT_PATH}`);

    // 3. Sort by Fees ($) header and assert aria-sort toggles desc -> asc and values reorder
    const feesHeader = page.locator('[data-testid="trade-ledger-table"] th', { hasText: 'Fees ($)' });
    const feesSortBtn = feesHeader.locator('.MuiTableSortLabel-root');
    await feesSortBtn.click();
    assert.strictEqual(await feesHeader.getAttribute('aria-sort'), 'descending', 'Expected Fees ($) descending sort');
    const firstDescFee = parseFloat((await page.locator('[data-testid="trade-ledger-table"] tbody tr').first().locator('td').nth(7).innerText()).replace(/[^0-9.-]/g, ''));
    await feesSortBtn.click();
    assert.strictEqual(await feesHeader.getAttribute('aria-sort'), 'ascending', 'Expected Fees ($) ascending sort');
    const firstAscFee = parseFloat((await page.locator('[data-testid="trade-ledger-table"] tbody tr').first().locator('td').nth(7).innerText()).replace(/[^0-9.-]/g, ''));
    assert.ok(firstDescFee >= firstAscFee, `Expected desc fee (${firstDescFee}) >= asc fee (${firstAscFee})`);
    console.log(`[E2E] Fees ($) sort verified: desc=$${firstDescFee.toFixed(2)}, asc=$${firstAscFee.toFixed(2)}`);

    // 4. Test CSV export download
    const [download] = await Promise.all([
      page.waitForEvent('download', { timeout: 10000 }),
      page.click('[data-testid="export-csv-btn"]'),
    ]);
    const filename = download.suggestedFilename();
    assert.ok(filename.endsWith('.csv'), `Expected .csv download, got ${filename}`);
    console.log(`[E2E] CSV export verified: ${filename}`);

    // 5. Test Side filter & URL hash reload persistence
    await page.click('[data-testid="filter-side-select"]');
    await page.getByRole('option', { name: 'LONG' }).click();
    await page.waitForFunction(() => window.location.hash.includes('side=LONG'), { timeout: 5000 });
    await page.reload({ waitUntil: 'networkidle' });
    await page.waitForSelector('[data-testid="analytics-page"]', { timeout: 15000 });
    assert.ok(page.url().includes('side=LONG'), 'Expected side=LONG to persist after reload');
    const sideSelectText = await page.locator('[data-testid="filter-side-select"]').innerText();
    assert.ok(sideSelectText.includes('LONG'), `Expected Side select to display LONG after reload, got: ${sideSelectText}`);
    console.log('[E2E] Side filter URL hash reload persistence verified.');

    // 6. Test Exit Trigger filter dropdown
    await page.click('[data-testid="filter-reset-btn"]');
    await page.click('[data-testid="filter-exit-trigger-select"]');
    const options = page.getByRole('option');
    const optCount = await options.count();
    if (optCount > 1) {
      await options.nth(1).click();
      await page.waitForFunction(() => window.location.hash.includes('exit='), { timeout: 5000 });
    } else {
      await options.nth(0).click();
    }
    await page.click('[data-testid="filter-reset-btn"]');

    // 7. Test date preset toggle (7D -> All Time)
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
