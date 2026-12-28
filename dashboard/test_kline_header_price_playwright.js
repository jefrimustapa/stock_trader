const { chromium } = require('playwright');
const assert = require('assert');

const TARGET_URL = process.env.TEST_URL || 'http://stock-kline-header-beta:3000';

async function run() {
  const browser = await chromium.launch({ headless: true });
  try {
    const context = await browser.newContext({ viewport: { width: 1280, height: 860 } });
    const page = await context.newPage();
    const pageErrors = [];
    page.on('pageerror', (err) => pageErrors.push(err.message));

    let singleDailyOnly = false;

    await page.route('**/api/status', async (route) => {
      await route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify({
          status: 'ok',
          opend_status: 'CONNECTED',
          trading_mode: 'DAY',
          market_status: { label: 'Closed', category: 'closed', is_open: false },
          user: { email: 'qa@example.com' },
        }),
      });
    });

    await page.route('**/api/data*', async (route) => {
      await route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify({
          status: 'ok',
          trading_mode: 'DAY',
          momentum: [
            {
              symbol: 'US.KSS',
              name: 'US.KSS',
              price: 23.13, // stale order fill price; change_pct intentionally omitted
              rvol: 2.3,
              volume: 1200000,
              lane: 'MOMENTUM',
            },
          ],
          setup: [],
          watchlist: [
            {
              symbol: 'US.KSS',
              name: 'US.KSS',
              price: 23.13,
              rvol: 2.3,
              volume: 1200000,
              lane: 'MOMENTUM',
            },
          ],
        }),
      });
    });

    await page.route('**/api/agents/orders*', async (route) => {
      await route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify({ status: 'OK', count: 0, orders: [], total: 0 }),
      });
    });

    await page.route('**/api/kline*', async (route) => {
      if (route.request().method() === 'POST') {
        await route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ status: 'OK' }) });
        return;
      }
      const reqUrl = new URL(route.request().url());
      const intv = reqUrl.searchParams.get('interval') || 'day';
      const candles = intv === 'day'
        ? (singleDailyOnly
            ? [{ time: '2026-12-28', open: 22.1, high: 23.5, low: 22.0, close: 22.97, volume: 1570000 }]
            : [
                { time: '2026-12-27', open: 21.8, high: 22.3, low: 21.7, close: 22.00, volume: 900000 },
                { time: '2026-12-28', open: 22.04, high: 23.68, low: 22.02, close: 22.97, volume: 1570000 },
              ])
        : [
            { time: 1798038000, open: 22.8, high: 23.0, low: 22.7, close: 22.9, volume: 40000 },
            { time: 1798038900, open: 22.9, high: 23.1, low: 22.85, close: 23.05, volume: 55000 },
          ];
      await route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify({
          status: 'HEALTHY',
          connected: true,
          opend_status: 'CONNECTED',
          symbol: 'US.KSS',
          interval: intv,
          count: candles.length,
          candles,
        }),
      });
    });

    // Scenario 1: 1D loads -> header shows $22.97 and +4.41% (not $23.13 and +0.00%)
    await page.goto(`${TARGET_URL}/#/watchlist`, { waitUntil: 'networkidle' });
    await page.waitForTimeout(600);
    await page.locator('tr:has-text("US.KSS")').first().click();
    await page.locator('[data-testid="kline-header-price"]').waitFor({ timeout: 10000 });
    await page.waitForTimeout(600);

    const price1d = await page.locator('[data-testid="kline-header-price"]').innerText();
    const change1d = await page.locator('[data-testid="kline-header-change"]').innerText();
    console.log('1D header:', price1d, change1d);
    assert.strictEqual(price1d.trim(), '$22.97');
    assert.strictEqual(change1d.trim(), '+4.41%');

    // Scenario 2: Switch to 15M -> price updates to $23.05, keeps cached daily +4.41%
    await page.getByText('15M', { exact: true }).click();
    await page.waitForTimeout(600);
    const price15m = await page.locator('[data-testid="kline-header-price"]').innerText();
    const change15m = await page.locator('[data-testid="kline-header-change"]').innerText();
    console.log('15M header:', price15m, change15m);
    assert.strictEqual(price15m.trim(), '$23.05');
    assert.strictEqual(change15m.trim(), '+4.41%');

    // Scenario 3: Single 1D candle & no caller change_pct -> % badge is hidden
    singleDailyOnly = true;
    await page.getByText('1D', { exact: true }).click();
    await page.waitForTimeout(600);
    const priceSingle = await page.locator('[data-testid="kline-header-price"]').innerText();
    const changeBadgeCount = await page.locator('[data-testid="kline-header-change"]').count();
    console.log('Single 1D candle header:', priceSingle, 'changeBadgeCount:', changeBadgeCount);
    assert.strictEqual(priceSingle.trim(), '$22.97');
    assert.strictEqual(changeBadgeCount, 0);

    assert.strictEqual(pageErrors.length, 0, `Page errors: ${pageErrors.join('; ')}`);
    console.log('ALL HEADER PRICE E2E CHECKS PASSED');
  } finally {
    await browser.close();
  }
}

run().catch((err) => {
  console.error('E2E FAILED:', err);
  process.exit(1);
});
