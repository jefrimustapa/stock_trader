import { chromium } from 'playwright';
import assert from 'node:assert';

const TARGET_URL = process.env.E2E_URL || 'https://hom528-stock-trader-beta.julietmike.net/#/portfolio';

(async () => {
  console.log('[E2E] Starting HOM-528 Playwright test against:', TARGET_URL);
  const browser = await chromium.launch({ headless: true });

  try {
    // Scenario 1: 302 Redirect to Authentik SSO (produces opaqueredirect with redirect: 'manual')
    const context = await browser.newContext({ viewport: { width: 1280, height: 800 } });
    const page = await context.newPage();

    await page.goto(TARGET_URL, { waitUntil: 'networkidle', timeout: 30000 });
    await page.waitForSelector('button:has-text("Refresh")', { timeout: 15000 });

    await page.route('**/api/portfolio**', async (route) => {
      await route.fulfill({
        status: 302,
        headers: {
          Location: 'https://auth.julietmike.net/application/o/authorize/?client_id=test',
        },
        body: '',
      });
    });

    await page.click('button:has-text("Refresh")');

    const warningBanner = page.locator('text=Your SSO session has expired. Please reload to sign in again.');
    await warningBanner.waitFor({ state: 'visible', timeout: 10000 });

    const reloadBtn = page.locator('button:has-text("Sign in / Reload")');
    assert.strictEqual(await reloadBtn.isVisible(), true, 'Sign in / Reload button must be visible');

    const bodyText = await page.innerText('body');
    assert.strictEqual(
      bodyText.includes('Failed to fetch'),
      false,
      'Page must NOT show raw "Failed to fetch" error'
    );

    await page.screenshot({ path: '/qa/hom528_session_expired_302.png', fullPage: true });
    console.log('[E2E] Scenario 1 (302 opaqueredirect) PASSED');
    await context.close();

    // Scenario 2: HTTP 401 Unauthorized
    const context2 = await browser.newContext({ viewport: { width: 1280, height: 800 } });
    const page2 = await context2.newPage();

    await page2.goto(TARGET_URL, { waitUntil: 'networkidle', timeout: 30000 });
    await page2.waitForSelector('button:has-text("Refresh")', { timeout: 15000 });

    await page2.route('**/api/portfolio**', async (route) => {
      await route.fulfill({
        status: 401,
        contentType: 'application/json',
        body: JSON.stringify({ error: 'Unauthorized' }),
      });
    });

    await page2.click('button:has-text("Refresh")');
    await page2.locator('text=Your SSO session has expired. Please reload to sign in again.').waitFor({
      state: 'visible',
      timeout: 10000,
    });

    const bodyText2 = await page2.innerText('body');
    assert.strictEqual(
      bodyText2.includes('Failed to fetch'),
      false,
      'Page must NOT show raw "Failed to fetch" error on 401'
    );

    console.log('[E2E] Scenario 2 (401 Unauthorized) PASSED');
    await context2.close();
  } finally {
    await browser.close();
  }

  console.log('[E2E] All HOM-528 Playwright E2E scenarios PASSED.');
})().catch((err) => {
  console.error('[E2E FAIL]', err);
  process.exit(1);
});
