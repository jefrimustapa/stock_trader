/**
 * test_documentation_playwright.js
 * E2E Playwright test for Documentation page & sidebar navigation (HOM-450).
 * Runs inside the playwright-browser container.
 */

const { chromium } = require('playwright');
const assert = require('assert');

const TARGET_URL = process.env.TARGET_URL || 'http://hom-450-stock-trader-beta:3000';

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
        // Ignore expected /api/status bridge proxy 502/503 if running standalone dashboard container
        if (!text.includes('502') && !text.includes('503') && !text.includes('Failed to load resource')) {
          errors.push(`ConsoleError: ${text}`);
        }
      }
    });

    console.log(`[Desktop] Navigating to ${TARGET_URL}...`);
    await page.goto(TARGET_URL, { waitUntil: 'domcontentloaded', timeout: 20000 });

    // Wait for main sidebar nav item and click Documentation
    await page.waitForSelector('#nav-item-docs', { timeout: 15000 });
    await page.click('#nav-item-docs');
    await page.waitForSelector('#doc-active-title', { timeout: 10000 });

    const initialTitle = await page.textContent('#doc-active-title');
    assert.strictEqual(initialTitle.trim(), 'Exit & Sell Types');
    console.log('  PASS: Navigated to Documentation -> Exit & Sell Types');

    // Switch across all sidebar topics
    const topicChecks = [
      { id: 'agent-pipeline', title: 'Agent Pipeline (L0–L4)' },
      { id: 'trading-hard-rules', title: 'Trading & Hard Rules' },
      { id: 'fee-model', title: 'Fee Model (Moomoo US)' },
      { id: 'system-architecture', title: 'System Architecture' },
      { id: 'exit-sell-types', title: 'Exit & Sell Types' },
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
    await page.screenshot({ path: '/qa/hom450_docs_desktop.png', fullPage: true });
    console.log('  PASS: Desktop screenshot saved to /qa/hom450_docs_desktop.png');
    await desktopCtx.close();

    // 2. Mobile E2E Flow (375x812)
    const mobileCtx = await browser.newContext({ viewport: { width: 375, height: 812 }, ignoreHTTPSErrors: true });
    const mPage = await mobileCtx.newPage();
    mPage.on('pageerror', (err) => errors.push(`MobilePageError: ${err.message}`));

    console.log(`[Mobile] Navigating to ${TARGET_URL}/#/docs?topic=exit-sell-types...`);
    await mPage.goto(`${TARGET_URL}/#/docs?topic=exit-sell-types`, {
      waitUntil: 'domcontentloaded',
      timeout: 20000,
    });
    await mPage.waitForSelector('#doc-mobile-topics-btn', { timeout: 15000 });
    await mPage.click('#doc-mobile-topics-btn');

    // Drawer opens; click Fee Model topic
    await mPage.waitForSelector('.MuiDrawer-root #doc-topic-fee-model', { timeout: 5000 });
    await mPage.click('.MuiDrawer-root #doc-topic-fee-model');
    await mPage.waitForFunction(
      () => {
        const el = document.querySelector('#doc-active-title');
        return el && el.textContent.trim() === 'Fee Model (Moomoo US)';
      },
      null,
      { timeout: 5000 }
    );
    console.log('  PASS: Mobile topic drawer switched to "Fee Model (Moomoo US)"');
    await mPage.waitForTimeout(400);

    const mobileOverflow = await mPage.evaluate(
      () => document.documentElement.scrollWidth > window.innerWidth
    );
    assert.strictEqual(mobileOverflow, false, 'Mobile viewport has horizontal overflow');
    await mPage.screenshot({ path: '/qa/hom450_docs_mobile.png', fullPage: true });
    console.log('  PASS: Mobile screenshot saved to /qa/hom450_docs_mobile.png');
    await mobileCtx.close();

    assert.strictEqual(errors.length, 0, `Runtime errors detected:\n${errors.join('\n')}`);
    console.log('\nALL PLAYWRIGHT E2E CHECKS PASSED!');
  } finally {
    await browser.close();
  }
})();
