const { chromium } = require('playwright');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');

const BASE_URL = process.env.TEST_URL || 'http://stock-dashboard-kline-e2e:3000';
const OUT_DIR = process.env.OUT_DIR || '/work';

function makeIntradayCandles() {
  // Deterministic EST winter session: 2026-12-30 (PRE -> RTH -> POST)
  const times = [
    '2026-12-30 08:30:00',
    '2026-12-30 08:45:00',
    '2026-12-30 09:00:00',
    '2026-12-30 09:15:00',
    '2026-12-30 09:30:00',
    '2026-12-30 09:45:00',
    '2026-12-30 10:00:00',
    '2026-12-30 15:30:00',
    '2026-12-30 15:45:00',
    '2026-12-30 16:00:00',
    '2026-12-30 16:15:00',
    '2026-12-30 16:30:00',
    '2026-12-30 17:00:00',
  ];
  let price = 138.0;
  return times.map((t, i) => {
    const open = Number(price.toFixed(2));
    const close = Number((price + (i % 2 === 0 ? 0.65 : -0.35)).toFixed(2));
    const high = Number((Math.max(open, close) + 0.4).toFixed(2));
    const low = Number((Math.min(open, close) - 0.3).toFixed(2));
    price = close;
    return { time: t, time_str: t, open, high, low, close, volume: 120000 + i * 15000 };
  });
}

function makeDailyCandles() {
  const days = ['2026-12-22', '2026-12-23', '2026-12-24', '2026-12-26', '2026-12-29', '2026-12-30'];
  let price = 132.0;
  return days.map((d, i) => {
    const open = Number(price.toFixed(2));
    const close = Number((price + (i % 2 === 0 ? 1.8 : -0.6)).toFixed(2));
    const high = Number((Math.max(open, close) + 1.1).toFixed(2));
    const low = Number((Math.min(open, close) - 0.9).toFixed(2));
    price = close;
    return { time: d, time_str: d, open, high, low, close, volume: 42000000 + i * 1200000 };
  });
}

async function run() {
  const browser = await chromium.launch({ headless: true });
  const context = await browser.newContext({ viewport: { width: 1440, height: 900 } });
  const page = await context.newPage();

  const consoleErrors = [];
  const klineIntervalsRequested = [];
  let activeMode = 'DAY';

  page.on('console', (msg) => {
    if (msg.type() === 'error') consoleErrors.push(msg.text());
  });
  page.on('pageerror', (err) => {
    consoleErrors.push(err.message);
  });

  const watchlistItem = {
    symbol: 'US.NVDA',
    name: 'NVIDIA Corporation',
    exchange: 'NASDAQ',
    lane: 'MOMENTUM',
    lane_score: 91.5,
    price: 140.5,
    change_pct: 4.07,
    adv_20: 48500000,
    rs_spy: 2.35,
    rvol_15m: 1.85,
    dist_52w_high: -3.2,
    setup_metrics: {
      dist_to_52w_high_pct: -3.2,
      atr_14_pct: 0.032,
      bb_width: 0.145,
    },
  };

  await page.route('**/api/**', async (route) => {
    const url = new URL(route.request().url());
    const p = url.pathname;

    if (p === '/api/status') {
      return route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify({
          user: 'e2e-tester',
          trading_mode: activeMode,
          bridge: { status: 'CONNECTED', opend_status: 'CONNECTED', trading_mode: activeMode },
          market_status: { session: 'AFTER_HOURS', label: 'After Hours' },
        }),
      });
    }
    if (p === '/api/screener/config') {
      return route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify({ trading_mode: activeMode, trading_enabled: true }),
      });
    }
    if (p === '/api/data') {
      return route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify({
          user: 'e2e-tester',
          trading_mode: activeMode,
          watchlist: {
            trading_mode: activeMode,
            market_status: 'OPEN',
            items: [watchlistItem],
          },
          funnel: { trading_mode: activeMode, stages: [] },
        }),
      });
    }
    if (p === '/api/portfolio') {
      return route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify({ positions: [], equity: 10000 }),
      });
    }
    if (p === '/api/market/company-info') {
      return route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify({
          symbol: 'US.NVDA',
          ticker: 'NVDA',
          profile: {
            name: 'NVIDIA Corporation',
            industry: 'Semiconductors',
            themes: ['ai', 'gpu'],
            exchange: 'NASDAQ',
            country: 'US',
            currency: 'USD',
            ipo_date: '1999-01-22',
            weburl: 'https://www.nvidia.com/',
            logo: '',
            market_cap_usd: 3450000000000,
            shares_outstanding: 24500000000,
          },
          snapshot: {
            last_price: 140.5,
            prev_close: 135.0,
            open: 136.0,
            high: 142.0,
            low: 135.5,
            change_pct: 4.07,
            volume: 50000000,
            turnover: 7000000000,
            pe_ratio: 52.3,
            pb_ratio: 41.2,
            dividend_ttm: 0.04,
            lot_size: 1,
            sec_status: 'NORMAL',
            high_52w: 152.0,
            low_52w: 75.0,
          },
          sources: {
            sector_cache: { status: 'HIT' },
            finnhub: { status: 'CACHE_HIT' },
            moomoo_snapshot: { status: 'OK' },
          },
        }),
      });
    }
    if (p === '/api/kline') {
      const interval = url.searchParams.get('interval') || 'day';
      const num = Number(url.searchParams.get('num') || '150');
      const acquireSub = url.searchParams.get('acquire_sub');
      klineIntervalsRequested.push({ mode: activeMode, interval, num, acquireSub });
      return route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify({
          status: 'HEALTHY',
          connected: true,
          opend_status: 'CONNECTED',
          symbol: 'US.NVDA',
          interval,
          candles: interval === 'day' ? makeDailyCandles() : makeIntradayCandles(),
        }),
      });
    }
    if (p === '/api/kline/release') {
      return route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ status: 'OK' }) });
    }
    if (p === '/api/agents/orders') {
      return route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ orders: [] }) });
    }
    return route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({}) });
  });

  // 1. Navigate to Watchlist in DAY mode
  await page.goto(`${BASE_URL}/#/watchlist`, { waitUntil: 'networkidle' });
  await page.waitForSelector('[data-testid="watchlist-info-US.NVDA"]', { timeout: 15000 });

  // 2. AC1: Open Company Info Drawer from Watchlist row
  await page.click('[data-testid="watchlist-info-US.NVDA"]');
  await page.waitForSelector('[data-testid="company-info-symbol"]', { timeout: 10000 });
  const symText = await page.textContent('[data-testid="company-info-symbol"]');
  assert.equal(symText.trim(), 'US.NVDA');
  const nameText = await page.textContent('[data-testid="company-info-name"]');
  assert.ok(nameText.includes('NVIDIA Corporation'), `Unexpected company name: ${nameText}`);
  const sourcesText = await page.textContent('[data-testid="company-info-sources"]');
  assert.ok(sourcesText.includes('Sector Cache: Live'), sourcesText);
  assert.ok(sourcesText.includes('Finnhub: Cached'), sourcesText);
  assert.ok(sourcesText.includes('Moomoo Snapshot: Live'), sourcesText);
  await page.waitForTimeout(450);
  await page.screenshot({ path: path.join(OUT_DIR, 'e2e_company_info_drawer.png') });

  // Scroll drawer to bottom to capture source badges & external links
  await page.locator('[data-testid="company-info-sources"]').scrollIntoViewIfNeeded();
  await page.waitForTimeout(200);
  await page.screenshot({ path: path.join(OUT_DIR, 'e2e_company_info_sources_scrolled.png') });

  // 2b. AC2: Verify partial/unavailable Finnhub + OpenD state shows honest "—" and degraded source badges
  await page.route('**/api/market/company-info*', async (route) => {
    return route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify({
        symbol: 'US.NVDA',
        ticker: 'NVDA',
        profile: {
          name: null,
          industry: 'Semiconductors',
          themes: [],
          exchange: null,
          country: null,
          currency: null,
          ipo_date: null,
          weburl: null,
          logo: null,
          market_cap_usd: null,
          shares_outstanding: null,
        },
        snapshot: {
          last_price: null,
          prev_close: null,
          open: null,
          high: null,
          low: null,
          change_pct: null,
          volume: null,
          turnover: null,
          pe_ratio: null,
          pb_ratio: null,
          dividend_ttm: null,
          lot_size: null,
          sec_status: null,
          stock_status: null,
          high_52w: null,
          low_52w: null,
        },
        sources: {
          sector_cache: { status: 'HIT' },
          finnhub: { status: 'UNCONFIGURED' },
          moomoo_snapshot: { status: 'DISCONNECTED', opend_status: 'IDLE' },
        },
      }),
    });
  });
  await page.click('[aria-label="Refresh company info"]');
  await page.waitForFunction(() => {
    const el = document.querySelector('[data-testid="company-info-sources"]');
    return el && el.textContent.includes('Finnhub: No Key') && el.textContent.includes('Moomoo Snapshot: Offline');
  }, { timeout: 10000 });
  await page.locator('[data-testid="company-info-sources"]').scrollIntoViewIfNeeded();
  await page.waitForTimeout(250);
  await page.screenshot({ path: path.join(OUT_DIR, 'e2e_company_info_partial_unavailable.png') });
  await page.unroute('**/api/market/company-info*');

  // 3. AC3 & AC4: Open K-Line from Company Info Drawer in DAY mode -> defaults to 15M with session shading/legend/badge
  await page.click('[data-testid="company-info-open-chart"]');
  await page.waitForSelector('[data-testid="kline-session-legend"]', { timeout: 10000 });
  const legendText = await page.textContent('[data-testid="kline-session-legend"]');
  assert.ok(legendText.includes('Pre-Market'), legendText);
  assert.ok(legendText.includes('Regular'), legendText);
  assert.ok(legendText.includes('After-Hours'), legendText);
  const legendIcons = await page.locator('[data-testid="kline-session-legend"] svg').count();
  assert.ok(legendIcons >= 3, `Expected at least 3 Sun/Moon SVG icons in legend, got ${legendIcons}`);

  const badgeText = await page.textContent('[data-testid="kline-session-badge"]');
  assert.equal(badgeText.trim(), 'POST');
  const badgeIconCount = await page.locator('[data-testid="kline-session-badge"] svg').count();
  assert.equal(badgeIconCount, 1, 'Expected Moon SVG icon in POST session badge');

  const dayReqs = klineIntervalsRequested.filter((r) => r.mode === 'DAY');
  assert.equal(dayReqs.length, 1, `Expected exactly 1 DAY request, got ${JSON.stringify(klineIntervalsRequested)}`);
  assert.equal(dayReqs[0].interval, '15m', `Expected DAY mode to fetch 15m, got ${JSON.stringify(klineIntervalsRequested)}`);

  await page.waitForTimeout(450);
  await page.screenshot({ path: path.join(OUT_DIR, 'e2e_kline_day_15m_sessions.png') });

  // 4. Open Company Info from K-Line header
  await page.click('[data-testid="kline-open-company-info"]');
  await page.waitForSelector('[data-testid="company-info-drawer"]', { timeout: 10000 });
  await page.click('[aria-label="Close company info"]');
  await page.click('[aria-label="Close panel"]');

  // 5. AC3: Switch to SWING mode WITHOUT page.reload() via header mode toggle -> open K-Line -> defaults to 1D with no stale 15m fetch
  activeMode = 'SWING';
  await page.route('**/api/trading-mode', async (route) => {
    return route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify({ status: 'OK', trading_mode: 'SWING' }),
    });
  });
  await page.click('text=MODE: DAY (INTRADAY)');
  await page.waitForSelector('text=MODE: SWING', { timeout: 10000 });
  await page.click('text=US.NVDA');
  await page.waitForSelector('#kline-chart-container canvas', { timeout: 10000 });

  const swingReqs = klineIntervalsRequested.filter((r) => r.mode === 'SWING');
  assert.equal(swingReqs.length, 1, `Expected exactly 1 SWING request (no stale 15m), got ${JSON.stringify(klineIntervalsRequested)}`);
  assert.equal(swingReqs[0].interval, 'day', `Expected SWING mode to fetch day, got ${JSON.stringify(klineIntervalsRequested)}`);
  const legendVisibleInDaily = await page.locator('[data-testid="kline-session-legend"]').count();
  assert.equal(legendVisibleInDaily, 0, 'Session legend should be hidden on 1D chart');

  await page.waitForTimeout(450);
  await page.screenshot({ path: path.join(OUT_DIR, 'e2e_kline_swing_1d.png') });
  await page.click('[aria-label="Close panel"]');

  // 6. AC1–AC3 (Scroll Load More): 150 initial candles -> drag left -> triggers num=350&acquire_sub=false
  const scrollReqs = [];
  await page.unroute('**/api/kline*');
  await page.route('**/api/kline*', async (route) => {
    const u = new URL(route.request().url());
    const num = Number(u.searchParams.get('num') || '150');
    const acquireSub = u.searchParams.get('acquire_sub');
    scrollReqs.push({ num, acquireSub });
    const count = num >= 350 ? 220 : 150;
    const baseMs = Date.parse('2026-12-30T15:00:00Z');
    const candles = Array.from({ length: count }, (_, idx) => {
      const ts = Math.floor((baseMs - (count - 1 - idx) * 900 * 1000) / 1000);
      const p = 135 + (idx % 10) * 0.25;
      return { time: ts, timestamp: ts, open: p, high: p + 0.5, low: p - 0.4, close: p + 0.15, volume: 100000 + idx * 100 };
    });
    return route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify({ status: 'HEALTHY', connected: true, opend_status: 'CONNECTED', symbol: 'US.NVDA', interval: 'day', candles }),
    });
  });

  await page.click('text=US.NVDA');
  await page.waitForSelector('#kline-chart-container canvas', { timeout: 10000 });
  await page.waitForTimeout(300);
  const canvasBox = await page.locator('#kline-chart-container canvas').first().boundingBox();
  assert.ok(canvasBox && canvasBox.width > 100, 'Canvas bounding box missing');
  // Drag chart right multiple times to scroll toward the left edge (from <= 10)
  for (let i = 0; i < 6; i += 1) {
    await page.mouse.move(canvasBox.x + 120, canvasBox.y + canvasBox.height / 2);
    await page.mouse.down();
    await page.mouse.move(canvasBox.x + canvasBox.width - 80, canvasBox.y + canvasBox.height / 2, { steps: 6 });
    await page.mouse.up();
    await page.waitForTimeout(180);
  }
  await page.waitForTimeout(400);
  const initialScrollReq = scrollReqs[0];
  assert.equal(initialScrollReq.num, 150, `Expected initial scroll load num=150, got ${JSON.stringify(scrollReqs)}`);
  const expandReq = scrollReqs.find((r) => r.num === 350 && r.acquireSub === 'false');
  assert.ok(expandReq, `Expected scroll-left to trigger num=350&acquire_sub=false, got ${JSON.stringify(scrollReqs)}`);
  const countLabel = await page.textContent('[data-testid="kline-candle-count-label"]');
  assert.ok(countLabel.includes('220'), `Expected candle count label to reflect 220 loaded bars, got ${countLabel}`);
  console.log('SCROLL_LOAD_REQS:', JSON.stringify(scrollReqs));

  // Verify no critical uncaught JS errors
  const realErrors = consoleErrors.filter((e) => !e.includes('favicon'));
  assert.equal(realErrors.length, 0, `Unexpected console/page errors: ${realErrors.join(' | ')}`);

  await browser.close();
  console.log('PASS: E2E test_company_info_and_kline_playwright.js (all assertions passed)');
  console.log('Requests:', JSON.stringify(klineIntervalsRequested));
}

run().catch((err) => {
  console.error('FAIL:', err);
  process.exit(1);
});
