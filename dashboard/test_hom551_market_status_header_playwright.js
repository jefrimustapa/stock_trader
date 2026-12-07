const { chromium } = require('playwright');

const BASE_URL = process.env.BETA_URL || 'http://hom-551-stock-trader-beta:3000';
const VALID_LABELS = [
  'Pre-Market',
  'Regular',
  'After-Hours',
  'Overnight',
  'Closed',
  'Waiting Open',
  'Unavailable',
];

async function verifyHeaderPill(page, routeHash, isMobile = false) {
  const targetUrl = `${BASE_URL}/#/${routeHash}`;
  console.log(`Navigating to (${isMobile ? 'mobile' : 'desktop'}): ${targetUrl}`);

  const [statusRes] = await Promise.all([
    page.waitForResponse(
      (res) => res.url().includes('/api/status') && res.status() === 200,
      { timeout: 15000 }
    ),
    page.goto(targetUrl, { waitUntil: 'networkidle', timeout: 30000 }),
  ]);

  const statusJson = await statusRes.json();
  if (!statusJson.market_status || !statusJson.market_status.label) {
    throw new Error(`Missing market_status.label in /api/status on #/${routeHash}`);
  }

  const allChips = page.locator('#chip-moomoo-market-status');
  const count = await allChips.count();
  if (count !== 1) {
    throw new Error(`Expected exactly 1 #chip-moomoo-market-status on #/${routeHash}, found ${count}`);
  }

  const headerChip = page.locator('#chip-moomoo-market-status');
  await headerChip.waitFor({ state: 'visible', timeout: 15000 });

  const tradingModeChip = page.locator('#chip-trading-mode');
  await tradingModeChip.waitFor({ state: 'visible', timeout: 15000 });

  const text = (await headerChip.innerText()).trim();
  console.log(`Header pill text on #/${routeHash} (${isMobile ? 'mobile' : 'desktop'}): "${text}"`);
  const prefix = isMobile ? 'US: ' : 'US Market: ';
  if (!VALID_LABELS.some((lbl) => text === `${prefix}${lbl}`)) {
    throw new Error(`Unexpected pill label "${text}" (expected prefix "${prefix}")`);
  }

  const modeBox = await tradingModeChip.boundingBox();
  const marketBox = await headerChip.boundingBox();
  if (!modeBox || !marketBox) {
    throw new Error('Could not compute bounding boxes for header chips');
  }
  if (marketBox.y > 80) {
    throw new Error(`Expected #chip-moomoo-market-status in top header (y=${marketBox.y} > 80)`);
  }
  if (marketBox.x <= modeBox.x) {
    throw new Error(`Expected #chip-moomoo-market-status (x=${marketBox.x}) to be right of #chip-trading-mode (x=${modeBox.x})`);
  }
  if (Math.abs(marketBox.y - modeBox.y) > 10) {
    throw new Error(`Expected #chip-moomoo-market-status (y=${marketBox.y}) on same row as #chip-trading-mode (y=${modeBox.y})`);
  }
}

(async () => {
  const browser = await chromium.launch({ headless: true });

  // 1. Desktop (1440x900)
  const desktopCtx = await browser.newContext({ viewport: { width: 1440, height: 900 } });
  const desktopPage = await desktopCtx.newPage();
  const consoleErrors = [];
  const pageErrors = [];
  desktopPage.on('console', (msg) => {
    if (msg.type() === 'error') consoleErrors.push(msg.text());
  });
  desktopPage.on('pageerror', (err) => pageErrors.push(err.message));

  try {
    await verifyHeaderPill(desktopPage, 'overview', false);
    await desktopPage.screenshot({ path: '/qa/hom551_overview_header.png', fullPage: false });

    await verifyHeaderPill(desktopPage, 'agents', false);
    await desktopPage.screenshot({ path: '/qa/hom551_agents_header.png', fullPage: false });

    // 2. Mobile (375x812)
    const mobileCtx = await browser.newContext({ viewport: { width: 375, height: 812 } });
    const mobilePage = await mobileCtx.newPage();
    mobilePage.on('console', (msg) => {
      if (msg.type() === 'error') consoleErrors.push(msg.text());
    });
    mobilePage.on('pageerror', (err) => pageErrors.push(err.message));

    await verifyHeaderPill(mobilePage, 'agents', true);
    await mobilePage.screenshot({ path: '/qa/hom551_mobile_header.png', fullPage: false });
    await mobileCtx.close();

    if (pageErrors.length > 0) {
      throw new Error(`Page errors detected: ${pageErrors.join(' | ')}`);
    }
    if (consoleErrors.length > 0) {
      throw new Error(`Console errors detected: ${consoleErrors.join(' | ')}`);
    }

    console.log('HOM-551 Playwright E2E PASSED');
  } finally {
    await desktopCtx.close();
    await browser.close();
  }
})();
