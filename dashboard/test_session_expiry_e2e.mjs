import { chromium } from 'playwright';
import assert from 'node:assert';

const TARGET_BASE = process.env.E2E_URL || 'https://hom534-stock-trader-beta.julietmike.net';

(async () => {
  console.log('[E2E] Starting HOM-534 Playwright test against:', TARGET_BASE);
  const browser = await chromium.launch({ headless: true });

  try {
    // Scenario 1: Expired proxy cookie -> Tier 1 silent iframe refresh -> automatic retry -> zero banners on /#/agents
    {
      const context = await browser.newContext({ viewport: { width: 1280, height: 800 }, ignoreHTTPSErrors: true });
      const page = await context.newPage();

      let proxyCookieValid = true;
      let activityCallCount = 0;
      let outpostCalls = 0;

      await page.route('**/outpost.goauthentik.io/start**', async (route) => {
        outpostCalls += 1;
        proxyCookieValid = true;
        await route.fulfill({
          status: 200,
          contentType: 'text/html',
          body: '<html><body>OK</body></html>',
        });
      });

      await page.route('**/api/status**', async (route) => {
        if (!proxyCookieValid) {
          await route.fulfill({
            status: 302,
            headers: { Location: 'https://auth.julietmike.net/application/o/authorize/?client_id=test' },
            body: '',
          });
          return;
        }
        await route.continue();
      });

      await page.route('**/api/agents/activity**', async (route) => {
        activityCallCount += 1;
        if (activityCallCount === 1) {
          proxyCookieValid = false;
          await route.fulfill({
            status: 302,
            headers: { Location: 'https://auth.julietmike.net/application/o/authorize/?client_id=test' },
            body: '',
          });
          return;
        }
        await route.fulfill({
          status: 200,
          contentType: 'application/json',
          body: JSON.stringify({
            deliberations: [],
            summary: { total_cycles: 0 },
          }),
        });
      });

      await page.goto(`${TARGET_BASE}/#/agents`, { waitUntil: 'networkidle', timeout: 30000 });
      await page.waitForTimeout(1500);

      assert.ok(outpostCalls >= 1, `Expected silent iframe refresh to hit outpost, got ${outpostCalls}`);
      assert.ok(activityCallCount >= 2, `Expected /api/agents/activity to be retried automatically, got ${activityCallCount}`);

      const yellowBanner = page.locator('text=Your SSO session has expired. Please reload to sign in again.');
      assert.strictEqual(await yellowBanner.count(), 0, 'Yellow SSO expired banner must NOT appear when silent refresh succeeds');

      const redError = page.locator('text=Failed to load agent activity from Bridge');
      assert.strictEqual(await redError.count(), 0, 'Red Bridge error must NOT appear when silent refresh succeeds');

      await page.screenshot({ path: '/qa/hom534_silent_refresh_ok.png', fullPage: true });
      console.log('[E2E] Scenario 1 (Silent Refresh + Retry on /#/agents) PASSED');
      await context.close();
    }

    // Scenario 2: Primary SSO expired + loop guard active -> yellow banner shown, polling stopped, no raw Bridge error
    {
      const context = await browser.newContext({ viewport: { width: 1280, height: 800 }, ignoreHTTPSErrors: true });
      const page = await context.newPage();

      await page.addInitScript(() => {
        sessionStorage.setItem('ak_auto_refresh_ts', String(Date.now()));
      });

      await page.route('**/outpost.goauthentik.io/start**', async (route) => {
        await route.fulfill({
          status: 302,
          headers: { Location: 'https://auth.julietmike.net/application/o/authorize/?client_id=test' },
          body: '',
        });
      });

      await page.route('**/api/agents/activity**', async (route) => {
        await route.fulfill({
          status: 401,
          contentType: 'application/json',
          body: JSON.stringify({ error: 'Unauthorized' }),
        });
      });

      await page.goto(`${TARGET_BASE}/#/agents`, { waitUntil: 'networkidle', timeout: 30000 });

      const warningBanner = page.locator('text=Your SSO session has expired. Please reload to sign in again.');
      await warningBanner.waitFor({ state: 'visible', timeout: 10000 });

      const reloadBtn = page.locator('button:has-text("Sign in / Reload")');
      assert.strictEqual(await reloadBtn.isVisible(), true, 'Sign in / Reload button must be visible');

      const bodyText = await page.innerText('body');
      assert.strictEqual(
        bodyText.includes('Failed to load agent activity from Bridge'),
        false,
        'AgentsPage must NOT flash raw Bridge error when SSO session is expired'
      );
      assert.strictEqual(
        bodyText.includes('Failed to fetch'),
        false,
        'Page must NOT show raw "Failed to fetch" error'
      );

      await page.screenshot({ path: '/qa/hom534_sso_expired_banner.png', fullPage: true });
      console.log('[E2E] Scenario 2 (Primary SSO Expired -> Yellow Banner, No Red Error) PASSED');
      await context.close();
    }
  } finally {
    await browser.close();
  }

  console.log('[E2E] All HOM-534 Playwright E2E scenarios PASSED.');
})().catch((err) => {
  console.error('[E2E FAIL]', err);
  process.exit(1);
});
