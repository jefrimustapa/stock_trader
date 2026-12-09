/**
 * test_orders_source_wrapping_playwright.js
 * End-to-End Playwright Verification for HOM-646:
 * Moomoo OpenD Paper Trading Orders Table SOURCE column wrapping.
 */
const { chromium } = require('playwright');
const fs = require('fs');

const TARGET_URL = process.env.TEST_URL || 'https://hom-646-stock-trader-beta.julietmike.net';
const QA_DIR = process.env.QA_DIR || '/qa';

if (!fs.existsSync(QA_DIR)) {
  fs.mkdirSync(QA_DIR, { recursive: true });
}

let totalTests = 0;
let passedTests = 0;

function assertCheck(desc, condition) {
  totalTests++;
  if (condition) {
    console.log(`  PASS [${totalTests}]: ${desc}`);
    passedTests++;
  } else {
    console.error(`  FAIL [${totalTests}]: ${desc}`);
    process.exitCode = 1;
  }
}

async function runE2E() {
  const browser = await chromium.launch({
    headless: true,
    args: ['--no-sandbox', '--disable-setuid-sandbox', '--disable-dev-shm-usage', '--ignore-certificate-errors']
  });

  try {
    const context = await browser.newContext({
      viewport: { width: 1440, height: 900 },
      ignoreHTTPSErrors: true,
    });
    const page = await context.newPage();

    const longExitSource = 'EXIT_REQUEST: Take profit target reached at $152.40 for momentum position';
    const longBuyoutSource = 'BUYOUT HARD BLOCK: Corporate buyout cash ceiling reached ($42.50 >= $41.65 threshold)';

    await page.route('**/api/agents/orders**', async (route) => {
      await route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify({
          total: 3,
          orders: [
            {
              id: 101,
              order_id: 'ORD-101',
              symbol: 'NVDA',
              source: 'AGENT_PIPELINE',
              order_side: 'BUY',
              quantity: 10,
              entry_price: 135.50,
              thesis: 'Momentum breakout above VWAP',
              stop_loss: 130.00,
              take_profit: 148.00,
              status: 'FILLED',
              created_at: '2026-12-09T10:00:00Z'
            },
            {
              id: 102,
              order_id: 'ORD-102',
              symbol: 'AAPL',
              source: longExitSource,
              order_side: 'SELL',
              quantity: 15,
              entry_price: 152.40,
              cost_price: 145.00,
              realized_pnl_usd: 111.00,
              realized_pnl_pct: 5.10,
              thesis: 'L2 Haziq exit signal',
              stop_loss: 145.00,
              take_profit: 152.40,
              status: 'FILLED',
              created_at: '2026-12-09T10:15:00Z'
            },
            {
              id: 103,
              order_id: 'ORD-103',
              symbol: 'USAS',
              source: longBuyoutSource,
              order_side: 'BUY',
              quantity: 50,
              entry_price: 42.50,
              thesis: 'Buyout ceiling check',
              status: 'REJECTED',
              created_at: '2026-12-09T10:30:00Z'
            }
          ]
        })
      });
    });

    await page.goto(`${TARGET_URL}/#/agents`, { waitUntil: 'networkidle', timeout: 30000 });
    await page.waitForTimeout(1500);

    const tableTitle = page.locator('text=Moomoo OpenD Paper Trading Orders Table');
    await tableTitle.waitFor({ state: 'visible', timeout: 15000 });
    assertCheck('Orders Table title is visible', await tableTitle.isVisible());

    const expectedHeaders = [
      'ORDER ID', 'SYMBOL', 'SOURCE', 'SIDE', 'QUANTITY', 'ORDER PRICE',
      'P/L', 'REASON / THESIS', 'STOP LOSS', 'TAKE PROFIT', 'OPEND STATUS',
      'TIMESTAMP', 'ACTION'
    ];
    for (const h of expectedHeaders) {
      const loc = page.locator('thead th', { hasText: h }).first();
      assertCheck(`Header "${h}" is attached`, (await loc.count()) > 0);
    }

    const sourceHeader = page.locator('thead th', { hasText: 'SOURCE' }).first();
    const sideHeader = page.locator('thead th', { hasText: 'SIDE' }).first();
    const sourceHeaderBox = await sourceHeader.boundingBox();
    const sideHeaderBox = await sideHeader.boundingBox();
    assertCheck(
      `SOURCE header width (${sourceHeaderBox?.width?.toFixed(1)}px) in [275, 325]px`,
      Boolean(sourceHeaderBox && sourceHeaderBox.width >= 275 && sourceHeaderBox.width <= 325)
    );
    assertCheck(
      `SIDE header follows SOURCE cleanly (gap <= 340px)`,
      Boolean(sourceHeaderBox && sideHeaderBox && (sideHeaderBox.x - sourceHeaderBox.x) <= 340)
    );

    const exitBadge = page.getByTestId(`order-source-badge-${longExitSource.toUpperCase()}`);
    await exitBadge.waitFor({ state: 'visible', timeout: 10000 });
    const exitBox = await exitBadge.boundingBox();
    assertCheck(
      `Long EXIT_REQUEST badge wraps cleanly (width=${exitBox?.width?.toFixed(1)}px in [200,320], height=${exitBox?.height?.toFixed(1)}px > 28px)`,
      Boolean(exitBox && exitBox.width >= 200 && exitBox.width <= 320 && exitBox.height > 28)
    );

    const buyoutBadge = page.getByTestId(`order-source-badge-${longBuyoutSource.toUpperCase()}`);
    await buyoutBadge.waitFor({ state: 'visible', timeout: 10000 });
    const buyoutBox = await buyoutBadge.boundingBox();
    assertCheck(
      `Long BUYOUT HARD BLOCK badge wraps cleanly (width=${buyoutBox?.width?.toFixed(1)}px in [200,320], height=${buyoutBox?.height?.toFixed(1)}px > 28px)`,
      Boolean(buyoutBox && buyoutBox.width >= 200 && buyoutBox.width <= 320 && buyoutBox.height > 28)
    );

    const agentBadge = page.getByTestId('order-source-badge-AGENT_PIPELINE');
    const agentBox = await agentBadge.boundingBox();
    assertCheck(
      `Standard AGENT_PIPELINE badge stays compact single-line (width=${agentBox?.width?.toFixed(1)}px <= 160px, height=${agentBox?.height?.toFixed(1)}px <= 36px)`,
      Boolean(agentBox && agentBox.width <= 160 && agentBox.height <= 36)
    );

    const noPageOverflow = await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth);
    assertCheck('No horizontal page overflow at 1440px viewport', noPageOverflow);

    const tableCard = tableTitle.locator('xpath=ancestor::div[contains(@class,"MuiCard-root")]').first();
    await tableCard.scrollIntoViewIfNeeded();
    await page.screenshot({ path: `${QA_DIR}/hom646_source_wrapping_verified.png`, fullPage: false });
    console.log(`  Screenshot saved to ${QA_DIR}/hom646_source_wrapping_verified.png`);
  } finally {
    await browser.close();
  }

  console.log(`\nSummary: ${passedTests}/${totalTests} checks passed`);
  if (passedTests !== totalTests) process.exit(1);
}

runE2E().catch((err) => {
  console.error('E2E Fatal Error:', err);
  process.exit(1);
});
