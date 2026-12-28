const { chromium } = require('playwright');
const assert = require('assert');

const TARGET_URL = process.env.TEST_URL || 'http://stock-kline-markers-beta:3000';
const SCREENSHOT_PATH = process.env.SCREENSHOT_PATH || '/tmp/kline-markers-beta.png';

function buildSample15mCandles() {
  // 2026-12-23 10:00 EST == 15:00 UTC (epoch 1798038000)
  const startUnix = Math.floor(Date.UTC(2026, 11, 23, 15, 0, 0) / 1000);
  const candles = [];
  let price = 22.0;
  for (let i = 0; i < 40; i++) {
    const t = startUnix + i * 900;
    const open = Number(price.toFixed(2));
    const delta = i === 10 ? 0.5 : i === 25 ? -0.35 : (i % 3 === 0 ? 0.14 : -0.07);
    const close = Number((open + delta).toFixed(2));
    const high = Number((Math.max(open, close) + 0.12).toFixed(2));
    const low = Number((Math.min(open, close) - 0.11).toFixed(2));
    candles.push({
      time: t,
      timestamp: t,
      open,
      high,
      low,
      close,
      volume: 40000 + i * 1200,
    });
    price = close;
  }
  return candles;
}

async function run() {
  const browser = await chromium.launch({ headless: true });
  try {
    const context = await browser.newContext({ viewport: { width: 1280, height: 860 } });
    const page = await context.newPage();

    const pageErrors = [];
    page.on('pageerror', (err) => pageErrors.push(err.message));

    const candles = buildSample15mCandles();
    const buyCandleUnix = candles[10].time;
    const sellCandleUnix = candles[25].time;

    const sampleOrders = [
      {
        id: 101,
        order_id: 'ORD-101',
        symbol: 'US.KSS',
        order_side: 'BUY',
        status: 'FILLED',
        quantity: 20,
        dealt_qty: 20,
        entry_price: candles[10].close,
        dealt_avg_price: candles[10].close,
        created_at: new Date((buyCandleUnix + 120) * 1000).toISOString(),
      },
      {
        id: 102,
        order_id: 'ORD-102',
        symbol: 'US.KSS',
        order_side: 'SELL',
        status: 'FILLED',
        quantity: 20,
        dealt_qty: 20,
        entry_price: candles[25].high,
        dealt_avg_price: candles[25].high,
        created_at: new Date((sellCandleUnix + 180) * 1000).toISOString(),
      },
      {
        id: 99,
        order_id: 'ORD-99',
        symbol: 'US.KSS',
        order_side: 'BUY',
        status: 'FILLED',
        quantity: 5,
        dealt_qty: 5,
        entry_price: 21.0,
        dealt_avg_price: 21.0,
        created_at: '2026-12-10T15:00:00Z',
      },
    ];

    let ordersMode = 'ok';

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
              name: "Kohl's Corp",
              price: 23.13,
              change_pct: 4.5,
              rvol: 2.3,
              volume: 1200000,
              lane: 'MOMENTUM',
            },
          ],
          setup: [],
          watchlist: [
            {
              symbol: 'US.KSS',
              name: "Kohl's Corp",
              price: 23.13,
              change_pct: 4.5,
              rvol: 2.3,
              volume: 1200000,
              lane: 'MOMENTUM',
            },
          ],
        }),
      });
    });

    await page.route('**/api/kline*', async (route) => {
      if (route.request().method() === 'POST') {
        await route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ status: 'OK' }) });
        return;
      }
      const reqUrl = new URL(route.request().url());
      const intv = reqUrl.searchParams.get('interval') || 'day';
      const payloadCandles = intv === 'day'
        ? [
            { time: '2026-12-10', open: 20.8, high: 21.5, low: 20.6, close: 21.2, volume: 300000 },
            { time: '2026-12-22', open: 21.5, high: 22.2, low: 21.4, close: 22.0, volume: 420000 },
            { time: '2026-12-23', open: 22.0, high: 23.4, low: 21.9, close: 23.1, volume: 650000 },
          ]
        : candles;
      await route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify({
          status: 'HEALTHY',
          connected: true,
          opend_status: 'CONNECTED',
          symbol: 'US.KSS',
          interval: intv,
          count: payloadCandles.length,
          candles: payloadCandles,
        }),
      });
    });

    await page.route('**/api/agents/orders*', async (route) => {
      if (ordersMode === 'error') {
        await route.fulfill({
          status: 500,
          contentType: 'application/json',
          body: JSON.stringify({ error: 'simulated orders failure' }),
        });
        return;
      }
      await route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify({
          status: 'OK',
          count: sampleOrders.length,
          orders: sampleOrders,
          total: sampleOrders.length,
        }),
      });
    });

    // Scenario 1: Open Watchlist -> US.KSS -> switch to 15M -> verify markers & screenshot
    await page.goto(`${TARGET_URL}/#/watchlist`, { waitUntil: 'networkidle' });
    await page.waitForTimeout(800);
    const kssRow = page.locator('tr:has-text("US.KSS")').first();
    await kssRow.waitFor({ timeout: 10000 });
    await kssRow.click();
    await page.locator('#kline-chart-container canvas').first().waitFor({ timeout: 10000 });
    await page.waitForTimeout(500);

    // On 1D, all 3 trades match the 3 daily candles (2026-12-10 + 2026-12-23)
    const toggle1d = page.locator('[data-testid="kline-trades-toggle"]');
    await toggle1d.waitFor({ timeout: 5000 });
    const text1d = await toggle1d.innerText();
    console.log('1D Trades chip:', text1d);
    assert(text1d.includes('Trades (3)'), `Expected Trades (3) on 1D, got ${text1d}`);

    // Switch to 15M
    await page.getByText('15M', { exact: true }).click();
    await page.waitForTimeout(700);
    const toggle15m = page.locator('[data-testid="kline-trades-toggle"]');
    const text15m = await toggle15m.innerText();
    console.log('15M Trades chip:', text15m);
    assert(text15m.includes('Trades (2)'), `Expected Trades (2) on 15M, got ${text15m}`);

    // Verify out-of-range notice
    const oorNotice = page.locator('[data-testid="kline-trades-out-of-range"]');
    assert((await oorNotice.count()) === 1, 'Expected out-of-range notice on 15M');
    console.log('Out-of-range notice:', await oorNotice.innerText());

    // Capture screenshot of the drawer with markers ON
    await page.screenshot({ path: SCREENSHOT_PATH });
    console.log('Saved screenshot to', SCREENSHOT_PATH);

    // Toggle OFF and back ON
    await toggle15m.click();
    await page.waitForTimeout(250);
    await toggle15m.click();
    await page.waitForTimeout(250);

    // Sweep mouse across chart canvas to confirm hover OHLC trade chip renders
    const box = await page.locator('#kline-chart-container').boundingBox();
    let sawHoverTradeBadge = false;
    for (let pct = 0.15; pct <= 0.85; pct += 0.03) {
      await page.mouse.move(box.x + box.width * pct, box.y + box.height * 0.5);
      await page.waitForTimeout(60);
      if ((await page.locator('[data-testid="kline-ohlcv-trades"]').count()) > 0) {
        console.log('Hover trade badge:', await page.locator('[data-testid="kline-ohlcv-trades"]').innerText());
        sawHoverTradeBadge = true;
        await page.screenshot({ path: '/tmp/kline-markers-hover.png' });
        break;
      }
    }
    assert(sawHoverTradeBadge, 'Expected hover trade badge in OHLC bar when hovering marked candle');

    // Scenario 2: Orders API returns 500 -> chart still renders cleanly with no Trades chip
    ordersMode = 'error';
    await page.getByRole('button', { name: 'Reload chart' }).click();
    await page.waitForTimeout(700);
    assert((await page.locator('#kline-chart-container canvas').count()) > 0, 'Chart canvas should still render on orders API 500');
    assert((await page.locator('[data-testid="kline-trades-toggle"]').count()) === 0, 'Trades chip should not appear on orders API 500');

    assert.strictEqual(pageErrors.length, 0, `Unexpected page errors: ${pageErrors.join('; ')}`);
    console.log('ALL PLAYWRIGHT E2E CHECKS PASSED');
  } finally {
    await browser.close();
  }
}

run().catch((err) => {
  console.error('E2E FAILED:', err);
  process.exit(1);
});
