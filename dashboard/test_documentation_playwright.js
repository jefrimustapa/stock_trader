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
      { id: 'portfolio-pnl-cost-basis', title: 'Portfolio P&L & Cost Basis' },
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

    // Desktop Search E2E (HOM-452)
    await page.click('#doc-topic-fee-model');
    await page.fill('#doc-search-desktop', 'Chandelier');
    await page.waitForSelector('#doc-topic-exit-sell-types', { timeout: 5000 });
    const feeModelVisible = await page.isVisible('#doc-topic-fee-model');
    assert.strictEqual(feeModelVisible, false, 'Expected fee-model to be filtered out for "Chandelier"');
    const searchCount = await page.textContent('#doc-search-count');
    assert.strictEqual(searchCount.trim(), '1/6', `Expected 1/6 match count, got ${searchCount}`);
    const snippetText = await page.textContent('#doc-topic-exit-sell-types');
    assert.ok(snippetText.includes('CHANDELIER'), `Expected snippet to mention CHANDELIER, got: ${snippetText}`);
    await page.click('#doc-topic-exit-sell-types');
    await page.waitForFunction(
      () => document.querySelector('#doc-active-title')?.textContent?.trim() === 'Exit & Sell Types',
      null,
      { timeout: 5000 }
    );
    console.log('  PASS: Desktop search filtered to Exit & Sell Types with snippet and navigated on click');

    // Empty state + clear search
    await page.fill('#doc-search-desktop', 'xyznonexistent');
    await page.waitForSelector('#doc-search-empty', { timeout: 5000 });
    await page.click('#doc-search-empty-clear');
    await page.waitForSelector('#doc-topic-fee-model', { timeout: 5000 });
    const restoredCount = await page.locator('aside [id^="doc-topic-"]').count();
    assert.strictEqual(restoredCount, 6, `Expected 6 topics restored after clear, got ${restoredCount}`);
    console.log('  PASS: Desktop search empty state and clear button restored all 6 topics');

    // Verify Account Balance, Total Equity & Buying Power section
    await page.fill('#doc-search-desktop', 'Buying Power');
    await page.waitForSelector('#doc-topic-portfolio-pnl-cost-basis', { timeout: 5000 });
    await page.click('#doc-topic-portfolio-pnl-cost-basis');
    await page.waitForFunction(
      () => document.querySelector('#doc-active-title')?.textContent?.trim() === 'Portfolio P&L & Cost Basis',
      null,
      { timeout: 5000 }
    );
    const portfolioBody = await page.textContent('body');
    assert.ok(
      portfolioBody.includes('3. Account Balance, Total Equity & Buying Power'),
      'Missing Section 3 in Portfolio P&L & Cost Basis'
    );
    await page.fill('#doc-search-desktop', '');
    console.log('  PASS: Buying Power search and Section 3 documentation verified');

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

    // Mobile Search E2E (HOM-452)
    await mPage.fill('#doc-search-mobile', 'Chandelier');
    await mPage.waitForSelector('#doc-mobile-chip-exit-sell-types', { timeout: 5000 });
    assert.strictEqual(await mPage.isVisible('#doc-mobile-chip-fee-model'), false, 'Expected mobile fee-model chip filtered out');
    await mPage.click('#doc-mobile-chip-exit-sell-types');
    await mPage.waitForFunction(
      () => document.querySelector('#doc-active-title')?.textContent?.trim() === 'Exit & Sell Types',
      null,
      { timeout: 5000 }
    );

    await mPage.fill('#doc-search-mobile', 'xyznonexistent');
    await mPage.waitForSelector('#doc-search-empty', { timeout: 5000 });
    await mPage.click('#doc-search-clear-mobile');
    await mPage.waitForSelector('#doc-mobile-chip-fee-model', { timeout: 5000 });
    console.log('  PASS: Mobile search filter, empty state, and clear button verified');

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
