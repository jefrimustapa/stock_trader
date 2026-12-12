const { chromium } = require('playwright');
const assert = require('assert');

const TARGET_URL = process.env.TARGET_URL || 'https://hom714-stock-trader-beta.julietmike.net';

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

  console.log('1. Opening beta URL:', TARGET_URL);
  await page.goto(TARGET_URL, { waitUntil: 'networkidle', timeout: 30000 });
  await page.waitForSelector('#btn-theme-toggle', { timeout: 15000 });

  // Verify default Dark Mode
  const darkCheck = await page.evaluate(() => {
    const html = document.documentElement;
    const bodyBg = getComputedStyle(document.body).backgroundColor;
    const bodyColor = getComputedStyle(document.body).color;
    const activeNav = document.getElementById('nav-item-overview');
    const activeNavBg = activeNav ? getComputedStyle(activeNav).backgroundColor : null;
    const activeNavColor = activeNav ? getComputedStyle(activeNav).color : null;
    const h6 = document.querySelector('.MuiTypography-h6');
    const tabular = h6 ? getComputedStyle(h6).fontVariantNumeric : null;
    return {
      hasDarkClass: html.classList.contains('dark'),
      bodyBg,
      bodyColor,
      activeNavBg,
      activeNavColor,
      tabular,
    };
  });
  console.log('Dark mode check:', darkCheck);
  assert.strictEqual(darkCheck.hasDarkClass, true, '<html> must have .dark class by default');
  assert.strictEqual(darkCheck.bodyBg, 'rgb(18, 19, 22)', 'Dark body bg must be #121316');
  assert.strictEqual(darkCheck.bodyColor, 'rgb(243, 244, 246)', 'Dark body text must be #F3F4F6');
  assert.strictEqual(darkCheck.activeNavColor, 'rgb(255, 107, 0)', 'Active nav color must be #FF6B00');
  assert.ok(darkCheck.tabular && darkCheck.tabular.includes('tabular-nums'), 'Typography must use tabular-nums');

  await page.screenshot({ path: '/qa/hom714_dark_overview.png', fullPage: false });

  // Toggle to Light Mode
  console.log('2. Clicking #btn-theme-toggle to switch to Light Mode...');
  await page.click('#btn-theme-toggle');
  await page.waitForTimeout(400);

  const lightCheck = await page.evaluate(() => {
    const html = document.documentElement;
    const stored = localStorage.getItem('stock_trader_theme_mode');
    const bodyBg = getComputedStyle(document.body).backgroundColor;
    const bodyColor = getComputedStyle(document.body).color;
    const card = document.querySelector('.MuiCard-root');
    const cardBg = card ? getComputedStyle(card).backgroundColor : null;
    return {
      hasLightClass: html.classList.contains('light'),
      hasDarkClass: html.classList.contains('dark'),
      stored,
      bodyBg,
      bodyColor,
      cardBg,
    };
  });
  console.log('Light mode check:', lightCheck);
  assert.strictEqual(lightCheck.hasLightClass, true, '<html> must have .light class');
  assert.strictEqual(lightCheck.hasDarkClass, false, '<html> must not have .dark class');
  assert.strictEqual(lightCheck.stored, 'light', 'localStorage must persist light');
  assert.strictEqual(lightCheck.bodyBg, 'rgb(244, 245, 247)', 'Light body bg must be #F4F5F7');
  assert.strictEqual(lightCheck.bodyColor, 'rgb(17, 24, 39)', 'Light body text must be #111827');
  assert.strictEqual(lightCheck.cardBg, 'rgb(255, 255, 255)', 'Light card bg must be #FFFFFF');

  await page.screenshot({ path: '/qa/hom714_light_overview.png', fullPage: false });

  // Navigate across routes in Light mode
  for (const navId of ['portfolio', 'analytics', 'l0', 'agents', 'quota', 'settings', 'logs', 'docs']) {
    await page.click(`#nav-item-${navId}`);
    await page.waitForTimeout(500);
    if (navId === 'logs') {
      const termBg = await page.evaluate(() => {
        const el = document.querySelector('[data-testid="terminal-console-body"]');
        return el ? getComputedStyle(el).backgroundColor : null;
      });
      console.log('Logs terminal bg in Light mode:', termBg);
      assert.strictEqual(termBg, 'rgb(17, 19, 24)', 'Light mode terminal bg must be #111318');
      await page.screenshot({ path: '/qa/hom714_light_logs.png', fullPage: false });
    }
  }

  // Reload and verify persistence
  console.log('3. Reloading page to verify localStorage persistence...');
  await page.reload({ waitUntil: 'networkidle', timeout: 30000 });
  await page.waitForSelector('#btn-theme-toggle', { timeout: 15000 });
  const persistCheck = await page.evaluate(() => ({
    hasLightClass: document.documentElement.classList.contains('light'),
    bodyBg: getComputedStyle(document.body).backgroundColor,
    stored: localStorage.getItem('stock_trader_theme_mode'),
  }));
  console.log('Persistence check after reload:', persistCheck);
  assert.strictEqual(persistCheck.hasLightClass, true, 'Light class must persist after reload');
  assert.strictEqual(persistCheck.bodyBg, 'rgb(244, 245, 247)', 'Light bg must persist after reload');
  assert.strictEqual(persistCheck.stored, 'light');

  // Mobile viewport check
  console.log('4. Checking mobile viewport...');
  await page.setViewportSize({ width: 390, height: 844 });
  await page.waitForTimeout(300);
  await page.screenshot({ path: '/qa/hom714_mobile_light.png', fullPage: false });

  assert.strictEqual(pageErrors.length, 0, `Uncaught page errors: ${pageErrors.join('; ')}`);
  console.log('ALL PLAYWRIGHT E2E CHECKS PASSED! Console errors:', consoleErrors.length);

  await browser.close();
})();
