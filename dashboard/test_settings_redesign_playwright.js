const assert = require('assert');
const http = require('http');
const fs = require('fs');
const path = require('path');
const { chromium } = require('playwright');

const DIST_DIR = process.env.DIST_DIR || '/work/dist';

function startStaticServer(rootDir) {
  const mime = {
    '.html': 'text/html; charset=utf-8',
    '.js': 'application/javascript; charset=utf-8',
    '.css': 'text/css; charset=utf-8',
    '.svg': 'image/svg+xml',
    '.png': 'image/png',
    '.json': 'application/json',
    '.woff2': 'font/woff2',
  };
  return new Promise((resolve) => {
    const server = http.createServer((req, res) => {
      const cleanUrl = (req.url || '/').split('?')[0];
      if (cleanUrl.startsWith('/api/')) {
        res.writeHead(404, { 'Content-Type': 'application/json' });
        res.end(JSON.stringify({ error: 'Not mocked' }));
        return;
      }
      let filePath = path.join(rootDir, cleanUrl === '/' ? 'index.html' : cleanUrl);
      if (!fs.existsSync(filePath) || fs.statSync(filePath).isDirectory()) {
        filePath = path.join(rootDir, 'index.html');
      }
      const ext = path.extname(filePath);
      res.writeHead(200, { 'Content-Type': mime[ext] || 'application/octet-stream' });
      fs.createReadStream(filePath).pipe(res);
    });
    server.listen(0, '127.0.0.1', () => resolve(server));
  });
}

(async () => {
  const server = await startStaticServer(DIST_DIR);
  const { port } = server.address();
  const baseUrl = `http://127.0.0.1:${port}`;
  const browser = await chromium.launch({ headless: true });

  const mockConfig = {
    min_price: 10.0,
    min_market_cap: 1000000000.0,
    min_volume: 1000000.0,
    min_rvol: 1.3,
    max_rvol: 20.0,
    max_candidates_per_lane: 5,
    max_cloud_results: 1000,
    max_buying_power: 100000.0,
    agent_orders_per_page: 10,
    scan_interval_seconds: 300,
    trading_enabled: true,
    mode_exit_enforcement_enabled: false,
    allow_scale_in: true,
    retention_enabled: false,
    deliberations_retention_days: 14,
    cycles_retention_days: 30,
    keep_order_linked_deliberations: true,
    prune_backup_files: false,
    finnhub_configured: true,
    finnhub_key_masked: '••••1234',
  };

  const mockAudit = [
    {
      id: 1,
      user: 'jefri.mustapa',
      timestamp: '2026-12-26T06:00:00Z',
      old_values: JSON.stringify({ allow_scale_in: true }),
      new_values: JSON.stringify({ allow_scale_in: false }),
    },
    {
      id: 2,
      user: 'jefri.mustapa',
      timestamp: '2026-12-26T05:00:00Z',
      old_values: JSON.stringify({ min_price: 10, scan_interval_seconds: 300 }),
      new_values: JSON.stringify({ min_price: 5, scan_interval_seconds: 120 }),
    },
  ];

  const patchBodies = [];
  const consoleErrors = [];

  try {
    const context = await browser.newContext({ viewport: { width: 1440, height: 900 } });
    const page = await context.newPage();

    page.on('console', (msg) => {
      if (msg.type() === 'error' && !msg.text().includes('500 (Internal Server Error)')) {
        consoleErrors.push(msg.text());
      }
    });

    await page.route('**/api/**', async (route) => {
      const url = new URL(route.request().url());
      const method = route.request().method();
      const pathname = url.pathname;

      if (pathname === '/api/screener/config' && method === 'GET') {
        return route.fulfill({
          status: 200,
          contentType: 'application/json',
          body: JSON.stringify({ config: mockConfig, updated_at: '2026-12-26T06:00:00Z', updated_by: 'jefri.mustapa' }),
        });
      }
      if (pathname === '/api/screener/config' && method === 'PATCH') {
        const body = JSON.parse(route.request().postData() || '{}');
        patchBodies.push(body);
        Object.assign(mockConfig, body);
        return route.fulfill({
          status: 200,
          contentType: 'application/json',
          body: JSON.stringify({ config: mockConfig, updated_at: new Date().toISOString(), updated_by: 'jefri.mustapa' }),
        });
      }
      if (pathname === '/api/screener/config/audit') {
        return route.fulfill({
          status: 200,
          contentType: 'application/json',
          body: JSON.stringify({ audit: mockAudit }),
        });
      }
      if (pathname === '/api/agents/retention/status') {
        return route.fulfill({
          status: 200,
          contentType: 'application/json',
          body: JSON.stringify({
            storage: { total_db_bytes: 5242880, backup_count: 2, backup_total_bytes: 204800 },
            counts: { deliberations_total: 120, cycles_total: 40, paper_orders_total: 8 },
          }),
        });
      }
      if (pathname === '/api/trading-mode' && method === 'POST') {
        return route.fulfill({
          status: 500,
          contentType: 'application/json',
          body: JSON.stringify({ error: 'Mocked trading mode failure' }),
        });
      }
      if (pathname === '/api/status') {
        return route.fulfill({
          status: 200,
          contentType: 'application/json',
          body: JSON.stringify({ opend_connected: true, trading_mode: 'DAY', trading_enabled: true }),
        });
      }
      return route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify({ ok: true, items: [], accounts: [], data: {} }),
      });
    });

    // Desktop check
    await page.goto(`${baseUrl}/#/settings`, { waitUntil: 'networkidle' });
    await page.waitForSelector('#page-settings', { timeout: 10000 });
    await page.waitForSelector('#card-pipeline-scan-interval', { timeout: 5000 });

    // 1. Header status strip chips
    assert.strictEqual(await page.locator('#settings-status-strip').isVisible(), true);
    assert.ok((await page.locator('#chip-status-finnhub').textContent()).includes('Finnhub: OK'));

    // 2. Regression: Finnhub NOT on Screener tab; Scan Interval count === 1
    assert.strictEqual(await page.locator('#card-pipeline-scan-interval').count(), 1);
    assert.strictEqual(await page.locator('#card-finnhub-api-key').count(), 0);

    // Save button disabled when clean
    assert.strictEqual(await page.locator('#btnSaveConfig').isDisabled(), true);

    // Screenshot desktop Screener tab
    await page.screenshot({ path: '/tmp/settings-v2-desktop-screener.png', fullPage: true });

    // 3. Edit min_price + scan_interval_seconds -> dirty state & tab switch guard
    await page.fill('#inputMinPrice', '5');
    await page.click('#chip-scan-interval-120');
    assert.strictEqual(await page.locator('#btnSaveConfig').isDisabled(), false);
    const diffText = await page.locator('#screener-diff-summary').textContent();
    assert.ok(diffText.includes('Min Price') && diffText.includes('Scan Interval'), `Unexpected diff summary: ${diffText}`);

    // Attempting to switch tab should open discard dialog
    await page.click('#tab-capital-risk');
    await page.waitForSelector('#dialog-unsaved-changes', { timeout: 5000 });
    await page.click('#btn-unsaved-stay');
    assert.strictEqual(await page.locator('#tab-panel-screener').isVisible(), true);

    // Save screener -> PATCH includes BOTH min_price and scan_interval_seconds
    await page.click('#btnSaveConfig');
    await page.waitForSelector('#configAlertSuccess', { timeout: 5000 });
    assert.strictEqual(patchBodies.length, 1);
    assert.strictEqual(patchBodies[0].min_price, 5);
    assert.strictEqual(patchBodies[0].scan_interval_seconds, 120);
    assert.strictEqual(await page.locator('#btnSaveConfig').isDisabled(), true);

    // 4. Tab 1: Trading & Risk -> NO duplicate scan-interval card!
    await page.click('#tab-capital-risk');
    await page.waitForSelector('#tab-panel-capital', { timeout: 5000 });
    assert.strictEqual(await page.locator('#card-pipeline-scan-interval').count(), 0);
    assert.strictEqual(await page.locator('#card-master-trading-toggle').isVisible(), true);

    // Regression: immediate toggle MUST preserve unrelated unsaved edit on max_buying_power
    await page.fill('#inputMaxBuyingPower', '75000');
    assert.strictEqual(await page.locator('#btnSaveCapitalConfig').isDisabled(), false);
    await page.click('#switch-allow-scale-in');
    await page.waitForSelector('#configAlertSuccess', { timeout: 5000 });
    assert.strictEqual(await page.locator('#inputMaxBuyingPower').inputValue(), '75000');
    assert.strictEqual(await page.locator('#btnSaveCapitalConfig').isDisabled(), false);
    // Reset back so later navigation isn't blocked by unsaved dialog
    await page.click('#btnResetCapitalDefaults');
    await page.waitForFunction(() => document.querySelector('#inputMaxBuyingPower')?.value === '100000');

    // Regression: failing POST /api/trading-mode MUST show error alert, never fake success
    await page.click('#btn-settings-toggle-trading-mode');
    await page.waitForSelector('#configAlertError', { timeout: 5000 });
    assert.strictEqual(await page.locator('#configAlertSuccess').count(), 0);
    assert.ok((await page.locator('#configAlertError').textContent()).includes('Mocked trading mode failure'));

    await page.screenshot({ path: '/tmp/settings-v2-desktop-risk.png', fullPage: true });

    // 5. Tab 2: Gateway & API -> Finnhub card lives here!
    await page.click('#tab-opend-gateway');
    await page.waitForSelector('#tab-panel-opend', { timeout: 5000 });
    assert.strictEqual(await page.locator('#card-finnhub-api-key').isVisible(), true);

    // 6. Tab 3: Display -> NO retention card here!
    await page.click('#tab-agent-display');
    await page.waitForSelector('#tab-panel-display', { timeout: 5000 });
    assert.strictEqual(await page.locator('#card-data-retention-policy').count(), 0);

    // 7. Tab 4: Data & Audit -> Retention + unified diff audit log + category filters
    await page.click('#tab-data-audit');
    await page.waitForSelector('#tab-panel-audit', { timeout: 5000 });
    assert.strictEqual(await page.locator('#card-data-retention-policy').isVisible(), true);
    assert.strictEqual(await page.locator('#card-audit-log').isVisible(), true);
    const firstEntryText = await page.locator('[data-testid="audit-log-entry"]').first().textContent();
    assert.ok(firstEntryText.includes('Allow Scale-In: ON → OFF'), `Expected clean diff in audit log, got: ${firstEntryText}`);
    assert.ok(!firstEntryText.includes('undefined'), 'Audit log must never render undefined');

    await page.click('#chip-audit-filter-screener');
    assert.strictEqual(await page.locator('[data-testid="audit-log-entry"]').count(), 1);
    await page.click('#chip-audit-filter-all');
    assert.strictEqual(await page.locator('[data-testid="audit-log-entry"]').count(), 2);
    await page.screenshot({ path: '/tmp/settings-v2-desktop-audit.png', fullPage: true });

    // 8. Hash routing direct load for ?tab=audit
    await page.goto(`${baseUrl}/#/settings?tab=audit`, { waitUntil: 'networkidle' });
    await page.waitForSelector('#tab-panel-audit', { timeout: 5000 });

    // 9. Mobile viewport (390x844) overflow check & Select sync
    await page.setViewportSize({ width: 390, height: 844 });
    await page.goto(`${baseUrl}/#/settings`, { waitUntil: 'networkidle' });
    await page.waitForSelector('#select-settings-section', { timeout: 5000 });
    const hasOverflow = await page.evaluate(() => document.documentElement.scrollWidth > window.innerWidth + 1);
    assert.strictEqual(hasOverflow, false, 'Mobile viewport must not overflow horizontally');
    await page.screenshot({ path: '/tmp/settings-v2-mobile-screener.png', fullPage: true });

    await page.click('#select-settings-section');
    await page.click('li[role="option"]:has-text("Data & Audit")');
    await page.waitForSelector('#tab-panel-audit', { timeout: 5000 });

    assert.strictEqual(consoleErrors.length, 0, `Unexpected console errors: ${consoleErrors.join(' | ')}`);
    console.log('PASS: test_settings_redesign_playwright.js (desktop + mobile, all 5 tabs, dirty guard, PATCH, audit diff)');
  } finally {
    await browser.close();
    server.close();
  }
})().catch((err) => {
  console.error('FAIL:', err);
  process.exit(1);
});
