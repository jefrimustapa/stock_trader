const { chromium } = require('playwright');
const assert = require('assert');

const BASE_URL = (process.env.BETA_URL || 'https://table-pad-beta.julietmike.net').replace(/\/$/, '');
const SCREENSHOT_DIR = process.env.SCREENSHOT_DIR || '/tmp';

const MIN_EDGE_PX = 16;
const MAX_INNER_PX = 15.9;

function parsePx(val) {
  return parseFloat(val || '0') || 0;
}

async function auditTableEdgePadding(page, label, tableLocator, options = {}) {
  const { checkInnerMixedThTd = false, checkStickyCol2 = false } = options;
  await tableLocator.waitFor({ state: 'visible', timeout: 15000 });

  const report = await tableLocator.evaluate(
    (table, { checkInnerMixedThTd, checkStickyCol2 }) => {
      const results = {
        headFirst: [],
        headLast: [],
        bodyFirst: [],
        bodyLast: [],
        footFirst: [],
        footLast: [],
        mixedInner: [],
        stickyCol2: [],
        middleSamples: [],
      };

      const readRow = (row, bucketFirst, bucketLast, isBody) => {
        const cells = Array.from(row.children).filter((el) => el.tagName === 'TH' || el.tagName === 'TD');
        if (cells.length === 0) return;

        const first = cells[0];
        const last = cells[cells.length - 1];
        const firstStyle = getComputedStyle(first);
        const lastStyle = getComputedStyle(last);

        bucketFirst.push({
          text: first.innerText.trim().slice(0, 24),
          pl: firstStyle.paddingLeft,
          pr: firstStyle.paddingRight,
          colSpan: first.colSpan || 1,
        });
        bucketLast.push({
          text: last.innerText.trim().slice(0, 24),
          pl: lastStyle.paddingLeft,
          pr: lastStyle.paddingRight,
          colSpan: last.colSpan || 1,
        });

        if (isBody && checkInnerMixedThTd && cells.length >= 2) {
          const secondStyle = getComputedStyle(cells[1]);
          results.mixedInner.push({
            col1Tag: first.tagName,
            col1Pr: firstStyle.paddingRight,
            col2Tag: cells[1].tagName,
            col2Pl: secondStyle.paddingLeft,
          });
        }

        if (checkStickyCol2 && cells.length >= 2) {
          const col2Style = getComputedStyle(cells[1]);
          results.stickyCol2.push({
            text: cells[1].innerText.trim().slice(0, 24),
            position: col2Style.position,
            pl: col2Style.paddingLeft,
          });
        }

        if (cells.length >= 4) {
          const mid = cells[Math.floor(cells.length / 2)];
          const midStyle = getComputedStyle(mid);
          results.middleSamples.push({
            pl: midStyle.paddingLeft,
            pr: midStyle.paddingRight,
          });
        }
      };

      table.querySelectorAll('thead > tr').forEach((r) => readRow(r, results.headFirst, results.headLast, false));
      const bodyRows = Array.from(table.querySelectorAll('tbody > tr')).slice(0, 3);
      bodyRows.forEach((r) => readRow(r, results.bodyFirst, results.bodyLast, true));
      table.querySelectorAll('tfoot > tr').forEach((r) => readRow(r, results.footFirst, results.footLast, false));

      return results;
    },
    { checkInnerMixedThTd, checkStickyCol2 }
  );

  for (const [section, firsts, lasts] of [
    ['thead', report.headFirst, report.headLast],
    ['tbody', report.bodyFirst, report.bodyLast],
    ['tfoot', report.footFirst, report.footLast],
  ]) {
    for (const c of firsts) {
      assert.ok(
        parsePx(c.pl) >= MIN_EDGE_PX,
        `[${label}] ${section} first cell "${c.text}" paddingLeft=${c.pl} < ${MIN_EDGE_PX}px`
      );
    }
    for (const c of lasts) {
      assert.ok(
        parsePx(c.pr) >= MIN_EDGE_PX,
        `[${label}] ${section} last cell "${c.text}" paddingRight=${c.pr} < ${MIN_EDGE_PX}px`
      );
    }
  }

  for (const m of report.mixedInner) {
    assert.ok(
      parsePx(m.col1Pr) <= MAX_INNER_PX,
      `[${label}] col 1 (${m.col1Tag}) paddingRight leaked to ${m.col1Pr} (> ${MAX_INNER_PX}px)`
    );
    assert.ok(
      parsePx(m.col2Pl) <= MAX_INNER_PX,
      `[${label}] col 2 (${m.col2Tag}) paddingLeft leaked to ${m.col2Pl} (> ${MAX_INNER_PX}px)`
    );
  }

  for (const s of report.stickyCol2) {
    assert.ok(
      s.position === 'sticky' && parsePx(s.pl) >= MIN_EDGE_PX,
      `[${label}] sticky col 2 "${s.text}" position=${s.position} paddingLeft=${s.pl} < ${MIN_EDGE_PX}px`
    );
  }

  for (const mid of report.middleSamples.slice(0, 2)) {
    assert.ok(
      parsePx(mid.pl) <= MAX_INNER_PX && parsePx(mid.pr) <= MAX_INNER_PX,
      `[${label}] middle cell expanded unexpectedly (pl=${mid.pl}, pr=${mid.pr})`
    );
  }

  console.log(
    `[PASS] ${label}: thead_pl=${report.headFirst[0]?.pl}, thead_pr=${report.headLast[0]?.pr}, ` +
      `tbody_pl=${report.bodyFirst[0]?.pl}, tbody_pr=${report.bodyLast[0]?.pr}` +
      (report.footFirst[0] ? `, tfoot_pl=${report.footFirst[0].pl}` : '') +
      (report.stickyCol2[0] ? `, sticky2_pl=${report.stickyCol2[0].pl}` : '')
  );
}

(async () => {
  const browser = await chromium.launch({ headless: true });
  const context = await browser.newContext({
    viewport: { width: 1440, height: 900 },
    ignoreHTTPSErrors: true,
  });
  const page = await context.newPage();

  const consoleErrors = [];
  page.on('console', (msg) => {
    if (msg.type() === 'error') consoleErrors.push(msg.text());
  });

  // 1. PortfolioPage: Open Positions + Closed Trades
  await page.goto(`${BASE_URL}/#/portfolio`, { waitUntil: 'networkidle', timeout: 30000 });
  await page.waitForSelector('table', { timeout: 15000 });
  await page.waitForTimeout(800);

  const openPositionsTable = page.locator('table').filter({ hasText: /TP1 \/ SL|Symbol & Company/i }).first();
  await auditTableEdgePadding(page, 'Portfolio Open Positions', openPositionsTable, {
    checkInnerMixedThTd: true,
  });
  await page.screenshot({ path: `${SCREENSHOT_DIR}/table_pad_portfolio_open.png`, fullPage: false });

  const closedTradesTab = page.locator('button[role="tab"]').filter({ hasText: /Closed Trades/i }).first();
  await closedTradesTab.click();
  await page.waitForSelector('table th:has-text("SYMBOL")', { timeout: 10000 });
  await page.waitForTimeout(800);
  const closedTradesTable = page.locator('table').first();
  await auditTableEdgePadding(page, 'Portfolio Closed Trades', closedTradesTable);
  await page.screenshot({ path: `${SCREENSHOT_DIR}/table_pad_portfolio_closed.png`, fullPage: false });

  // 2. AnalyticsPage: Attribution + Ledger
  await page.goto(`${BASE_URL}/#/analytics?tab=attribution`, { waitUntil: 'networkidle', timeout: 30000 });
  await page.waitForSelector('[data-testid="analytics-page"]', { timeout: 15000 });
  await page.waitForFunction(() => !document.querySelector('.MuiCircularProgress-root'), { timeout: 15000 });
  const attrTab = page.locator('[data-testid="analytics-tab-attribution"]');
  if (await attrTab.count()) {
    await attrTab.click();
  }
  await page.waitForSelector('[data-testid="attribution-mode-card"] table', { timeout: 15000 });
  const attrTable = page.locator('[data-testid="attribution-mode-card"] table').first();
  await auditTableEdgePadding(page, 'Analytics Attribution (Mode)', attrTable);
  await page.screenshot({ path: `${SCREENSHOT_DIR}/table_pad_analytics_attr.png`, fullPage: false });

  const ledgerTab = page.locator('[data-testid="analytics-tab-ledger"]');
  await ledgerTab.click();
  await page.waitForSelector('table th:has-text("Date/Time")', { timeout: 15000 });
  const ledgerTable = page.locator('table').filter({ hasText: /Date\/Time/i }).first();
  await auditTableEdgePadding(page, 'Analytics Ledger', ledgerTable);
  await page.screenshot({ path: `${SCREENSHOT_DIR}/table_pad_analytics_ledger.png`, fullPage: false });

  // 3. AgentsPage: Orders Audit (including horizontal scroll check on sticky col 2 SYMBOL)
  await page.goto(`${BASE_URL}/#/agents`, { waitUntil: 'networkidle', timeout: 30000 });
  await page.waitForSelector('table th:has-text("ORDER / TIME")', { timeout: 15000 });
  const ordersTable = page.locator('table').filter({ hasText: /ORDER \/ TIME/i }).first();
  await auditTableEdgePadding(page, 'Agents Orders Audit', ordersTable, {
    checkStickyCol2: true,
  });
  await ordersTable.evaluate((t) => {
    const scroller = t.closest('.MuiTableContainer-root');
    if (scroller) scroller.scrollLeft = 220;
  });
  await page.waitForTimeout(300);
  await ordersTable.scrollIntoViewIfNeeded();
  await page.screenshot({ path: `${SCREENSHOT_DIR}/table_pad_agents_orders_scrolled.png`, fullPage: false });

  await browser.close();
  assert.strictEqual(consoleErrors.length, 0, `Unexpected console errors: ${consoleErrors.join(' | ')}`);
  console.log('[DONE] All 5 tables verified. Console errors: 0');
})();
