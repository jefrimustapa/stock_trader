/**
 * test_hom658_orders_table_playwright.js
 * End-to-End Playwright Verification for HOM-658:
 * Manual Moomoo BROKER_IMPORT order rendering (dealt_qty, dealt_avg_price, timezone-aware created_at).
 */
const { chromium } = require('playwright');
const fs = require('fs');

const TARGET_URL = process.env.TEST_URL || 'https://hom658-stock-trader-beta.julietmike.net';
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

    const expectedCreatedAt = '2026-12-08T10:30:00-05:00';
    const expectedFormattedDate = new Date(expectedCreatedAt).toLocaleString();

    await page.route('**/api/agents/orders**', async (route) => {
      await route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify({
          total: 2,
          orders: [
            {
              id: 201,
              order_id: 'HIST-777',
              client_order_id: 'BROKER-HIST-777',
              symbol: 'US.TSLA',
              source: 'BROKER_IMPORT',
              order_side: 'BUY',
              quantity: 10,
              dealt_qty: 10,
              entry_price: 248.75,
              dealt_avg_price: 248.75,
              acc_id: '1002',
              stop_loss_price: 237.50,
              take_profit_price: 286.00,
              status: 'FILLED',
              message: 'Imported from OpenD broker order HIST-777',
              created_at: expectedCreatedAt,
            },
            {
              id: 202,
              order_id: 'ACT-778',
              client_order_id: 'BROKER-ACT-778',
              symbol: 'US.AAPL',
              source: 'BROKER_IMPORT',
              order_side: 'BUY',
              quantity: 20,
              dealt_qty: 8,
              entry_price: 185.00,
              dealt_avg_price: 184.25,
              acc_id: '1001',
              stop_loss_price: 176.68,
              take_profit_price: 212.75,
              status: 'SUBMITTED',
              message: 'Imported from OpenD broker order ACT-778',
              created_at: '2026-12-09 14:15:00',
            }
          ]
        })
      });
    });

    await page.goto(`${TARGET_URL}/#/agents`, { waitUntil: 'networkidle', timeout: 30000 });
    await page.waitForTimeout(1500);

    await page.waitForSelector('[data-testid="order-source-badge-BROKER_IMPORT"]', { timeout: 15000 });
    const bodyText = await page.innerText('body');

    assertCheck('Historical BROKER_IMPORT order symbol US.TSLA is visible', bodyText.includes('TSLA'));
    assertCheck('Filled qty "Filled: 10 / 10" is rendered', bodyText.includes('Filled: 10 / 10'));
    assertCheck('Partial filled qty "Filled: 8 / 20" is rendered', bodyText.includes('Filled: 8 / 20'));
    assertCheck('Execution price "Exec: $248.75" is rendered', bodyText.includes('Exec: $248.75'));
    assertCheck('Partial execution price "Exec: $184.25" is rendered', bodyText.includes('Exec: $184.25'));
    assertCheck('Formatted timezone-aware timestamp is rendered (no Invalid Date)', !bodyText.includes('Invalid Date') && bodyText.includes(expectedFormattedDate));

    await page.screenshot({ path: `${QA_DIR}/hom658_orders_table_e2e.png`, fullPage: true });
    console.log(`Screenshot saved to ${QA_DIR}/hom658_orders_table_e2e.png`);
    console.log(`\nSummary: ${passedTests}/${totalTests} checks passed.`);
  } finally {
    await browser.close();
  }
}

runE2E().catch((err) => {
  console.error('E2E failed:', err);
  process.exit(1);
});
