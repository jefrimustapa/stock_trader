const { chromium } = require('playwright');

const TARGET_URL = process.env.BETA_URL || 'http://hom-533-stock-trader-beta:3000/#/agents';
const SCREENSHOT_PATH = process.env.SCREENSHOT_PATH || '/qa/hom533_agents_buying_selling.png';

async function assertStageChips(page, expected) {
  for (const stage of ['l1', 'l2', 'l3', 'l4']) {
    const buyingChip = page.getByTestId(`stage-${stage}-buying-chip`);
    const sellingChip = page.getByTestId(`stage-${stage}-selling-chip`);
    await buyingChip.waitFor({ state: 'visible', timeout: 10000 });
    await sellingChip.waitFor({ state: 'visible', timeout: 10000 });
    const buyingText = (await buyingChip.innerText()).trim();
    const sellingText = (await sellingChip.innerText()).trim();
    if (!buyingText.startsWith(expected[stage].buying)) {
      throw new Error(`Stage ${stage} buying mismatch: expected prefix "${expected[stage].buying}", got "${buyingText}"`);
    }
    if (!sellingText.startsWith(expected[stage].selling)) {
      throw new Error(`Stage ${stage} selling mismatch: expected prefix "${expected[stage].selling}", got "${sellingText}"`);
    }
  }
}

function buildMockActivity({ tradingEnabled, pauseBuying, heldCount }) {
  const buyStatus = !tradingEnabled ? 'DISABLED' : pauseBuying ? 'PAUSED' : 'ACTIVE';
  const sellStatus = !tradingEnabled ? 'DISABLED' : heldCount > 0 ? 'ACTIVE' : 'IDLE';
  const l3SellStatus = !tradingEnabled ? 'DISABLED' : 'SKIPPED';
  const countBuy = buyStatus === 'ACTIVE' ? 2 : 0;
  const countSell = sellStatus === 'ACTIVE' ? heldCount : 0;

  return {
    status: 'OK',
    trading_enabled: tradingEnabled,
    pause_buying: pauseBuying,
    watchlist_candidates_count: 3,
    monitored_positions_count: heldCount,
    cycles: [{ cycle_id: 'e2e-cycle-1', passed_l1: 2, passed_l2: 2, passed_l3: 1, orders_placed: 1 }],
    deliberations: [],
    orders: [],
    stats: {
      total_cycles: 1,
      total_orders: 1,
      latest_candidates: 0,
      watchlist_candidates: 3,
      monitored_positions: heldCount,
      pause_buying: pauseBuying,
      trading_enabled: tradingEnabled,
    },
    stage_status: {
      l1: {
        buying: { status: buyStatus, count: countBuy, last_activity: '2026-12-06T10:00:00Z', reason: 'E2E' },
        selling: { status: sellStatus, count: countSell, last_activity: '2026-12-06T10:00:00Z', reason: 'E2E' },
      },
      l2: {
        buying: { status: buyStatus, count: countBuy, last_activity: '2026-12-06T10:00:00Z', reason: 'E2E' },
        selling: { status: sellStatus, count: countSell, last_activity: '2026-12-06T10:00:00Z', reason: 'E2E' },
      },
      l3: {
        buying: { status: buyStatus, count: countBuy, last_activity: '2026-12-06T10:00:00Z', reason: 'E2E' },
        selling: { status: l3SellStatus, count: 0, last_activity: null, reason: 'E2E' },
      },
      l4: {
        buying: { status: buyStatus, count: countBuy, last_activity: '2026-12-06T10:00:00Z', reason: 'E2E' },
        selling: { status: sellStatus, count: countSell, last_activity: '2026-12-06T10:00:00Z', reason: 'E2E' },
      },
    },
  };
}

(async () => {
  const browser = await chromium.launch({ headless: true });
  try {
    // 1. Live page verification & screenshot
    const liveContext = await browser.newContext({ viewport: { width: 1440, height: 900 } });
    const livePage = await liveContext.newPage();
    await livePage.goto(TARGET_URL, { waitUntil: 'networkidle', timeout: 30000 });
    for (const stage of ['l1', 'l2', 'l3', 'l4']) {
      await livePage.getByTestId(`stage-${stage}-buying-chip`).waitFor({ state: 'visible', timeout: 15000 });
      await livePage.getByTestId(`stage-${stage}-selling-chip`).waitFor({ state: 'visible', timeout: 15000 });
    }
    await livePage.screenshot({ path: SCREENSHOT_PATH, fullPage: true });
    console.log('[E2E] Live page L1-L4 Buying & Selling chips verified; screenshot:', SCREENSHOT_PATH);
    await liveContext.close();

    // 2. State transition matrix verification (Active -> Paused Buying -> Trading Disabled)
    const scenarios = [
      {
        name: 'Active Buying & Selling',
        state: { tradingEnabled: true, pauseBuying: false, heldCount: 2 },
        expected: {
          l1: { buying: 'ACTIVE', selling: 'ACTIVE' },
          l2: { buying: 'ACTIVE', selling: 'ACTIVE' },
          l3: { buying: 'ACTIVE', selling: 'SKIPPED' },
          l4: { buying: 'ACTIVE', selling: 'ACTIVE' },
        },
      },
      {
        name: 'Paused Buying with Held Positions',
        state: { tradingEnabled: true, pauseBuying: true, heldCount: 2 },
        expected: {
          l1: { buying: 'PAUSED', selling: 'ACTIVE' },
          l2: { buying: 'PAUSED', selling: 'ACTIVE' },
          l3: { buying: 'PAUSED', selling: 'SKIPPED' },
          l4: { buying: 'PAUSED', selling: 'ACTIVE' },
        },
      },
      {
        name: 'Paused Buying with 0 Held Positions',
        state: { tradingEnabled: true, pauseBuying: true, heldCount: 0 },
        expected: {
          l1: { buying: 'PAUSED', selling: 'IDLE' },
          l2: { buying: 'PAUSED', selling: 'IDLE' },
          l3: { buying: 'PAUSED', selling: 'SKIPPED' },
          l4: { buying: 'PAUSED', selling: 'IDLE' },
        },
      },
      {
        name: 'Trading Disabled',
        state: { tradingEnabled: false, pauseBuying: false, heldCount: 2 },
        expected: {
          l1: { buying: 'DISABLED', selling: 'DISABLED' },
          l2: { buying: 'DISABLED', selling: 'DISABLED' },
          l3: { buying: 'DISABLED', selling: 'DISABLED' },
          l4: { buying: 'DISABLED', selling: 'DISABLED' },
        },
      },
    ];

    for (const sc of scenarios) {
      const ctx = await browser.newContext({ viewport: { width: 1440, height: 900 } });
      const page = await ctx.newPage();
      await page.route('**/api/agents/activity*', (route) =>
        route.fulfill({
          status: 200,
          contentType: 'application/json',
          body: JSON.stringify(buildMockActivity(sc.state)),
        })
      );
      await page.route('**/api/agents/pause-buying*', (route) =>
        route.fulfill({
          status: 200,
          contentType: 'application/json',
          body: JSON.stringify({ pause_buying: sc.state.pauseBuying }),
        })
      );
      await page.route('**/api/trading-enabled*', (route) =>
        route.fulfill({
          status: 200,
          contentType: 'application/json',
          body: JSON.stringify({ trading_enabled: sc.state.tradingEnabled }),
        })
      );
      await page.route('**/api/screener/config*', (route) =>
        route.fulfill({
          status: 200,
          contentType: 'application/json',
          body: JSON.stringify({
            trading_enabled: sc.state.tradingEnabled,
            pause_buying: sc.state.pauseBuying,
          }),
        })
      );
      await page.goto(TARGET_URL, { waitUntil: 'networkidle', timeout: 30000 });
      await assertStageChips(page, sc.expected);
      console.log(`[E2E] Scenario PASS: ${sc.name}`);
      await ctx.close();
    }

    console.log('[E2E] All HOM-533 Playwright checks PASSED.');
  } finally {
    await browser.close();
  }
})();
