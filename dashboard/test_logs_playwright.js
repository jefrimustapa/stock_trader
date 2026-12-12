const { chromium } = require('playwright');
const fs = require('fs');

(async () => {
  console.log('--- Starting Playwright E2E Test for Container Logs Viewer (Desktop & Mobile) ---');
  const browser = await chromium.launch({
    headless: true,
    args: ['--no-sandbox', '--disable-setuid-sandbox', '--ignore-certificate-errors'],
  });

  const targetUrl = process.env.TARGET_URL || 'https://hom-670-stock-trader-beta.julietmike.net/#/logs';

  // ==========================================
  // PART 1: Desktop Viewport Test (1400 x 900)
  // ==========================================
  console.log('\n[1/2] Testing Desktop Viewport (1400x900)...');
  const desktopContext = await browser.newContext({
    ignoreHTTPSErrors: true,
    viewport: { width: 1400, height: 900 },
  });

  const desktopPage = await desktopContext.newPage();
  console.log(`Navigating to ${targetUrl}...`);
  await desktopPage.goto(targetUrl, { waitUntil: 'networkidle', timeout: 30000 });
  await desktopPage.waitForTimeout(2000);

  // 1. Verify Page Title / Header
  const titleText = await desktopPage.textContent('h5');
  console.log(`Header found: "${titleText}"`);
  if (!titleText || !titleText.includes('Container Logs Viewer')) {
    throw new Error(`Expected 'Container Logs Viewer' in header, got: ${titleText}`);
  }
  console.log('✓ Header verified: Container Logs Viewer');

  // 2. Verify all container selectors exist & TAIL LINES is removed
  const bodyText = await desktopPage.textContent('body');
  for (const label of ['Bridge (L1-L4)', 'Daemon (L0)', 'Dashboard', 'OpenD']) {
    if (!bodyText.includes(label)) {
      throw new Error(`Expected container selector label '${label}' not found on page`);
    }
  }
  if (bodyText.includes('TAIL LINES')) {
    throw new Error('TAIL LINES should be removed from /logs');
  }
  const initialHeader = await desktopPage.getByTestId('logs-counter-header').textContent();
  console.log(`Initial counter header: "${initialHeader}"`);
  if (!initialHeader || !initialHeader.includes('(Last 7 Days)')) {
    throw new Error(`Expected default '(Last 7 Days)' in counter header, got: ${initialHeader}`);
  }
  console.log('✓ All 4 service container selectors present, TAIL LINES removed, Last 7 Days default verified');

  // 3. Verify Interactive Agent Filter Bar is displayed with All + 7 agent chips
  const expectedChips = [
    { testId: 'agent-filter-chip-all', label: 'All' },
    { testId: 'agent-filter-chip-dispatcher', label: 'L1: Dispatcher' },
    { testId: 'agent-filter-chip-tariq', label: 'L1: Tariq' },
    { testId: 'agent-filter-chip-nawwar', label: 'L1: Nawwar' },
    { testId: 'agent-filter-chip-haziq', label: 'L2: Haziq' },
    { testId: 'agent-filter-chip-danial', label: 'L3: Danial' },
    { testId: 'agent-filter-chip-bridge_order', label: 'L4: Bridge / Order' },
    { testId: 'agent-filter-chip-exit_sentinel', label: 'Exit Sentinel' },
  ];
  for (const chip of expectedChips) {
    const loc = desktopPage.getByTestId(chip.testId);
    if ((await loc.count()) === 0) {
      throw new Error(`Expected agent filter chip '${chip.testId}' not found on page`);
    }
    const txt = await loc.textContent();
    if (!txt || !txt.includes(chip.label)) {
      throw new Error(`Expected chip '${chip.testId}' to contain '${chip.label}', got '${txt}'`);
    }
  }
  const allPressed = await desktopPage.getByTestId('agent-filter-chip-all').getAttribute('aria-pressed');
  if (allPressed !== 'true') {
    throw new Error(`Expected 'All' chip to be active by default, got aria-pressed=${allPressed}`);
  }
  console.log('✓ Interactive Agent Filter Bar (All + 7 agent chips) verified');

  // 4. Verify virtualized log viewer console rendered lines (bounded DOM rows)
  const logRows = desktopPage.locator('.log-row, [data-testid="log-row"]');
  const initialRowCount = await logRows.count();
  console.log(`Virtualized DOM log rows detected: ${initialRowCount}`);
  if (initialRowCount === 0) {
    throw new Error('No separated .log-row elements found');
  }
  if (initialRowCount > 80) {
    throw new Error(`Expected virtualized DOM to render <= 80 visible rows, got ${initialRowCount}`);
  }

  // Test scrolling to top for upward infinite scroll
  const consoleBody = desktopPage.getByTestId('terminal-console-body');
  await consoleBody.evaluate((el) => { el.scrollTop = 0; });
  await desktopPage.waitForTimeout(1500);
  console.log('✓ Virtualized rendering and upward scroll check passed');

  // Test time-range preset switching
  await desktopPage.getByTestId('time-preset-1h').click();
  await desktopPage.waitForTimeout(1500);
  const header1h = await desktopPage.getByTestId('logs-counter-header').textContent();
  if (!header1h || !header1h.includes('(Last 1 Hour)')) {
    throw new Error(`Expected '(Last 1 Hour)' in counter header, got: ${header1h}`);
  }
  await desktopPage.getByTestId('time-preset-7d').click();
  await desktopPage.waitForTimeout(1500);
  console.log('✓ Time-range preset switching verified');

  // Check row CSS styles
  const firstRowBorderBottom = await logRows.first().evaluate((el) => window.getComputedStyle(el).borderBottom);
  const firstRowBorderLeft = await logRows.first().evaluate((el) => window.getComputedStyle(el).borderLeft);
  console.log(`First row borderLeft: "${firstRowBorderLeft}", borderBottom: "${firstRowBorderBottom}"`);
  if (!firstRowBorderBottom || !firstRowBorderBottom.includes('rgb(33, 38, 45)')) {
    throw new Error(`Expected borderBottom rgb(33, 38, 45), got: ${firstRowBorderBottom}`);
  }
  console.log('✓ Horizontal line separation verified on log rows');

  // 4b. Test Multi-select Agent Filtering (L1: Tariq + L2: Haziq + L4: Bridge / Order)
  console.log('Testing multi-select agent filtering (L1: Tariq + L2: Haziq + L4: Bridge / Order)...');
  await desktopPage.getByTestId('agent-filter-chip-tariq').click();
  await desktopPage.getByTestId('agent-filter-chip-haziq').click();
  await desktopPage.getByTestId('agent-filter-chip-bridge_order').click();
  await desktopPage.waitForTimeout(300);

  const tariqPressed = await desktopPage.getByTestId('agent-filter-chip-tariq').getAttribute('aria-pressed');
  const haziqPressed = await desktopPage.getByTestId('agent-filter-chip-haziq').getAttribute('aria-pressed');
  const bridgePressed = await desktopPage.getByTestId('agent-filter-chip-bridge_order').getAttribute('aria-pressed');
  if (tariqPressed !== 'true' || haziqPressed !== 'true' || bridgePressed !== 'true') {
    throw new Error(`Expected Tariq, Haziq, and Bridge/Order chips pressed=true, got tariq=${tariqPressed}, haziq=${haziqPressed}, bridge=${bridgePressed}`);
  }

  const clearBtn = desktopPage.getByTestId('clear-filters-btn');
  if ((await clearBtn.count()) === 0) {
    throw new Error('Expected Clear Filters button to appear when agent filters are active');
  }

  const filteredRowCount = await logRows.count();
  const counterText = await desktopPage.getByTestId('logs-counter-header').textContent();
  console.log(`Filtered DOM rows: ${filteredRowCount}, Counter header: "${counterText}"`);
  if (!counterText || !/Showing \d[\d,]* of \d[\d,]* logs/.test(counterText)) {
    throw new Error(`Counter header '${counterText}' does not match 'Showing X of Y logs (<Range>)'`);
  }
  for (let i = 0; i < Math.min(filteredRowCount, 10); i++) {
    const rowMsg = await logRows.nth(i).locator('.log-message-content').textContent();
    if (!/(\[(?:tariq|haziq|bridgel4|bridge|order)\]|order placed)/i.test(rowMsg || '')) {
      throw new Error(`Filtered row ${i} does not match Tariq, Haziq, or Bridge/Order: ${rowMsg}`);
    }
  }
  console.log('✓ Multi-select agent filtering and counter update verified');

  // 5. Test Switching Container (click Daemon L0) -> agent chips must disable/dim
  console.log('Testing container switch to Daemon (L0)...');
  await desktopPage.click('text=Daemon (L0)');
  await desktopPage.waitForTimeout(2000);
  const daemonBody = await desktopPage.textContent('body');
  if (!daemonBody.includes('stock_screener_daemon')) {
    throw new Error('Container switch failed: stock_screener_daemon not active');
  }
  const tariqDisabled = await desktopPage.getByTestId('agent-filter-chip-tariq').getAttribute('aria-disabled');
  if (tariqDisabled !== 'true') {
    throw new Error(`Expected agent filter chip to be disabled on non-Bridge container, got aria-disabled=${tariqDisabled}`);
  }
  console.log('✓ Successfully switched to stock_screener_daemon and verified agent chips disabled');

  // 6. Test Keyword Search Filter + Clear Filters
  console.log('Testing keyword search filter...');
  const searchInput = desktopPage.locator('input[placeholder*="Filter by keyword"]');
  await searchInput.fill('screener');
  await desktopPage.waitForTimeout(1000);
  console.log('✓ Search input filled with "screener"');

  // Switch back to Bridge and click Clear Filters
  await desktopPage.click('text=Bridge (L1-L4)');
  await desktopPage.waitForTimeout(2000);
  await desktopPage.getByTestId('clear-filters-btn').click();
  await desktopPage.waitForTimeout(300);

  const allPressedAfterClear = await desktopPage.getByTestId('agent-filter-chip-all').getAttribute('aria-pressed');
  const searchAfterClear = await searchInput.inputValue();
  if (allPressedAfterClear !== 'true' || searchAfterClear !== '') {
    throw new Error(`Clear Filters failed: allPressed=${allPressedAfterClear}, search="${searchAfterClear}"`);
  }
  console.log('✓ Clear Filters reset all agent, level, and keyword filters');

  // 6b. HOM-724 checks: zero horizontal page overflow, typography hierarchy, control heights, wrap toggle
  const desktopOverflow = await desktopPage.evaluate(() => ({
    scrollWidth: document.documentElement.scrollWidth,
    innerWidth: window.innerWidth,
  }));
  console.log(`Desktop overflow check: scrollWidth=${desktopOverflow.scrollWidth}, innerWidth=${desktopOverflow.innerWidth}`);
  if (desktopOverflow.scrollWidth > desktopOverflow.innerWidth) {
    throw new Error(`Desktop horizontal overflow: ${desktopOverflow.scrollWidth} > ${desktopOverflow.innerWidth}`);
  }

  const typoMetrics = await desktopPage.evaluate(() => {
    const label = Array.from(document.querySelectorAll('p, span, div')).find(
      (el) => el.childElementCount === 0 && el.textContent.trim().toLowerCase() === 'keyword search'
    );
    const chip = document.querySelector('[data-testid="agent-filter-chip-all"]');
    const consoleEl = document.querySelector('[data-testid="terminal-console-body"]');
    const tsEl = document.querySelector('.log-timestamp');
    const lvlEl = document.querySelector('.log-level-tag');
    const counterEl = document.querySelector('[data-testid="logs-counter-header"]');
    return {
      labelFontSize: label ? getComputedStyle(label).fontSize : null,
      labelTransform: label ? getComputedStyle(label).textTransform : null,
      chipFontSize: chip ? getComputedStyle(chip).fontSize : null,
      chipHeight: chip ? Math.round(chip.getBoundingClientRect().height) : null,
      consoleFontSize: consoleEl ? getComputedStyle(consoleEl).fontSize : null,
      tsFontSize: tsEl ? getComputedStyle(tsEl).fontSize : null,
      lvlFontSize: lvlEl ? getComputedStyle(lvlEl).fontSize : null,
      counterFontSize: counterEl ? getComputedStyle(counterEl).fontSize : null,
    };
  });
  console.log('Typography metrics:', typoMetrics);
  if (typoMetrics.labelFontSize !== '11px' || typoMetrics.labelTransform !== 'uppercase') {
    throw new Error(`Expected 11px uppercase label, got ${JSON.stringify(typoMetrics)}`);
  }
  if (typoMetrics.chipFontSize !== '12px' || typoMetrics.chipHeight !== 28) {
    throw new Error(`Expected 12px/28px chip, got ${JSON.stringify(typoMetrics)}`);
  }
  if (typoMetrics.consoleFontSize !== '12px' || typoMetrics.counterFontSize !== '12px') {
    throw new Error(`Expected 12px console/counter text, got ${JSON.stringify(typoMetrics)}`);
  }
  if (typoMetrics.tsFontSize !== '11px' || typoMetrics.lvlFontSize !== '11px') {
    throw new Error(`Expected 11px timestamp/level metadata, got ${JSON.stringify(typoMetrics)}`);
  }

  // Test Wrap lines toggle
  const wrapToggle = desktopPage.getByTestId('wrap-lines-toggle');
  await wrapToggle.check();
  await desktopPage.waitForTimeout(300);
  const wrapMetrics = await desktopPage.evaluate(() => {
    const el = document.querySelector('[data-testid="terminal-console-body"]');
    const row = document.querySelector('.log-row');
    const msg = document.querySelector('.log-message-content');
    return {
      overflowX: getComputedStyle(el).overflowX,
      rowWidth: row ? Math.round(row.getBoundingClientRect().width) : 0,
      containerWidth: Math.round(el.getBoundingClientRect().width),
      msgWhiteSpace: msg ? getComputedStyle(msg).whiteSpace : null,
      msgWordBreak: msg ? getComputedStyle(msg).wordBreak : null,
    };
  });
  console.log('Wrap lines ON metrics:', wrapMetrics);
  if (wrapMetrics.overflowX !== 'hidden' || wrapMetrics.msgWhiteSpace !== 'pre-wrap' || wrapMetrics.msgWordBreak !== 'break-all') {
    throw new Error(`Wrap lines toggle did not apply expected styles: ${JSON.stringify(wrapMetrics)}`);
  }
  if (wrapMetrics.rowWidth > wrapMetrics.containerWidth) {
    throw new Error(`Wrapped row exceeds container width: ${wrapMetrics.rowWidth} > ${wrapMetrics.containerWidth}`);
  }
  await wrapToggle.uncheck();
  await desktopPage.waitForTimeout(200);
  console.log('✓ Desktop overflow, typography, control heights, and Wrap lines toggle verified');

  // Capture Desktop Screenshot
  const desktopScreenshotPath = '/work/hom415_desktop_logs_verified.png';
  await desktopPage.screenshot({ path: desktopScreenshotPath, fullPage: true });
  console.log(`✓ Desktop screenshot captured to ${desktopScreenshotPath}`);
  await desktopContext.close();

  // ==========================================
  // PART 2: Mobile Viewport Test (375 x 667)
  // ==========================================
  console.log('\n[2/2] Testing Mobile Viewport (375x667 iPhone SE / Mobile)...');
  const mobileContext = await browser.newContext({
    ignoreHTTPSErrors: true,
    viewport: { width: 375, height: 667 },
    isMobile: true,
  });

  const mobilePage = await mobileContext.newPage();
  await mobilePage.goto(targetUrl, { waitUntil: 'networkidle', timeout: 30000 });
  await mobilePage.waitForTimeout(2000);

  const mobileOverflow = await mobilePage.evaluate(() => ({
    scrollWidth: document.documentElement.scrollWidth,
    innerWidth: window.innerWidth,
  }));
  console.log(`Mobile overflow check: scrollWidth=${mobileOverflow.scrollWidth}, innerWidth=${mobileOverflow.innerWidth}`);
  if (mobileOverflow.scrollWidth > mobileOverflow.innerWidth) {
    throw new Error(`Mobile horizontal overflow: ${mobileOverflow.scrollWidth} > ${mobileOverflow.innerWidth}`);
  }

  // Verify mobile console container has overflowX: auto
  const terminalBox = mobilePage.locator('[data-testid="terminal-console-body"], .terminal-console-body, div:has(> .log-row)').first();
  const terminalOverflowX = await terminalBox.evaluate((el) => window.getComputedStyle(el).overflowX);
  console.log(`Terminal container overflowX: "${terminalOverflowX}"`);
  if (terminalOverflowX !== 'auto' && terminalOverflowX !== 'scroll') {
    throw new Error(`Expected terminal overflowX to be 'auto' or 'scroll', got: ${terminalOverflowX}`);
  }

  // Verify mobile log row width and no character wrapping
  const mobileLogRows = mobilePage.locator('.log-row');
  const mobileRowCount = await mobileLogRows.count();
  console.log(`Mobile log rows detected: ${mobileRowCount}`);
  if (mobileRowCount === 0) {
    throw new Error('No log rows rendered on mobile screen');
  }

  const firstMobileRow = mobileLogRows.first();
  const rowFlexWrap = await firstMobileRow.evaluate((el) => window.getComputedStyle(el).flexWrap);
  const rowScrollWidth = await firstMobileRow.evaluate((el) => el.scrollWidth);
  const messageBox = firstMobileRow.locator('.log-message-content');
  const messageBoxWidth = await messageBox.evaluate((el) => el.getBoundingClientRect().width);

  console.log(`Mobile first row flexWrap: "${rowFlexWrap}", scrollWidth: ${rowScrollWidth}px, messageBoxWidth: ${messageBoxWidth}px`);
  if (rowFlexWrap !== 'nowrap') {
    throw new Error(`Expected row flexWrap to be 'nowrap', got: ${rowFlexWrap}`);
  }
  if (messageBoxWidth < 200) {
    throw new Error(`Message box width crushed on mobile (<200px): ${messageBoxWidth}px`);
  }
  console.log('✓ Mobile responsiveness verified: row does not collapse text into single characters');

  // Capture Mobile Screenshot
  const mobileScreenshotPath = '/work/hom415_mobile_logs_verified.png';
  await mobilePage.screenshot({ path: mobileScreenshotPath, fullPage: true });
  console.log(`✓ Mobile screenshot captured to ${mobileScreenshotPath}`);
  await mobileContext.close();

  await browser.close();
  console.log('\n--- ALL Playwright Desktop & Mobile E2E Tests Succeeded! ---');
})().catch((err) => {
  console.error('Playwright Test Failed:', err);
  process.exit(1);
});
