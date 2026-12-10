const { chromium } = require('playwright');

(async () => {
  console.log('--- Starting Regression Test: Upward Infinite Scroll (HOM-672 / HOM-671 AC3) ---');
  const browser = await chromium.launch({
    headless: true,
    args: ['--no-sandbox', '--disable-setuid-sandbox', '--ignore-certificate-errors'],
  });

  const targetUrl = process.env.TARGET_URL || 'https://hom-670-stock-trader-beta.julietmike.net/#/logs';
  const context = await browser.newContext({
    ignoreHTTPSErrors: true,
    viewport: { width: 1400, height: 900 },
  });
  const page = await context.newPage();

  const logRequests = [];
  page.on('request', (req) => {
    const url = req.url();
    if (url.includes('/api/system/logs')) {
      logRequests.push(url);
    }
  });

  console.log(`Navigating to ${targetUrl}...`);
  await page.goto(targetUrl, { waitUntil: 'networkidle', timeout: 30000 });
  await page.waitForTimeout(1500);

  // Switch to Daemon (L0) which has > 300 logs (has_more = true)
  console.log('Switching to Daemon (L0) (stock_screener_daemon)...');
  const daemonResponsePromise = page.waitForResponse(
    (res) => res.url().includes('/api/system/logs') && res.url().includes('container=daemon'),
    { timeout: 15000 }
  );
  await page.click('text=Daemon (L0)');
  await daemonResponsePromise;
  await page.waitForTimeout(500);

  const parseCounter = (text) => {
    const m = (text || '').match(/Showing\s+([\d,]+)\s+of\s+([\d,]+)\s+logs/i);
    if (!m) return null;
    return {
      loaded: Number(m[1].replace(/,/g, '')),
      total: Number(m[2].replace(/,/g, '')),
    };
  };

  const initialCounterText = await page.getByTestId('logs-counter-header').textContent();
  console.log(`Initial counter header: "${initialCounterText}"`);
  const initialCounts = parseCounter(initialCounterText);
  if (!initialCounts || initialCounts.loaded === 0 || initialCounts.total <= initialCounts.loaded) {
    throw new Error(
      `Precondition failed: expected total > loaded for upward pagination test, got "${initialCounterText}"`
    );
  }

  // Clear tracked requests before scrolling up
  logRequests.length = 0;

  // Scroll to top to disable autoScroll and trigger upward infinite scroll (`before=` fetch)
  const consoleBody = page.getByTestId('terminal-console-body');
  const beforeScrollMetrics = await consoleBody.evaluate((el) => ({
    scrollTop: el.scrollTop,
    scrollHeight: el.scrollHeight,
    clientHeight: el.clientHeight,
  }));
  console.log('Before scroll metrics:', beforeScrollMetrics);

  console.log('Scrolling to top (scrollTop = 0)...');
  await consoleBody.evaluate((el) => {
    el.scrollTop = 0;
  });

  // Wait for before= fetch and React state/layout updates
  await page.waitForTimeout(2500);

  const afterScrollCounterText = await page.getByTestId('logs-counter-header').textContent();
  console.log(`After upward scroll counter header: "${afterScrollCounterText}"`);
  const afterCounts = parseCounter(afterScrollCounterText);

  const afterScrollMetrics = await consoleBody.evaluate((el) => ({
    scrollTop: el.scrollTop,
    scrollHeight: el.scrollHeight,
    clientHeight: el.clientHeight,
  }));
  console.log('After upward scroll metrics:', afterScrollMetrics);
  console.log('Log API requests triggered on upward scroll:', logRequests);

  // Check 1: A `before=` request must have been made, and NO non-`before=` reset request should overwrite it
  const beforeRequests = logRequests.filter((u) => u.includes('before='));
  const resetRequests = logRequests.filter((u) => !u.includes('before='));
  if (beforeRequests.length === 0) {
    throw new Error('Expected at least one /api/system/logs?before=... request when scrolling to top');
  }
  if (resetRequests.length > 0) {
    throw new Error(
      `Regression detected: scrolling up triggered ${resetRequests.length} non-before= fetchLatestLogs request(s): ${resetRequests.join(', ')}`
    );
  }

  // Check 2: Loaded log count must increase (prepended older chunk preserved)
  if (!afterCounts || afterCounts.loaded <= initialCounts.loaded) {
    throw new Error(
      `Expected loaded log count to increase after upward scroll (was ${initialCounts.loaded}, got ${afterCounts ? afterCounts.loaded : 'null'})`
    );
  }

  // Check 3: Scroll position must NOT snap back to the bottom
  const distanceFromBottom =
    afterScrollMetrics.scrollHeight - afterScrollMetrics.scrollTop - afterScrollMetrics.clientHeight;
  if (distanceFromBottom <= 80) {
    throw new Error(
      `Expected scroll position to stay away from bottom after upward scroll, but distanceFromBottom=${distanceFromBottom}px`
    );
  }

  // Check 4: "Latest" jump button should be visible because autoScroll was disabled
  const jumpBtnCount = await page.getByTestId('jump-to-latest-btn').count();
  if (jumpBtnCount === 0) {
    throw new Error('Expected jump-to-latest-btn to be visible when scrolled up (autoScroll=false)');
  }

  console.log(
    `✓ Regression test PASSED: loaded ${initialCounts.loaded} -> ${afterCounts.loaded} of ${afterCounts.total} logs, distanceFromBottom=${distanceFromBottom}px, zero reset requests.`
  );

  await context.close();
  await browser.close();
})().catch((err) => {
  console.error('Regression Test Failed:', err);
  process.exit(1);
});
