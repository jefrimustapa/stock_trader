/**
 * test_danial_card_playwright.js
 * E2E Playwright Verification for Danial (L3) Card & Thesis Modal on AgentsPage (HOM-481)
 * Tests:
 * 1. danial == null -> NO AUDIT DATA chip + empty-state table row + fallback notes
 * 2. danial.skipped == true -> MONITORING / SKIPPED chip + empty-state row + Thesis Modal status
 * 3. danial without rule_checks + rejection_reason ('QA_GATE') -> REJECTED + QA_GATE fallback
 * 4. danial passed == true with 14 rule_checks -> 14/14 PASSED + 14 rows
 */

const { chromium } = require('playwright');

const TARGET_URL = process.env.TEST_URL || 'https://hom-481-stock-trader-beta.julietmike.net';
const SCREENSHOT_DIR = process.env.SCREENSHOT_DIR || '/qa';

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

function buildMockActivity(deliberations, orders = []) {
  return {
    latest_cycle: {
      cycle_id: 'cycle-hom481-test',
      created_at: '2026-12-04T13:00:00Z',
      status: 'COMPLETED_NO_ORDERS',
      total_candidates: deliberations.length,
    },
    deliberations,
    orders,
    total_orders: orders.length,
    active_positions_count: 1,
  };
}

function makeDelib(symbol, danial, stage = 'ACTIVE_WATCH', decision = 'HOLD_POSITION_MAINTAINED') {
  return {
    symbol,
    stage_reached: stage,
    final_decision: decision,
    tariq: { agent: 'Tariq', passed: true, s_tech: 78, wyckoff_phase: 'MARKUP', notes: 'Strong trend' },
    nawwar: { agent: 'Nawwar', passed: true, sentiment_label: 'BULLISH', s_sent_norm: 85, notes: 'Positive news' },
    haziq: { agent: 'Haziq', passed: true, s_total: 80.45, allocated_shares: 10, notes: 'Hold position' },
    danial,
  };
}

async function runSuite() {
  const browser = await chromium.launch({
    headless: true,
    args: ['--no-sandbox', '--disable-setuid-sandbox', '--ignore-certificate-errors'],
  });

  try {
    const context = await browser.newContext({
      viewport: { width: 1280, height: 900 },
      ignoreHTTPSErrors: true,
    });
    const page = await context.newPage();
    const consoleErrors = [];
    page.on('console', (msg) => {
      if (msg.type() === 'error') consoleErrors.push(msg.text());
    });

    // -------------------------------------------------------------------------
    // Case 1: danial.skipped == true (MONITORING_ONLY) + Thesis Modal
    // -------------------------------------------------------------------------
    console.log('--- Case 1: danial.skipped == true (MONITORING_ONLY) ---');
    const skippedDanial = {
      agent: 'Danial',
      role: 'L3 Risk & Compliance Officer',
      symbol: 'US.NVDA',
      trading_mode: 'SWING',
      passed: null,
      skipped: true,
      status: 'MONITORING_ONLY',
      rejection_reason: null,
      rule_checks: [],
      notes: '[SWING] L3 Danial Audit skipped (Monitoring Only — ACTIVE_WATCH): Existing position held without scale-in.',
    };
    const mockOrder = {
      order_id: 48101,
      client_order_id: 'ORD-HOM481-1',
      symbol: 'US.NVDA',
      order_side: 'SELL',
      quantity: 10,
      entry_price: 140.0,
      status: 'SUBMITTED',
      created_at: '2026-12-04T13:00:00Z',
      thesis_detail: {
        tariq: { s_tech: 78, wyckoff_phase: 'MARKUP', notes: 'Technicals OK' },
        nawwar: { sentiment_label: 'BULLISH', s_sent_norm: 85, notes: 'Sentiment OK' },
        danial: skippedDanial,
      },
    };

    await page.route('**/api/agents/activity*', async (route) => {
      await route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify(buildMockActivity([makeDelib('US.NVDA', skippedDanial)], [mockOrder])),
      });
    });

    await page.goto(`${TARGET_URL}/#/agents`, { waitUntil: 'networkidle', timeout: 30000 });
    await page.waitForSelector('text=Danial (L3 Risk & Compliance Officer)', { timeout: 15000 });

    const skippedText = await page.innerText('body');
    assertCheck('Skipped state shows MONITORING / SKIPPED badge', skippedText.includes('MONITORING / SKIPPED'));
    assertCheck('Skipped state does NOT show PASSED badge on Danial card', !skippedText.includes('PASSED') && skippedText.includes('L3 Danial Risk Audit skipped'));
    assertCheck('Skipped state shows descriptive notes', skippedText.includes('L3 Danial Audit skipped (Monitoring Only'));

    await page.screenshot({ path: `${SCREENSHOT_DIR}/hom481_danial_skipped.png`, fullPage: false });

    // Open Thesis Modal for the order
    const viewBtn = page.locator('button:has-text("Lihat"), button:has-text("Thesis"), button[aria-label*="thesis" i]').first();
    if (await viewBtn.count() > 0) {
      await viewBtn.click();
      await page.waitForTimeout(500);
      const modalText = await page.innerText('body');
      assertCheck('Thesis Modal shows MONITORING / SKIPPED instead of FAILED', modalText.includes('MONITORING / SKIPPED'));
      const closeBtn = page.locator('button:has-text("Tutup"), button:has-text("Close")').first();
      if (await closeBtn.count() > 0) await closeBtn.click();
    }

    await page.unroute('**/api/agents/activity*');

    // -------------------------------------------------------------------------
    // Case 2: danial == null (legacy SQLite null row)
    // -------------------------------------------------------------------------
    console.log('--- Case 2: danial == null ---');
    await page.route('**/api/agents/activity*', async (route) => {
      await route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify(buildMockActivity([makeDelib('US.AAPL', null)])),
      });
    });

    await page.reload({ waitUntil: 'networkidle', timeout: 30000 });
    await page.waitForSelector('text=Danial (L3 Risk & Compliance Officer)', { timeout: 15000 });
    const nullText = await page.innerText('body');
    assertCheck('Null danial shows NO AUDIT DATA badge', nullText.includes('NO AUDIT DATA'));
    assertCheck('Null danial shows empty-state table row', nullText.includes('No L3 compliance audit data available'));
    assertCheck('Null danial shows fallback notes', nullText.includes('No L3 Danial audit data recorded'));
    await page.screenshot({ path: `${SCREENSHOT_DIR}/hom481_danial_null.png`, fullPage: false });
    await page.unroute('**/api/agents/activity*');

    // -------------------------------------------------------------------------
    // Case 3: danial without rule_checks + rejection_reason fallback ('QA_GATE')
    // -------------------------------------------------------------------------
    console.log('--- Case 3: danial without rule_checks + QA_GATE fallback ---');
    const qaGateDanial = {
      agent: 'Danial',
      role: 'L3 Risk & Compliance Officer',
      symbol: 'US.TSLA',
      passed: false,
      rejection_reason: 'QA_GATE',
      rule_checks: [],
      notes: null,
    };
    await page.route('**/api/agents/activity*', async (route) => {
      await route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify(buildMockActivity([makeDelib('US.TSLA', qaGateDanial, 'L3_RISK', 'REJECTED_DANIAL_HARD_RULES (QA_GATE)')])),
      });
    });

    await page.reload({ waitUntil: 'networkidle', timeout: 30000 });
    await page.waitForSelector('text=Danial (L3 Risk & Compliance Officer)', { timeout: 15000 });
    const qaGateText = await page.innerText('body');
    assertCheck('QA_GATE state shows REJECTED badge', qaGateText.includes('REJECTED'));
    assertCheck('QA_GATE state shows empty-state row with QA_GATE', qaGateText.includes('Rejected without rule breakdown: QA_GATE'));
    assertCheck('QA_GATE state shows rejection_reason fallback in notes', qaGateText.includes('QA_GATE'));
    await page.screenshot({ path: `${SCREENSHOT_DIR}/hom481_danial_qa_gate.png`, fullPage: false });
    await page.unroute('**/api/agents/activity*');

    // -------------------------------------------------------------------------
    // Case 4: danial passed == true with 14 rule_checks (dynamic count)
    // -------------------------------------------------------------------------
    console.log('--- Case 4: danial passed == true with 14 rule_checks ---');
    const passedDanial = {
      agent: 'Danial',
      role: 'L3 Risk & Compliance Officer',
      symbol: 'US.MSFT',
      passed: true,
      rule_checks: Array.from({ length: 14 }, (_, idx) => ({
        rule: `Check ${idx + 1}`,
        passed: true,
        detail: 'OK',
      })),
      notes: 'Danial Risk Audit: PASSED 14/14 checks.',
    };
    await page.route('**/api/agents/activity*', async (route) => {
      await route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify(buildMockActivity([makeDelib('US.MSFT', passedDanial, 'L4_DISPATCH', 'APPROVED_FOR_EXECUTION')])),
      });
    });

    await page.reload({ waitUntil: 'networkidle', timeout: 30000 });
    await page.waitForSelector('text=Danial (L3 Risk & Compliance Officer)', { timeout: 15000 });
    const passedText = await page.innerText('body');
    assertCheck('Passed state shows 14/14 PASSED badge', passedText.includes('14/14 PASSED'));
    assertCheck('Passed state renders Danial Risk Audit Matrix', passedText.includes('Danial Risk Audit Matrix'));
    assertCheck('Passed state renders Check 1..Check 14', passedText.includes('Check 1') && passedText.includes('Check 14'));
    await page.unroute('**/api/agents/activity*');

    // -------------------------------------------------------------------------
    // Case 5: danial passed == true with empty rule_checks -> PASSED (no 0/0 or 8/8)
    // -------------------------------------------------------------------------
    console.log('--- Case 5: danial passed == true with empty rule_checks ---');
    const emptyPassedDanial = {
      agent: 'Danial',
      role: 'L3 Risk & Compliance Officer',
      symbol: 'US.AAPL',
      passed: true,
      rule_checks: [],
      notes: 'Passed Danial Risk Audit.',
    };
    await page.route('**/api/agents/activity*', async (route) => {
      await route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify(buildMockActivity([makeDelib('US.AAPL', emptyPassedDanial, 'L4_DISPATCH', 'APPROVED_FOR_EXECUTION')])),
      });
    });
    await page.reload({ waitUntil: 'networkidle', timeout: 30000 });
    await page.waitForSelector('text=Danial (L3 Risk & Compliance Officer)', { timeout: 15000 });
    const emptyPassedText = await page.innerText('body');
    assertCheck('Empty rule_checks shows PASSED without 0/0 or 8/8', emptyPassedText.includes('PASSED') && !emptyPassedText.includes('0/0') && !emptyPassedText.includes('8/8'));

    if (consoleErrors.length > 0) {
      console.log('  Console errors:', JSON.stringify(consoleErrors));
    }
    assertCheck(`Zero console errors (got ${consoleErrors.length})`, consoleErrors.length === 0);

    console.log(`\nSummary: ${passedTests}/${totalTests} checks passed.`);
  } finally {
    await browser.close();
  }
}

runSuite().catch((err) => {
  console.error('Playwright suite error:', err);
  process.exit(1);
});
