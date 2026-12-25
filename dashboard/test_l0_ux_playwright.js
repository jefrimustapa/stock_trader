/* eslint-disable no-console */
/**
 * Playwright E2E test for L0 Screening & Watchlist UX Overhaul.
 * Runs against a Vite preview/static server of the built bundle.
 */
const assert = require('assert');
const { chromium } = require('playwright');

const TARGET_URL = process.env.L0_TEST_URL || 'http://127.0.0.1:4173/#/l0';
const SHOT_DIR = process.env.L0_SHOT_DIR || '/tmp';

const MOCK_CONFIG = {
  trading_enabled: true,
  pause_buying: false,
  trading_mode: 'SWING',
  scan_interval_seconds: 180,
  min_price: 10,
  min_market_cap: 500000000,
  min_volume: 500000,
  max_candidates_per_lane: 8,
  min_rvol: 1.3,
};

const MOCK_DATA = {
  timestamp: new Date(Date.now() - 45000).toISOString(),
  user: 'jefri',
  trading_mode: 'SWING',
  screenerConfig: MOCK_CONFIG,
  watchlist: {
    generated_at: new Date(Date.now() - 45000).toISOString(),
    data_as_of: new Date(Date.now() - 45000).toISOString(),
    market_status: 'PRE_POST',
    is_live: true,
    trading_mode: 'SWING',
    source: 'OPEND_UNAVAILABLE',
    warning: 'OpenD session is reconnecting. Showing last known snapshot.',
    quota_status: {
      kline_30d_used: 42,
      kline_30d_remaining: 58,
      realtime_subscribed: 14,
      realtime_remaining: 86,
    },
    funnel: {
      trading_mode: 'SWING',
      cloud_raw_returned: 420,
      cloud_max_results: 500,
      max_candidates_per_lane: 8,
      min_price: 10,
      min_market_cap: 500000000,
      min_volume: 500000,
      min_rvol: 1.3,
      cloud_skipped_incomplete: 9,
      otc_filtered_count: 18,
      stage0_quality_passed: 120,
      lane_momentum_candidates: 15,
      lane_setup_candidates: 22,
      kline_analyzed_count: 16,
      final_watchlist_count: 3,
      dropped_reasons: [
        { symbol: 'US.PENN', stage: 'STAGE_0', reason: 'Price below threshold', actual_value: 8.5, threshold: 10 },
        { symbol: 'US.LOWV', stage: 'STAGE_3', reason: 'RVOL below minimum', actual_value: 0.85, threshold: 1.3 },
      ],
    },
    watchlist: [
      {
        symbol: 'US.NVDA',
        name: 'NVIDIA Corporation',
        price: 142.5,
        change_pct: 3.45,
        adv_20: 48200000,
        rs_spy: 1.48,
        rvol_15m: 2.35,
        lane: 'MOMENTUM',
        lane_score: 91.2,
        exchange: 'US_NASDAQ',
        trading_mode: 'SWING',
        setup_metrics: { dist_to_52w_high_pct: 1.8, bb_width: 0.082, atr_14_pct: 0.031, dry_volume_ratio: 1.4 },
      },
      {
        symbol: 'US.MSFT',
        name: 'Microsoft Corporation',
        price: 428.1,
        change_pct: 0.65,
        adv_20: 5000,
        rs_spy: 1.12,
        rvol_15m: 0.82,
        lane: 'SETUP',
        lane_score: 79.4,
        exchange: 'US_NASDAQ',
        interest_zone: 'OB 420-425',
        trading_mode: 'SWING',
        setup_metrics: { dist_to_52w_high_pct: 3.2, bb_width: 0.045, atr_14_pct: 0.018, dry_volume_ratio: 0.65 },
      },
      {
        symbol: 'US.JPM',
        name: 'JPMorgan Chase & Co.',
        price: 215.3,
        change_pct: -0.92,
        adv_20: 9100000,
        rs_spy: -0.94,
        rvol_15m: 1.1,
        lane: 'SETUP',
        lane_score: 72.0,
        exchange: 'US_NYSE',
        interest_zone: 'FVG 210-214',
        trading_mode: 'SWING',
        setup_metrics: { dist_to_52w_high_pct: 25.0, bb_width: 0.052, atr_14_pct: 0.021, dry_volume_ratio: 0.78 },
      },
    ],
  },
};

function setupRoutes(page) {
  return page.route('**/api/**', async (route) => {
    const url = route.request().url();
    if (url.includes('/api/screener/config')) {
      return route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ config: MOCK_CONFIG }) });
    }
    if (url.includes('/api/status')) {
      return route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify({
          user: 'jefri',
          authenticated: true,
          opend_status: 'CONNECTED',
          market_status: { category: 'extended', label: 'Pre/Post', raw_state: 'PRE_MARKET' },
        }),
      });
    }
    if (url.includes('/api/data')) {
      return route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(MOCK_DATA) });
    }
    return route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({}) });
  });
}

(async () => {
  const browser = await chromium.launch({ headless: true });
  const errors = [];

  try {
    const context = await browser.newContext({ viewport: { width: 1440, height: 900 } });
    const page = await context.newPage();
    page.on('console', (msg) => {
      if (msg.type() === 'error') errors.push(`console.error: ${msg.text()}`);
    });
    page.on('pageerror', (err) => errors.push(`pageerror: ${err.message}`));

    await setupRoutes(page);
    await page.goto(TARGET_URL, { waitUntil: 'networkidle', timeout: 30000 });
    await page.waitForSelector('#page-l0', { timeout: 15000 });

    // Legacy IDs & uniqueness
    assert.strictEqual(await page.locator('#page-l0').count(), 1, 'Expected #page-l0');
    assert.strictEqual(await page.locator('#card-watchlist-countdown').count(), 1, 'Expected #card-watchlist-countdown');
    assert.strictEqual(await page.locator('#text-watchlist-countdown').count(), 1, 'Expected #text-watchlist-countdown');
    assert.strictEqual(await page.locator('#funnel-stage2-desc').count(), 1, 'Expected unique #funnel-stage2-desc');
    assert.strictEqual(await page.locator('#input-search-watchlist').count(), 1, 'Expected #input-search-watchlist');

    // First direct child .MuiBox-root is compact header (test_hom305_playwright.js:296)
    const headerText = await page.locator('#page-l0 > .MuiBox-root').first().innerText();
    assert.ok(headerText.includes('L0: Stock Screening'), 'Header should be first direct .MuiBox-root child');

    // Redundant market status / LIVE badges removed from L0 header (shown in global topbar)
    assert.strictEqual(await page.locator('[data-testid="l0-market-status-badge"]').count(), 0, 'Redundant PRE_POST badge should be removed');
    assert.ok(!headerText.includes('PRE_POST'), `Header should not repeat PRE_POST: ${headerText}`);

    // Warning banner visible
    const warnVisible = await page.locator('#alert-l0-warning').isVisible();
    assert.ok(warnVisible, 'Warning alert banner must be visible on OPEND_UNAVAILABLE');

    // Quota chips visible
    const klineQuotaText = await page.locator('[data-testid="l0-kline-quota-chip"]').innerText();
    const rtQuotaText = await page.locator('[data-testid="l0-realtime-quota-chip"]').innerText();
    assert.ok(klineQuotaText.includes('42/100'), `Unexpected K-line quota text: ${klineQuotaText}`);
    assert.ok(rtQuotaText.includes('14/100'), `Unexpected Realtime quota text: ${rtQuotaText}`);

    // ADV 20 header & formatAdv regression
    const watchlistText = await page.locator('#watchlist').innerText();
    assert.ok(watchlistText.includes('ADV 20') && !watchlistText.includes('ADV 20 (M)'), 'Header must be ADV 20 (not ADV 20 (M))');
    assert.ok(watchlistText.includes('5.0K'), 'Expected 5.0K for adv_20=5000');
    assert.ok(!watchlistText.includes('5000.0M'), 'Must not display 5000.0M');
    assert.ok(watchlistText.includes('OB 420-425'), 'Expected interest_zone chip OB 420-425');

    // Stage 3 split visible in compact funnel
    const funnelText = await page.locator('#funnel').innerText();
    assert.ok(funnelText.includes('Mom: 15 | Set: 22'), `Expected Stage 3 split, got: ${funnelText}`);

    // Desktop screenshot (dark mode default)
    await page.screenshot({ path: `${SHOT_DIR}/l0-desktop-watchlist.png`, fullPage: true });

    // Click KPI card Momentum -> filters to 1 row
    await page.click('[data-testid="kpi-card-momentum"]');
    await page.waitForTimeout(200);
    assert.strictEqual(await page.locator('#watchlist tbody tr').count(), 1, 'Momentum KPI click should show 1 row');

    // Click KPI card Total -> restores 3 rows
    await page.click('[data-testid="kpi-card-total"]');
    await page.waitForTimeout(200);
    assert.strictEqual(await page.locator('#watchlist tbody tr').count(), 3, 'Total KPI click should show 3 rows');

    // Sort by Price desc -> MSFT first
    await page.click('[data-testid="sort-price"]');
    await page.waitForTimeout(150);
    const firstRowPriceDesc = await page.locator('#watchlist tbody tr').first().innerText();
    assert.ok(firstRowPriceDesc.includes('US.MSFT'), `Expected US.MSFT first on price desc, got: ${firstRowPriceDesc}`);

    // Search non-existent -> Clear Filters button restores rows
    await page.fill('#input-search-watchlist', 'ZZZZZZ');
    await page.waitForTimeout(150);
    assert.ok(await page.locator('#btn-clear-watchlist-filters').isVisible(), 'Clear Filters button must appear');
    await page.click('#btn-clear-watchlist-filters');
    await page.waitForTimeout(150);
    assert.strictEqual(await page.locator('#watchlist tbody tr').count(), 3, 'Clear Filters should restore 3 rows');

    // Switch to Funnel & Criteria tab
    await page.click('[data-testid="l0-tab-funnel"]');
    await page.waitForSelector('#funnel-stage2-desc', { timeout: 5000 });
    assert.strictEqual(await page.locator('#funnel-stage2-desc').count(), 1, 'Funnel tab must keep unique #funnel-stage2-desc');
    await page.screenshot({ path: `${SHOT_DIR}/l0-desktop-funnel.png`, fullPage: true });

    // Switch to Dropped / Audit tab
    await page.click('[data-testid="l0-tab-audit"]');
    await page.waitForSelector('#l0-audit-panel', { timeout: 5000 });
    const auditText = await page.locator('#l0-audit-panel').innerText();
    assert.ok(auditText.includes('US.PENN') && auditText.includes('US.LOWV'), 'Audit tab must show dropped tickers');
    await page.screenshot({ path: `${SHOT_DIR}/l0-desktop-audit.png`, fullPage: true });

    // Switch back to Watchlist & verify dist52w color semantics + no desktop overflow
    await page.click('[data-testid="l0-tab-watchlist"]');
    await page.waitForTimeout(150);
    // Verify dist_to_52w_high_pct color semantics (1.8% is green, 25.0% is NOT green)
    const nvdaDistColor = await page.locator('[data-testid="dist52w-US.NVDA"]').evaluate((el) => getComputedStyle(el).color);
    const jpmDistColor = await page.locator('[data-testid="dist52w-US.JPM"]').evaluate((el) => getComputedStyle(el).color);
    assert.notStrictEqual(nvdaDistColor, jpmDistColor, '1.8% near-high and 25.0% far-from-high must have distinct colors');
    // Verify rs_spy > 0.0 semantics (positive rs_spy is green, <= 0.0 is neutral)
    const msftRsColor = await page.locator('[data-testid="rs-spy-US.MSFT"]').evaluate((el) => getComputedStyle(el).color);
    assert.strictEqual(msftRsColor, nvdaDistColor, 'rs_spy > 0.0 (1.12) must use success green color');

    // Verify KPI click from non-watchlist tab selects that lane without toggling off
    await page.click('[data-testid="kpi-card-momentum"]');
    await page.waitForTimeout(100);
    await page.click('[data-testid="l0-tab-funnel"]');
    await page.waitForTimeout(100);
    await page.click('[data-testid="kpi-card-momentum"]');
    await page.waitForTimeout(150);
    assert.strictEqual(await page.locator('#watchlist tbody tr').count(), 1, 'Clicking active Momentum KPI from Funnel tab must keep Momentum filter (1 row)');
    await page.click('[data-testid="kpi-card-total"]');
    await page.waitForTimeout(100);
    const desktopOverflow = await page.evaluate(() => document.documentElement.scrollWidth > document.documentElement.clientWidth);
    assert.strictEqual(desktopOverflow, false, 'Desktop must have zero horizontal overflow');

    // Test light theme toggle + zero overflow
    const lightCtx = await browser.newContext({ viewport: { width: 1440, height: 900 } });
    const lightPage = await lightCtx.newPage();
    lightPage.on('pageerror', (err) => errors.push(`light pageerror: ${err.message}`));
    await lightPage.addInitScript(() => {
      try { window.localStorage.setItem('themeMode', 'light'); } catch {}
    });
    await setupRoutes(lightPage);
    await lightPage.goto(TARGET_URL, { waitUntil: 'networkidle', timeout: 30000 });
    await lightPage.waitForSelector('#page-l0', { timeout: 15000 });
    const lightOverflow = await lightPage.evaluate(() => document.documentElement.scrollWidth > document.documentElement.clientWidth);
    assert.strictEqual(lightOverflow, false, 'Light theme desktop must have zero horizontal overflow');
    await lightPage.screenshot({ path: `${SHOT_DIR}/l0-desktop-light.png`, fullPage: true });

    // Verify DAY mode scan_interval_seconds (180s) overrides default 300s countdown
    const dayCtx = await browser.newContext({ viewport: { width: 1440, height: 900 } });
    const dayPage = await dayCtx.newPage();
    dayPage.on('pageerror', (err) => errors.push(`day pageerror: ${err.message}`));
    const dayConfig = { ...MOCK_CONFIG, trading_mode: 'DAY', scan_interval_seconds: 180 };
    const dayData = {
      ...MOCK_DATA,
      trading_mode: 'DAY',
      screenerConfig: dayConfig,
      watchlist: { ...MOCK_DATA.watchlist, trading_mode: 'DAY', funnel: { ...MOCK_DATA.watchlist.funnel, trading_mode: 'DAY' } },
    };
    await dayPage.route('**/api/**', async (route) => {
      const url = route.request().url();
      if (url.includes('/api/screener/config')) return route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ config: dayConfig }) });
      if (url.includes('/api/status')) return route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ user: 'jefri', authenticated: true, opend_status: 'CONNECTED' }) });
      if (url.includes('/api/data')) return route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(dayData) });
      return route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({}) });
    });
    await dayPage.goto(TARGET_URL, { waitUntil: 'networkidle', timeout: 30000 });
    await dayPage.waitForSelector('#text-watchlist-countdown', { timeout: 15000 });
    const countdownText = await dayPage.locator('#text-watchlist-countdown').innerText();
    const secMatch = countdownText.match(/\((\d+)s\)/);
    assert.ok(secMatch && Number(secMatch[1]) > 0 && Number(secMatch[1]) <= 180, `Expected countdown <= 180s (override), got: ${countdownText}`);

    // Mobile viewport check
    const mCtx = await browser.newContext({ viewport: { width: 390, height: 844 } });
    const mPage = await mCtx.newPage();
    mPage.on('pageerror', (err) => errors.push(`mobile pageerror: ${err.message}`));
    await setupRoutes(mPage);
    await mPage.goto(TARGET_URL, { waitUntil: 'networkidle', timeout: 30000 });
    await mPage.waitForSelector('#page-l0', { timeout: 15000 });
    const mobileOverflow = await mPage.evaluate(() => document.documentElement.scrollWidth > document.documentElement.clientWidth);
    assert.strictEqual(mobileOverflow, false, 'Mobile page root must have zero horizontal overflow');
    await mPage.screenshot({ path: `${SHOT_DIR}/l0-mobile-watchlist.png`, fullPage: true });

    assert.strictEqual(errors.length, 0, `Unexpected browser errors:\n${errors.join('\n')}`);
    console.log('PASS: All L0 UX Playwright E2E checks passed!');
  } finally {
    await browser.close();
  }
})();
