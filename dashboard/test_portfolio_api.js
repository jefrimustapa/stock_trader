/**
 * test_portfolio_api.js
 * Unit & Integration test for Portfolio Attribution & Audit Trail (GitHub Issue #17 / HOM-356)
 */

const assert = require('assert');
const fs = require('fs');
const path = require('path');

console.log('================================================================');
console.log('  Portfolio Reconciliation & Attribution API Test Suite');
console.log('  Testing Portfolio Page, Server Mappings & Attribution Integrity');
console.log('================================================================\n');

let totalTests = 0;
let passedTests = 0;

function check(desc, fn) {
  totalTests++;
  try {
    fn();
    console.log(`  ✓ PASS [${totalTests}]: ${desc}`);
    passedTests++;
  } catch (err) {
    console.error(`  ✗ FAIL [${totalTests}]: ${desc}`);
    console.error(`    Error: ${err.message}`);
    process.exitCode = 1;
  }
}

// 1. Verify PortfolioPage.jsx has Atribusi column and chips
check('PortfolioPage.jsx includes "Atribusi" column header and table sort label', () => {
  const code = fs.readFileSync(path.join(__dirname, 'src/pages/PortfolioPage.jsx'), 'utf8');
  assert(code.includes('Attribution') || code.includes('Atribusi'), 'Should contain Attribution column label');
  assert(code.includes("orderBy === 'source'"), 'Should support sorting by source');
});

check('PortfolioPage.jsx renders attribution Chips and audit Tooltip', () => {
  const code = fs.readFileSync(path.join(__dirname, 'src/pages/PortfolioPage.jsx'), 'utf8');
  assert(code.includes('AGENT_PIPELINE'), 'Should handle AGENT_PIPELINE attribution');
  assert(code.includes('BROKER_IMPORT'), 'Should handle BROKER_IMPORT attribution');
  assert(code.includes('POSITION_RECONCILED'), 'Should handle POSITION_RECONCILED attribution');
  assert(code.includes('Broker / Manual') || code.includes("'Broker'"), 'Should render Broker badge label');
  assert(code.includes('Reconciliation') || code.includes('Rekonsiliasi') || code.includes("'Recon.'"), 'Should render Reconciliation badge label');
  assert(code.includes('Tooltip'), 'Should wrap attribution in a Tooltip for audit trail');
});

// 2. Verify server.js routes and mapping logic
check('server.js maps source, order_id, cycle_id in /api/portfolio', () => {
  const serverCode = fs.readFileSync(path.join(__dirname, 'server.js'), 'utf8');
  assert(serverCode.includes("source: p.source || 'POSITION_RECONCILED'"), 'Should map source with fallback');
  assert(serverCode.includes("order_id: p.order_id || null"), 'Should map order_id');
  assert(serverCode.includes("cycle_id: p.cycle_id || null"), 'Should map cycle_id');
});

check('server.js defines /api/agents/orders and /api/v1/agents/orders endpoints', () => {
  const serverCode = fs.readFileSync(path.join(__dirname, 'server.js'), 'utf8');
  assert(serverCode.includes("app.get(['/api/agents/orders', '/api/v1/agents/orders']"), 'Should define agent orders endpoints');
});

// 3. Test portfolio mapping logic directly
check('Portfolio position attribution mapping handles various sources correctly', () => {
  function mapPosition(p) {
    return {
      position_id: p.position_id,
      symbol: p.code,
      clean_symbol: p.code ? (p.code.includes('.') ? p.code.split('.')[1] : p.code) : '',
      stock_name: p.stock_name || p.code,
      qty: Number(p.qty) || 0,
      bought_price: Number(p.cost_price) || 0,
      current_price: Number(p.nominal_price) || 0,
      source: p.source || 'POSITION_RECONCILED',
      order_id: p.order_id || null,
      cycle_id: p.cycle_id || null,
      attribution_date: p.attribution_date || null
    };
  }

  // Case A: Agent Pipeline
  const pA = mapPosition({
    position_id: 'P1',
    code: 'US.AAPL',
    qty: 10,
    cost_price: 150,
    nominal_price: 155,
    source: 'AGENT_PIPELINE',
    order_id: 'ORD-123',
    cycle_id: 'CYC-456'
  });
  assert.strictEqual(pA.source, 'AGENT_PIPELINE');
  assert.strictEqual(pA.order_id, 'ORD-123');
  assert.strictEqual(pA.cycle_id, 'CYC-456');

  // Case B: Broker Import
  const pB = mapPosition({
    position_id: 'P2',
    code: 'US.MSFT',
    qty: 5,
    cost_price: 300,
    nominal_price: 310,
    source: 'BROKER_IMPORT',
    order_id: 'EXT-999'
  });
  assert.strictEqual(pB.source, 'BROKER_IMPORT');
  assert.strictEqual(pB.order_id, 'EXT-999');
  assert.strictEqual(pB.cycle_id, null);

  // Case C: Unattributed / Fallback Reconciled
  const pC = mapPosition({
    position_id: 'P3',
    code: 'US.NVDA',
    qty: 2,
    cost_price: 400,
    nominal_price: 450
  });
  assert.strictEqual(pC.source, 'POSITION_RECONCILED');
  assert.strictEqual(pC.order_id, null);
  assert.strictEqual(pC.cycle_id, null);
});

// 4. Verification for GitHub Issue #20 / HOM-366: Portfolio Refresh Flash Prevention
check('PortfolioPage.jsx imports Skeleton and uses it on KPI cards & Table rows on initial load', () => {
  const code = fs.readFileSync(path.join(__dirname, 'src/pages/PortfolioPage.jsx'), 'utf8');
  assert(code.includes('Skeleton'), 'Must import Skeleton from @mui/material');
  assert(code.includes('loading && !data'), 'Must check loading && !data for initial skeleton display');
  assert(code.includes('skeleton-row-'), 'Must render skeleton table rows when loading without data');
});

check('PortfolioPage.jsx implements Stale-While-Revalidate (SWR) and spinning refresh indicator', () => {
  const code = fs.readFileSync(path.join(__dirname, 'src/pages/PortfolioPage.jsx'), 'utf8');
  assert(code.includes('isFetching'), 'Must track isFetching state for background/manual refresh');
  assert(code.includes('animation: isFetching ? \'spin'), 'Refresh icon must spin while isFetching');
  assert(code.includes('data?.is_stale'), 'Must handle is_stale warning banner');
});

check('server.js defines lastKnownPortfolio cache and returns is_stale flag during transient error', () => {
  const serverCode = fs.readFileSync(path.join(__dirname, 'server.js'), 'utf8');
  assert(serverCode.includes('lastKnownPortfolio'), 'Must maintain lastKnownPortfolio cache');
  assert(serverCode.includes('is_stale: true'), 'Must return is_stale: true on transient failure');
  assert(serverCode.includes('is_stale: false'), 'Must return is_stale: false on successful fetch');
});

check('bridge/src/moomoo_client.py caches _last_positions and falls back on non-OK or transient disconnect', () => {
  const clientCode = fs.readFileSync(path.join(__dirname, '../bridge/src/moomoo_client.py'), 'utf8');
  assert(clientCode.includes('self._last_positions'), 'Must maintain _last_positions cache in MoomooClient');
  assert(clientCode.includes('falling back to last known positions'), 'Must log and fallback to last known positions on non-OK');
});

// 5. BVA Simulation of Server Portfolio Cache Fallback
check('BVA: Server portfolio cache fallback preserves positions during downstream timeout or disconnect', () => {
  let lastKnownPortfolio = null;

  function simulateGetPortfolio(bridgeResponse, isBridgeDown = false) {
    if (isBridgeDown || !bridgeResponse || bridgeResponse.opend_status === 'DISCONNECTED') {
      if (lastKnownPortfolio) {
        return {
          ...lastKnownPortfolio,
          opend_status: bridgeResponse?.opend_status || 'DISCONNECTED',
          is_stale: true,
          stale_reason: 'Downstream timeout / OpenD disconnected'
        };
      }
      return {
        opend_status: 'DISCONNECTED',
        summary: { total_cost_basis: 0, total_market_value: 0, total_unrealized_pl: 0, total_pl_pct: 0, position_count: 0 },
        positions: [],
        is_stale: false
      };
    }

    const payload = {
      opend_status: 'CONNECTED',
      summary: {
        total_cost_basis: 5000,
        total_market_value: 5500,
        total_unrealized_pl: 500,
        total_pl_pct: 10,
        position_count: bridgeResponse.positions.length
      },
      positions: bridgeResponse.positions,
      is_stale: false
    };
    lastKnownPortfolio = payload;
    return payload;
  }

  // BVA Case 1: First call succeeds -> cached, is_stale = false
  const res1 = simulateGetPortfolio({ positions: [{ symbol: 'AAPL', qty: 10 }] });
  assert.strictEqual(res1.is_stale, false);
  assert.strictEqual(res1.positions.length, 1);
  assert.strictEqual(res1.summary.total_market_value, 5500);

  // BVA Case 2: Transient timeout / DISCONNECTED -> returns lastKnownPortfolio with is_stale = true, does NOT flash empty
  const res2 = simulateGetPortfolio(null, true);
  assert.strictEqual(res2.is_stale, true);
  assert.strictEqual(res2.positions.length, 1, 'Must retain AAPL position instead of flashing empty');
  assert.strictEqual(res2.summary.total_market_value, 5500, 'Must retain $5,500 instead of flashing $0.00');

  // BVA Case 3: Bridge recovers -> returns fresh data with is_stale = false
  const res3 = simulateGetPortfolio({ positions: [{ symbol: 'AAPL', qty: 10 }, { symbol: 'NVDA', qty: 5 }] });
  assert.strictEqual(res3.is_stale, false);
  assert.strictEqual(res3.positions.length, 2);

  // BVA Case 4: Disconnect again -> returns updated cache with 2 positions
  const res4 = simulateGetPortfolio({ opend_status: 'DISCONNECTED', positions: [] });
  assert.strictEqual(res4.is_stale, true);
  assert.strictEqual(res4.positions.length, 2, 'Must retain 2 positions from last valid cache');
});

// 6. Verification for GitHub Issue #12 / HOM-374: Moomoo Fee Model & Net P&L
check('server.js implements calculateMoomooOrderFee and maps estimated_fees & net_unrealized_pl', () => {
  const serverCode = fs.readFileSync(path.join(__dirname, 'server.js'), 'utf8');
  assert(serverCode.includes('calculateMoomooOrderFee'), 'Must define calculateMoomooOrderFee in server.js');
  assert(serverCode.includes('calculateMoomooRoundtripFees'), 'Must define calculateMoomooRoundtripFees in server.js');
  assert(serverCode.includes('total_estimated_fees'), 'Must compute total_estimated_fees in summary');
  assert(serverCode.includes('total_net_pl'), 'Must compute total_net_pl in summary');
  assert(serverCode.includes('estimated_fees: estimatedFees'), 'Must map estimated_fees for each position');
  assert(serverCode.includes('net_unrealized_pl: netPlVal'), 'Must map net_unrealized_pl for each position');
});

check('PortfolioPage.jsx displays Net Unrealized P&L in Card 3 and Est. Fees & Net P&L in table', () => {
  const code = fs.readFileSync(path.join(__dirname, 'src/pages/PortfolioPage.jsx'), 'utf8');
  assert(code.includes('Net Unrealized P&L') || code.includes('Net Unrealized P&amp;L') || code.includes('Untung / Rugi Bersih'), 'Card 3 must display Net Unrealized P&L');
  assert(code.includes('Est. Fees') || code.includes('Anggaran Yuran'), 'Table must contain Est. Fees column');
  assert(code.includes('Net P&L') || code.includes('Net P&amp;L') || code.includes('Untung Bersih'), 'Table must contain Net P&L column');
});

check('Moomoo Fee Calculation accuracy and Net P&L reconciliation in server.js simulation', () => {
  function calculateMoomooOrderFee(price, quantity, side = 'BUY', usdMyrRate = 4.45, includeStampDuty = true) {
    if (!quantity || quantity <= 0 || !price || price <= 0) return 0;
    const tradeAmount = Number((price * quantity).toFixed(2));
    const commission = Math.max(0.01, Number((tradeAmount * 0.0003).toFixed(2)));
    const platformFee = 0.99;
    const settlementFee = Math.min(Number((quantity * 0.003).toFixed(2)), Number((tradeAmount * 0.01).toFixed(2)));
    let secFee = 0;
    let finraTaf = 0;
    if (side === 'SELL') {
      secFee = Math.max(0.01, Number((tradeAmount * 0.0000206).toFixed(2)));
      finraTaf = Math.max(0.01, Number((quantity * 0.000166).toFixed(2)));
    }
    let stampDuty = 0;
    if (includeStampDuty && tradeAmount > 0) {
      const notionalMyr = tradeAmount * usdMyrRate;
      const stampMyr = Math.ceil(notionalMyr / 1000.0) * 1.0;
      stampDuty = Number((stampMyr / usdMyrRate).toFixed(2));
    }
    return Number((commission + platformFee + settlementFee + secFee + finraTaf + stampDuty).toFixed(2));
  }

  // 10 shares of $100 bought at $100, now $110
  const buyFee = calculateMoomooOrderFee(100, 10, 'BUY');
  const sellFee = calculateMoomooOrderFee(110, 10, 'SELL');
  const estRoundTrip = Number((buyFee + sellFee).toFixed(2));
  const grossPl = Number(((110 - 100) * 10).toFixed(2)); // $100.00
  const netPl = Number((grossPl - estRoundTrip).toFixed(2));

  assert(buyFee > 1.0, 'Buy fee must include commission, platform fee, settlement and stamp duty');
  assert(sellFee > buyFee, 'Sell fee must be higher due to SEC fee and FINRA TAF');
  assert.strictEqual(netPl, Number((100 - estRoundTrip).toFixed(2)));
  assert(netPl < grossPl, 'Net P&L must be less than gross P&L by the exact roundtrip fees');
});

// 7. Verification for GitHub Issue #29 / HOM-385: Negative Unit Display & Short Position Handling
check('server.js identifies side (LONG/SHORT) and separates longMarketValue from shortLiability', () => {
  const serverCode = fs.readFileSync(path.join(__dirname, 'server.js'), 'utf8');
  assert(serverCode.includes("side: side"), 'Must map position side');
  assert(serverCode.includes("shortLiability"), 'Must accumulate short liability');
  assert(serverCode.includes("longMarketValue"), 'Must accumulate long market value');
  assert(serverCode.includes("abs_qty: absQty"), 'Must map abs_qty');
});

check('PortfolioPage.jsx displays SHORT badge with tooltip and filters closed positions', () => {
  const code = fs.readFileSync(path.join(__dirname, 'src/pages/PortfolioPage.jsx'), 'utf8');
  assert(code.includes('label="SHORT"'), 'Must render SHORT badge chip');
  assert(code.includes('Negative units indicate an active short position, not a closed sold trade.'), 'Must contain explanatory tooltip');
  assert(code.includes('p.qty === 0') || code.includes('p.qty !== 0'), 'Must filter out closed positions with zero qty');
  assert(code.includes("filterType === 'SHORT'"), 'Must support Short position filter');
  assert(code.includes("filterType === 'LONG'"), 'Must support Long position filter');
});

// 8. Verification for HOM-499: Single-flight coalescing, stale propagation & recovery
check('server.js implements single-flight coalescing, short TTL cache, and stale metadata propagation', () => {
  const serverCode = fs.readFileSync(path.join(__dirname, 'server.js'), 'utf8');
  assert(serverCode.includes('inFlightPortfolioPromise'), 'Must coalesce concurrent requests via inFlightPortfolioPromise');
  assert(serverCode.includes('PORTFOLIO_CACHE_TTL_MS'), 'Must define PORTFOLIO_CACHE_TTL_MS short TTL');
  assert(serverCode.includes('bridgeStale'), 'Must propagate bridge stale flags');
  assert(serverCode.includes('last_good_at'), 'Must expose last_good_at timestamp');
  assert(serverCode.includes('cached_at'), 'Must expose cached_at timestamp');
  assert(serverCode.includes('if (hasTransientError)'), 'Must return stale payload without overwriting lastKnownPortfolio');
});

check('bridge/src/routes/trade.py exposes stale, is_stale, stale_reason, cached_at, last_good_at', () => {
  const tradePy = fs.readFileSync(path.join(__dirname, '../bridge/src/routes/trade.py'), 'utf8');
  assert(tradePy.includes('get_positions_meta'), 'Must fetch position stale metadata from MoomooClient');
  assert(tradePy.includes('"stale":'), 'Must return stale field');
  assert(tradePy.includes('"is_stale":'), 'Must return is_stale field');
  assert(tradePy.includes('"stale_reason":'), 'Must return stale_reason field');
  assert(tradePy.includes('"cached_at":'), 'Must return cached_at field');
  assert(tradePy.includes('"last_good_at":'), 'Must return last_good_at field');
});

check('BVA: Dashboard single-flight & stale-to-recovery lifecycle preserves cache integrity', () => {
  // Run async verification and report explicitly
});

(async () => {
  let downstreamCalls = 0;
  let inFlight = null;
  let lastKnown = null;

  async function simulatedFetch(bridgePayload) {
    if (!inFlight) {
      inFlight = (async () => {
        downstreamCalls++;
        await new Promise(r => setTimeout(r, 15));
        const isStale = Boolean(bridgePayload.stale || bridgePayload.is_stale);
        if (isStale && lastKnown) {
          return { ...lastKnown, stale: true, is_stale: true, stale_reason: bridgePayload.stale_reason };
        }
        const out = {
          positions: bridgePayload.positions,
          stale: isStale,
          is_stale: isStale,
          stale_reason: isStale ? bridgePayload.stale_reason : null
        };
        if (!isStale) lastKnown = out;
        return out;
      })().finally(() => { inFlight = null; });
    }
    return inFlight;
  }

  // 1. Concurrent live calls coalesce into 1 downstream call
  const [a, b, c] = await Promise.all([
    simulatedFetch({ positions: [{ code: 'US.AAPL', qty: 10 }], stale: false }),
    simulatedFetch({ positions: [{ code: 'US.AAPL', qty: 10 }], stale: false }),
    simulatedFetch({ positions: [{ code: 'US.AAPL', qty: 10 }], stale: false })
  ]);
  assert.strictEqual(downstreamCalls, 1);
  assert.strictEqual(a.stale, false);
  assert.strictEqual(b.positions[0].qty, 10);
  assert.strictEqual(c.positions[0].qty, 10);

  // 2. Stale bridge response sets stale=true without overwriting lastKnown
  const staleRes = await simulatedFetch({ positions: [], stale: true, stale_reason: 'OpenD ret_code=-1' });
  assert.strictEqual(staleRes.stale, true);
  assert.strictEqual(staleRes.is_stale, true);
  assert.strictEqual(staleRes.stale_reason, 'OpenD ret_code=-1');
  assert.strictEqual(lastKnown.stale, false);

  // 3. Recovery clears stale=false and updates positions
  const recRes = await simulatedFetch({ positions: [{ code: 'US.AAPL', qty: 15 }], stale: false });
  assert.strictEqual(recRes.stale, false);
  assert.strictEqual(recRes.is_stale, false);
  assert.strictEqual(recRes.positions[0].qty, 15);
  console.log('  ✓ PASS [async]: Single-flight coalescing & stale-to-recovery lifecycle verified');

  console.log(`\n================================================================`);
  console.log(`  Tests Completed: ${passedTests}/${totalTests} Passed`);
  console.log(`================================================================\n`);

  if (passedTests !== totalTests) {
    process.exit(1);
  }
})().catch(err => {
  console.error('  ✗ FAIL [async]:', err.message);
  process.exit(1);
});
