const { chromium } = require('playwright');
const assert = require('assert');

const TARGET_URL = process.env.TARGET_URL || 'https://hom717-stock-trader-beta.julietmike.net';

(async () => {
  const browser = await chromium.launch({ headless: true });
  const context = await browser.newContext({ viewport: { width: 1440, height: 900 }, ignoreHTTPSErrors: true });
  const page = await context.newPage();

  const consoleErrors = [];
  const pageErrors = [];
  page.on('console', (msg) => {
    if (msg.type() === 'error') consoleErrors.push(msg.text());
  });
  page.on('pageerror', (err) => pageErrors.push(err.message));

  // Mock /api/agents/activity with deterministic payload for BVA & UI state verification
  let mockEmptyDeliberations = false;
  await page.route('**/api/agents/activity*', async (route) => {
    const payload = {
      status: 'HEALTHY',
      trading_enabled: true,
      pause_buying: true,
      watchlist_candidates_count: 3,
      monitored_positions_count: 1,
      dispatch_telemetry: {
        loop_state: 'sleeping',
        interval_seconds: 60,
        last_dispatch_at: new Date().toISOString(),
        next_dispatch_at: new Date(Date.now() + 45000).toISOString(),
      },
      agent_statuses: {
        tariq: { status: 'idle', reason: 'Ready for next cycle' },
        nawwar: { status: 'idle', reason: 'Ready for next cycle' },
        haziq: { status: 'idle', reason: 'Ready for next cycle' },
        danial: { status: 'idle', reason: 'Ready for next cycle' },
      },
      cycles: [
        {
          cycle_id: 'CYC-20261212-030000',
          watchlist_candidates: 3,
          total_candidates: mockEmptyDeliberations ? 0 : 1,
          passed_l1: mockEmptyDeliberations ? 0 : 1,
          passed_l2: mockEmptyDeliberations ? 0 : 1,
          passed_l3: mockEmptyDeliberations ? 0 : 1,
          orders_placed: 1,
          monitored_positions: 1,
        },
      ],
      stage_status: {
        l1: { buying: { status: 'PAUSED', count: 0 }, selling: { status: 'ACTIVE', count: 1 } },
        l2: { buying: { status: 'PAUSED', count: 0 }, selling: { status: 'ACTIVE', count: 1 } },
        l3: { buying: { status: 'PAUSED', count: 0 }, selling: { status: 'SKIPPED', count: 0 } },
        l4: { buying: { status: 'PAUSED', count: 0 }, selling: { status: 'ACTIVE', count: 1 } },
      },
      deliberations: mockEmptyDeliberations
        ? []
        : [
            {
              symbol: 'US.JAN',
              final_decision: 'APPROVED',
              tariq: { passed: true, s_tech: 78.5, reason: 'Strong momentum' },
              nawwar: { passed: true, s_sent: 72.0, reason: 'Positive news' },
              haziq: { passed: true, action: 'BUY', qty: 10, reason: 'Entry setup' },
              danial: { passed: true, rule_checks: [], notes: 'Passed Danial Risk Audit.' },
            },
          ],
      orders: [
        {
          order_id: 'ORD-717-001',
          symbol: 'US.JAN',
          side: 'BUY',
          qty: 10,
          price: 18.5,
          status: 'FILLED',
          created_at: new Date().toISOString(),
        },
      ],
    };
    await route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify(payload),
    });
  });

  await page.route('**/api/agents/orders*', async (route) => {
    await route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify({
        orders: [
          {
            order_id: 'ORD-717-001',
            symbol: 'US.JAN',
            side: 'BUY',
            qty: 10,
            price: 18.5,
            status: 'FILLED',
            created_at: new Date().toISOString(),
          },
        ],
        total: 1,
      }),
    });
  });

  await page.route('**/api/agents/pause-buying*', async (route) => {
    await route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify({ pause_buying: true }),
    });
  });

  await page.route('**/api/kline*', async (route) => {
    const candles = [];
    const nowSec = Math.floor(Date.now() / 1000);
    for (let i = 0; i < 150; i++) {
      const t = nowSec - (150 - i) * 86400;
      candles.push({
        time: t,
        open: 17.5 + (i % 5) * 0.2,
        high: 18.8 + (i % 5) * 0.2,
        low: 17.1 + (i % 5) * 0.2,
        close: 18.5 + (i % 5) * 0.2,
        volume: 1250000 + i * 1000,
      });
    }
    await route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify({ status: 'HEALTHY', connected: true, candles }),
    });
  });

  console.log('1. Navigating to /#/agents on:', TARGET_URL);
  await page.goto(`${TARGET_URL}/#/agents`, { waitUntil: 'networkidle', timeout: 30000 });
  await page.waitForSelector('#chip-latest-cycle-id', { timeout: 15000 });

  // 1. Header & Navigation Cleanup
  const navText = await page.locator('#nav-item-agents').last().innerText();
  assert.ok(navText.includes('L1–L4: Agent Team Activity'), `Expected L1–L4 nav label, got: ${navText}`);
  assert.ok(!navText.includes('->'), 'Nav label must not contain ->');

  const h5Text = await page.locator('h5').first().innerText();
  assert.strictEqual(h5Text.trim(), 'L1–L4: Agent Team Activity', `Expected L1–L4 heading, got: ${h5Text}`);

  const topBarLoc = page.locator('h6:has-text("US Stock Control")').first();
  const topBarText = await topBarLoc.innerText();
  assert.ok(topBarText.includes('US Stock Control • L1–L4: Agent Team Activity'), `Unexpected top bar text: ${topBarText}`);
  const topBarClipped = await topBarLoc.evaluate((el) => el.scrollWidth > el.clientWidth + 1);
  assert.strictEqual(topBarClipped, false, 'Top bar breadcrumb must not truncate at 1440px');

  // 2. Merged Dispatch Loop & Pipeline Header + Embedded Agent Status Pills
  assert.strictEqual(await page.locator('#pipeline-dispatch-monitor').count(), 0, 'Standalone #pipeline-dispatch-monitor must be removed');
  assert.strictEqual(await page.locator('#agent-paperclip-status-strip').count(), 0, 'Standalone #agent-paperclip-status-strip must be removed');
  assert.strictEqual(await page.locator('#dispatch-countdown-chip').count(), 1, 'Dispatch countdown chip must be in pipeline header');
  for (const agentKey of ['tariq', 'nawwar', 'haziq', 'danial']) {
    assert.strictEqual(await page.locator(`#agent-status-badge-${agentKey}`).count(), 1, `Missing inline status badge for ${agentKey}`);
  }

  // 3. Compact Banner & 4-Column Cycle Metrics & No Mid-Word Truncation & L3 SKIPPED Tooltip
  const bannerBox = await page.locator('#alert-pause-buying-active').boundingBox();
  assert.ok(bannerBox && bannerBox.height <= 64, `Monitor-only banner must be compact single-line (height=${bannerBox?.height})`);

  const metricChildren = await page.locator('#latest-cycle-metrics-bar > div').count();
  assert.strictEqual(metricChildren, 4, `Expected 4 uniform metric columns, got ${metricChildren}`);

  const l3Selling = page.locator('[data-testid="stage-l3-selling-chip"]');
  await l3Selling.hover();
  await page.waitForTimeout(300);
  const tooltipText = await page.locator('[role="tooltip"]').last().innerText();
  assert.ok(tooltipText.includes('Exit Sentinel bypasses L3 entry risk rules'), `Unexpected L3 SKIPPED tooltip: ${tooltipText}`);

  // 4. Empty Deliberation Logs "View Last Active Cycle" Toggle + Active Table Filter Highlight
  mockEmptyDeliberations = true;
  await page.click('#btn-refresh-agents');
  await page.waitForSelector('#btn-toggle-last-active-cycle', { timeout: 10000 });
  await page.click('#btn-toggle-last-active-cycle');
  await page.waitForSelector('#chip-deliberation-US\\.JAN', { timeout: 10000 });

  // Highlight active table filter
  await page.click('#order-status-select');
  await page.click('li[data-value="FILLED"]');
  await page.waitForTimeout(200);
  const statusActiveAttr = await page.locator('#order-status-select').locator('..').locator('..').getAttribute('data-filter-active');
  assert.strictEqual(statusActiveAttr, 'true', 'Active OpenD Status filter must set data-filter-active="true"');

  // 5. Candlestick Chart Modal Toolbar & OHLCV Fix (Light Mode contrast check)
  await page.click('#btn-theme-toggle'); // Switch to Light Mode to verify orange-on-white contrast
  await page.waitForTimeout(300);

  // Click chart icon on US.JAN row
  await page.locator('button[aria-label*="Chart"], button:has(svg[data-testid="ShowChartIcon"])').first().click();
  await page.waitForSelector('[data-testid="kline-zoom-40"]', { timeout: 10000 });

  const klineCheck = await page.evaluate(() => {
    const btn40 = document.querySelector('[data-testid="kline-zoom-40"]');
    const btnAll = document.querySelector('[data-testid="kline-zoom-all"]');
    const btnIn = document.querySelector('[data-testid="kline-zoom-in"]');
    const btnOut = document.querySelector('[data-testid="kline-zoom-out"]');
    const ohlcv = document.querySelector('[data-testid="kline-ohlcv-bar"]');
    return {
      btn40Clipped: btn40 ? btn40.scrollWidth > btn40.clientWidth + 1 : true,
      btnAllColor: btnAll ? getComputedStyle(btnAll).color : null,
      btnInColor: btnIn ? getComputedStyle(btnIn).color : null,
      btnOutColor: btnOut ? getComputedStyle(btnOut).color : null,
      ohlcvText: ohlcv ? ohlcv.innerText : '',
      ohlcvClipped: ohlcv ? ohlcv.scrollWidth > ohlcv.clientWidth + 1 : true,
    };
  });
  console.log('Kline check:', klineCheck);
  assert.strictEqual(klineCheck.btn40Clipped, false, '40 Candles button must not clip');
  assert.notStrictEqual(klineCheck.btnAllColor, 'rgb(255, 255, 255)', 'Unselected All button must not have white text in light mode');
  assert.notStrictEqual(klineCheck.btnInColor, 'rgb(255, 255, 255)', 'Unselected + button must not have white text in light mode');
  assert.ok(klineCheck.ohlcvText.includes('Vol'), 'OHLCV bar must show Vol');
  assert.strictEqual(klineCheck.ohlcvClipped, false, 'OHLCV bar must not clip');

  await page.locator('[data-testid="kline-zoom-in"]').hover();
  await page.waitForTimeout(250);
  const zoomInTip = await page.locator('[role="tooltip"]').last().innerText();
  assert.ok(zoomInTip.includes('Zoom in: fewer candles'), `Unexpected + tooltip: ${zoomInTip}`);

  await page.locator('[data-testid="kline-zoom-out"]').hover();
  await page.waitForTimeout(250);
  const zoomOutTip = await page.locator('[role="tooltip"]').last().innerText();
  assert.ok(zoomOutTip.includes('Zoom out: more candles'), `Unexpected - tooltip: ${zoomOutTip}`);

  assert.strictEqual(pageErrors.length, 0, `Uncaught page errors: ${pageErrors.join('; ')}`);
  console.log('ALL HOM-717 PLAYWRIGHT ASSERTIONS PASSED! Console errors:', consoleErrors.length);

  await browser.close();
})();
