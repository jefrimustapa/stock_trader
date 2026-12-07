const { chromium } = require('playwright');

const TARGET_URL = process.env.BETA_URL || 'http://hom547-stock-trader-beta:3000/#/agents';
const SCREENSHOT_PATH = process.env.SCREENSHOT_PATH || '/qa/hom547_agents_market_status_pill.png';
const VALID_LABELS = [
  'Pre-Market',
  'Regular',
  'After-Hours',
  'Overnight',
  'Closed',
  'Waiting Open',
  'Unavailable',
];

(async () => {
  const browser = await chromium.launch({ headless: true });
  const context = await browser.newContext({ viewport: { width: 1440, height: 900 } });
  const page = await context.newPage();

  const consoleErrors = [];
  const pageErrors = [];
  page.on('console', (msg) => {
    if (msg.type() === 'error') consoleErrors.push(msg.text());
  });
  page.on('pageerror', (err) => {
    pageErrors.push(err.message);
  });

  try {
    console.log('Navigating to:', TARGET_URL);
    await page.goto(TARGET_URL, { waitUntil: 'networkidle', timeout: 30000 });

    const chip = page.locator('#chip-moomoo-market-status');
    await chip.waitFor({ state: 'visible', timeout: 15000 });

    const initialText = (await chip.innerText()).trim();
    console.log('Initial market status pill text:', initialText);

    const hasValidLabel = VALID_LABELS.some((lbl) => initialText === `US Market: ${lbl}`);
    if (!hasValidLabel) {
      throw new Error(`Unexpected market status pill label: "${initialText}"`);
    }

    await page.screenshot({ path: SCREENSHOT_PATH, fullPage: true });
    console.log('Screenshot saved to:', SCREENSHOT_PATH);

    // Click manual Refresh and wait for /api/agents/activity response
    const [refreshRes] = await Promise.all([
      page.waitForResponse(
        (res) => res.url().includes('/api/agents/activity') && res.status() === 200,
        { timeout: 15000 }
      ),
      page.locator('#btn-refresh-agents').click(),
    ]);
    const refreshJson = await refreshRes.json();
    if (!refreshJson.market_status || !refreshJson.market_status.label) {
      throw new Error('Missing market_status in /api/agents/activity refresh response');
    }

    await chip.waitFor({ state: 'visible', timeout: 10000 });
    const refreshedText = (await chip.innerText()).trim();
    console.log('Refreshed market status pill text:', refreshedText);
    if (!VALID_LABELS.some((lbl) => refreshedText === `US Market: ${lbl}`)) {
      throw new Error(`Unexpected refreshed market status pill label: "${refreshedText}"`);
    }

    if (pageErrors.length > 0) {
      throw new Error(`Page errors detected: ${pageErrors.join(' | ')}`);
    }
    if (consoleErrors.length > 0) {
      console.warn('Console errors (non-fatal if external):', consoleErrors);
    }

    console.log('HOM-547 Playwright E2E PASSED');
  } finally {
    await browser.close();
  }
})();
