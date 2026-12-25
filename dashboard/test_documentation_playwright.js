/**
 * test_documentation_playwright.js
 * E2E Playwright test for Documentation page, 9 plain-English topics, search, mobile & themes (HOM-722).
 * Runs inside the playwright-browser container.
 */

const { chromium } = require('playwright');
const assert = require('assert');

const TARGET_URL = process.env.TARGET_URL || 'https://hom-722-stocktrader-beta.julietmike.net';

(async () => {
  const browser = await chromium.launch({ headless: true });
  const errors = [];

  try {
    // 1. Desktop E2E Flow (1280x800)
    const desktopCtx = await browser.newContext({ viewport: { width: 1280, height: 800 }, ignoreHTTPSErrors: true });
    const page = await desktopCtx.newPage();
    page.on('pageerror', (err) => errors.push(`PageError: ${err.message}`));
    page.on('console', (msg) => {
      if (msg.type() === 'error') {
        const text = msg.text();
        if (!text.includes('502') && !text.includes('503') && !text.includes('Failed to load resource')) {
          errors.push(`ConsoleError: ${text}`);
        }
      }
    });

    console.log(`[Desktop] Navigating to ${TARGET_URL}...`);
    await page.goto(TARGET_URL, { waitUntil: 'domcontentloaded', timeout: 25000 });

    await page.waitForSelector('#nav-item-docs', { timeout: 15000 });
    await page.click('#nav-item-docs');
    await page.waitForSelector('#doc-active-title', { timeout: 10000 });

    const initialTitle = await page.textContent('#doc-active-title');
    assert.strictEqual(initialTitle.trim(), 'How Everything Works Together');
    console.log('  PASS: Navigated to Documentation -> How Everything Works Together');

    const topicChecks = [
      { id: 'agent-pipeline', title: 'Agent Pipeline (L0–L4)' },
      { id: 'trading-hard-rules', title: 'Trading & Hard Rules' },
      { id: 'fee-model', title: 'Fee Model (Moomoo US)' },
      { id: 'portfolio-pnl-cost-basis', title: 'Portfolio P&L & Cost Basis' },
      { id: 'exit-sell-types', title: 'Exit & Sell Types' },
      { id: 'modes-schedules-states', title: 'Modes, Schedules & States' },
      { id: 'system-architecture', title: 'System Architecture' },
      { id: 'troubleshooting-fail-safes', title: 'Troubleshooting & Fail-Safes' },
      { id: 'system-overview', title: 'How Everything Works Together' },
    ];

    for (const tc of topicChecks) {
      await page.click(`#doc-topic-${tc.id}`);
      await page.waitForFunction(
        (expected) => {
          const el = document.querySelector('#doc-active-title');
          return el && el.textContent.trim() === expected;
        },
        tc.title,
        { timeout: 5000 }
      );
      assert.ok(page.url().includes(`#/docs?topic=${tc.id}`), `Expected hash for ${tc.id}, got ${page.url()}`);
      console.log(`  PASS: Desktop sidebar switched to "${tc.title}"`);
    }

    const desktopOverflow = await page.evaluate(
      () => document.documentElement.scrollWidth > window.innerWidth
    );
    assert.strictEqual(desktopOverflow, false, 'Desktop viewport has horizontal overflow');

    // Desktop Search E2E
    await page.click('#doc-topic-fee-model');
    await page.fill('#doc-search-desktop', 'Chandelier');
    await page.waitForSelector('#doc-topic-exit-sell-types', { timeout: 5000 });
    const feeModelVisible = await page.isVisible('#doc-topic-fee-model');
    assert.strictEqual(feeModelVisible, false, 'Expected fee-model to be filtered out for "Chandelier"');
    const searchCount = await page.textContent('#doc-search-count');
    assert.ok(searchCount.trim().endsWith('/9'), `Expected */9 match count, got ${searchCount}`);
    await page.click('#doc-topic-exit-sell-types');
    await page.waitForFunction(
      () => document.querySelector('#doc-active-title')?.textContent?.trim() === 'Exit & Sell Types',
      null,
      { timeout: 5000 }
    );
    console.log(`  PASS: Desktop search filtered to Exit & Sell Types (${searchCount.trim()})`);

    // Empty state + clear search
    await page.fill('#doc-search-desktop', 'xyznonexistent');
    await page.waitForSelector('#doc-search-empty', { timeout: 5000 });
    await page.click('#doc-search-empty-clear');
    await page.waitForSelector('#doc-topic-fee-model', { timeout: 5000 });
    const restoredCount = await page.locator('aside [id^="doc-topic-"]').count();
    assert.strictEqual(restoredCount, 9, `Expected 9 topics restored after clear, got ${restoredCount}`);
    console.log('  PASS: Desktop search empty state and clear button restored all 9 topics');

    // Check Danial Risk Audit & Emergency Kill Switch content
    await page.click('#doc-topic-trading-hard-rules');
    await page.waitForFunction(
      () => document.querySelector('#doc-active-title')?.textContent?.trim() === 'Trading & Hard Rules',
      null,
      { timeout: 5000 }
    );
    const rulesBody = await page.textContent('body');
    assert.ok(rulesBody.includes('Danial Risk Audit'), 'Missing Danial Risk Audit heading');
    assert.ok(rulesBody.includes('Emergency Kill Switch'), 'Missing Emergency Kill Switch check');
    console.log('  PASS: Danial Risk Audit & Emergency Kill Switch verified');

    // Screenshot 1: Desktop (current theme)
    await page.click('#doc-topic-system-overview');
    await page.waitForTimeout(300);
    await page.screenshot({ path: '/qa/hom722_docs_desktop_theme1.png', fullPage: true });
    console.log('  PASS: Desktop theme 1 screenshot saved');

    // Toggle theme if toggle button exists
    const themeToggle = page.locator('button[aria-label*="theme" i], button[aria-label*="mode" i], [id*="theme-toggle"]').first();
    if (await themeToggle.count() > 0 && await themeToggle.isVisible()) {
      await themeToggle.click();
      await page.waitForTimeout(400);
      await page.screenshot({ path: '/qa/hom722_docs_desktop_theme2.png', fullPage: true });
      console.log('  PASS: Desktop theme 2 screenshot saved (toggled)');
    } else {
      console.log('  INFO: Theme toggle button not matched by selector; skipped second theme capture');
    }

    await desktopCtx.close();

    // 2. Mobile E2E Flow (375x812)
    const mobileCtx = await browser.newContext({ viewport: { width: 375, height: 812 }, ignoreHTTPSErrors: true });
    const mPage = await mobileCtx.newPage();
    mPage.on('pageerror', (err) => errors.push(`MobilePageError: ${err.message}`));

    console.log(`[Mobile] Navigating to ${TARGET_URL}/#/docs?topic=system-overview...`);
    await mPage.goto(`${TARGET_URL}/#/docs?topic=system-overview`, {
      waitUntil: 'domcontentloaded',
      timeout: 25000,
    });
    await mPage.waitForSelector('#doc-mobile-topics-btn', { timeout: 15000 });
    await mPage.click('#doc-mobile-topics-btn');

    await mPage.waitForSelector('.MuiDrawer-root #doc-topic-troubleshooting-fail-safes', { timeout: 5000 });
    await mPage.click('.MuiDrawer-root #doc-topic-troubleshooting-fail-safes');
    await mPage.waitForFunction(
      () => document.querySelector('#doc-active-title')?.textContent?.trim() === 'Troubleshooting & Fail-Safes',
      null,
      { timeout: 5000 }
    );
    console.log('  PASS: Mobile drawer switched to "Troubleshooting & Fail-Safes"');
    await mPage.waitForTimeout(300);

    await mPage.fill('#doc-search-mobile', 'WAIT_OTP');
    await mPage.waitForSelector('#doc-mobile-chip-troubleshooting-fail-safes', { timeout: 5000 });
    assert.strictEqual(await mPage.isVisible('#doc-mobile-chip-fee-model'), false, 'Expected fee-model chip filtered out');
    await mPage.click('#doc-search-clear-mobile');
    await mPage.waitForSelector('#doc-mobile-chip-fee-model', { timeout: 5000 });
    console.log('  PASS: Mobile search filter and clear verified');

    const mobileOverflow = await mPage.evaluate(
      () => document.documentElement.scrollWidth > window.innerWidth
    );
    assert.strictEqual(mobileOverflow, false, 'Mobile viewport has horizontal overflow');
    await mPage.screenshot({ path: '/qa/hom722_docs_mobile.png', fullPage: true });
    console.log('  PASS: Mobile screenshot saved');
    await mobileCtx.close();

    assert.strictEqual(errors.length, 0, `Runtime errors detected:\n${errors.join('\n')}`);
    console.log('\nALL PLAYWRIGHT E2E CHECKS PASSED!');
  } finally {
    await browser.close();
  }
})();
