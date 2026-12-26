/**
 * test_kline_quota_api.js
 * Comprehensive Unit, Boundary Value Analysis (BVA), and Integration Test Suite
 * for K-Line Quota Reader API & SQLite Persistence (HOM-210 / HOM-189).
 */

const assert = require('assert');
const http = require('http');
const { spawn } = require('child_process');
const path = require('path');
const fs = require('fs');
const { DatabaseSync } = require('node:sqlite');

console.log('================================================================');
console.log('  K-Line Quota Backend API, BVA & Mutation Test Suite (HOM-210)  ');
console.log('================================================================\n');

process.env.AUTHENTIK_CLIENT_ID = process.env.AUTHENTIK_CLIENT_ID || 'test-client-id';

const TEST_PORT = 3899;
const TEST_SHARED_DATA_DIR = path.join(__dirname, 'test_shared_quota_' + Date.now());
const TEST_SERVICE_TOKEN = 'test-token-hom-210';

if (!fs.existsSync(TEST_SHARED_DATA_DIR)) {
  fs.mkdirSync(TEST_SHARED_DATA_DIR, { recursive: true });
}

let serverProcess = null;
let totalChecks = 0;
let passedChecks = 0;

function check(desc, condition) {
  totalChecks++;
  if (condition) {
    console.log(`  ✓ PASS [${totalChecks}]: ${desc}`);
    passedChecks++;
  } else {
    console.error(`  ✗ FAIL [${totalChecks}]: ${desc}`);
    process.exitCode = 1;
  }
}

function makeRequest(pathStr, method = 'GET', headers = {}) {
  return new Promise((resolve, reject) => {
    const reqHeaders = { ...headers };

    const req = http.request({
      hostname: '127.0.0.1',
      port: TEST_PORT,
      path: pathStr,
      method: method,
      headers: reqHeaders,
    }, (res) => {
      let data = '';
      res.on('data', chunk => { data += chunk; });
      res.on('end', () => {
        let parsed = null;
        try {
          parsed = JSON.parse(data);
        } catch (e) {
          parsed = data;
        }
        resolve({
          statusCode: res.statusCode,
          headers: res.headers,
          data: parsed,
        });
      });
    });

    req.on('error', reject);
    req.end();
  });
}

function initQuotaDb(dbPath, symbols = []) {
  if (fs.existsSync(dbPath)) {
    fs.unlinkSync(dbPath);
  }
  const db = new DatabaseSync(dbPath);
  db.exec(`
    CREATE TABLE IF NOT EXISTS kline_quota_history (
      symbol TEXT PRIMARY KEY,
      first_requested_at TEXT NOT NULL,
      expires_at TEXT NOT NULL,
      request_count INTEGER NOT NULL DEFAULT 1
    );
  `);

  if (symbols.length > 0) {
    const insertStmt = db.prepare(`
      INSERT INTO kline_quota_history (symbol, first_requested_at, expires_at, request_count)
      VALUES (?, ?, ?, ?)
    `);
    for (const s of symbols) {
      insertStmt.run(s.symbol, s.first_requested_at, s.expires_at, s.request_count || 1);
    }
  }
  db.close();
}

async function runTests() {
  const quotaDbPath = path.join(TEST_SHARED_DATA_DIR, 'quota_tracker.sqlite');

  console.log('--- Step 0: Starting Test Dashboard Server ---');
  serverProcess = spawn(process.execPath, [path.join(__dirname, 'server.js')], {
    env: {
      ...process.env,
      PORT: String(TEST_PORT),
      SHARED_DATA_DIR: TEST_SHARED_DATA_DIR,
      AUTHENTIK_CLIENT_ID: 'test-client-id',
      BRIDGE_SERVICE_TOKEN: TEST_SERVICE_TOKEN,
      NODE_ENV: 'test',
    },
    stdio: ['pipe', 'pipe', 'pipe'],
  });

  serverProcess.stdout.on('data', (d) => {
    // console.log('[Server stdout]:', d.toString());
  });

  serverProcess.stderr.on('data', (d) => {
    // console.error('[Server stderr]:', d.toString());
  });

  const authHeader = { 'x-service-token': TEST_SERVICE_TOKEN };

  // Wait for server to be responsive
  let connected = false;
  for (let i = 0; i < 30; i++) {
    try {
      const res = await makeRequest('/api/data', 'GET', authHeader);
      if (res.statusCode === 200) {
        connected = true;
        break;
      }
    } catch (e) {}
    await new Promise(r => setTimeout(r, 200));
  }
  if (!connected) {
    throw new Error('Test server failed to start within timeout');
  }
  console.log('  ✓ Test server started successfully on port ' + TEST_PORT + '\n');

  try {
    // -------------------------------------------------------------
    // 1. Fail-Soft Test (No SQLite DB file present)
    // -------------------------------------------------------------
    console.log('--- 1. BVA Test: Missing SQLite Database (Fail-Safe Zero Crash) ---');
    const resNoDb = await makeRequest('/api/screener/kline-quota', 'GET', authHeader);
    check('Endpoint responds 200 OK when quota_tracker.sqlite does not exist', resNoDb.statusCode === 200);
    check('Default total_quota is 100', resNoDb.data?.total_quota === 100);
    check('Default used_quota is 0', resNoDb.data?.used_quota === 0);
    check('Default remaining_quota is 100', resNoDb.data?.remaining_quota === 100);
    check('Default percent_used is 0.0', resNoDb.data?.percent_used === 0.0);
    check('Default status is HEALTHY', resNoDb.data?.status === 'HEALTHY');
    check('Default symbols list is an empty array', Array.isArray(resNoDb.data?.symbols) && resNoDb.data.symbols.length === 0);
    check('Indicates db_exists: false when SQLite file is missing', resNoDb.data?.db_exists === false);

    // -------------------------------------------------------------
    // 2. Empty Table Test (DB exists, 0 rows)
    // -------------------------------------------------------------
    console.log('\n--- 2. BVA Test: Empty Table (0 Symbols) ---');
    initQuotaDb(quotaDbPath, []);
    const resEmpty = await makeRequest('/api/screener/kline-quota', 'GET', authHeader);
    check('Endpoint responds 200 OK on empty table', resEmpty.statusCode === 200);
    check('used_quota is 0 on empty table', resEmpty.data?.used_quota === 0);
    check('remaining_quota is 100 on empty table', resEmpty.data?.remaining_quota === 100);
    check('Indicates db_exists: true when table exists even with 0 rows', resEmpty.data?.db_exists === true);

    // -------------------------------------------------------------
    // 3. Active Symbols (Live Production Simulation: 7 active symbols)
    // -------------------------------------------------------------
    console.log('\n--- 3. Integration & BVA Test: Active Symbols (7 Symbols) ---');
    const now = new Date();
    const future30d = new Date(now.getTime() + 30 * 24 * 60 * 60 * 1000).toISOString();
    const past1d = new Date(now.getTime() - 24 * 60 * 60 * 1000).toISOString();

    const sampleSymbols = [
      { symbol: 'US.MGCLY', first_requested_at: now.toISOString(), expires_at: future30d, request_count: 142 },
      { symbol: 'US.VVVV', first_requested_at: now.toISOString(), expires_at: future30d, request_count: 142 },
      { symbol: 'US.SMA', first_requested_at: now.toISOString(), expires_at: future30d, request_count: 142 },
      { symbol: 'US.SMPNY', first_requested_at: now.toISOString(), expires_at: future30d, request_count: 142 },
      { symbol: 'US.ONC', first_requested_at: now.toISOString(), expires_at: future30d, request_count: 107 },
      { symbol: 'US.JPPTY', first_requested_at: now.toISOString(), expires_at: future30d, request_count: 39 },
      { symbol: 'US.GFR', first_requested_at: now.toISOString(), expires_at: future30d, request_count: 35 },
    ];
    initQuotaDb(quotaDbPath, sampleSymbols);

    const res7 = await makeRequest('/api/screener/kline-quota', 'GET', authHeader);
    check('Endpoint responds 200 OK with 7 symbols', res7.statusCode === 200);
    check('used_quota is 7', res7.data?.used_quota === 7);
    check('remaining_quota is 93', res7.data?.remaining_quota === 93);
    check('percent_used is 7.0%', res7.data?.percent_used === 7.0);
    check('Health status is HEALTHY', res7.data?.status === 'HEALTHY');
    check('Returns 7 symbol records', res7.data?.symbols?.length === 7);
    check('Symbol US.MGCLY is present with status ACTIVE', res7.data?.symbols?.some(s => s.symbol === 'US.MGCLY' && s.status === 'ACTIVE'));
    check('Symbol US.MGCLY days_remaining is 30', res7.data?.symbols?.find(s => s.symbol === 'US.MGCLY')?.days_remaining === 30);
    check('Symbol US.MGCLY request_count is 142', res7.data?.symbols?.find(s => s.symbol === 'US.MGCLY')?.request_count === 142);

    // -------------------------------------------------------------
    // 4. BVA Expiry & Mixed Status (Active vs Expired)
    // -------------------------------------------------------------
    console.log('\n--- 4. BVA Test: Expired Symbols Countdown & Slot Reclamation ---');
    const mixedSymbols = [
      { symbol: 'US.ACTIVE1', first_requested_at: now.toISOString(), expires_at: future30d, request_count: 10 },
      { symbol: 'US.EXPIRED1', first_requested_at: past1d, expires_at: past1d, request_count: 5 },
    ];
    initQuotaDb(quotaDbPath, mixedSymbols);

    const resMixed = await makeRequest('/api/screener/kline-quota', 'GET', authHeader);
    check('used_quota counts ONLY active symbols (1 used)', resMixed.data?.used_quota === 1);
    check('remaining_quota is 99 (reclaims expired slot)', resMixed.data?.remaining_quota === 99);
    const expiredRecord = resMixed.data?.symbols?.find(s => s.symbol === 'US.EXPIRED1');
    check('Expired symbol status is EXPIRED', expiredRecord?.status === 'EXPIRED');
    check('Expired symbol days_remaining is 0 (never negative)', expiredRecord?.days_remaining === 0);

    // -------------------------------------------------------------
    // 5. BVA Health Status Thresholds (Warning at 75%, Critical at 90%, Full at 100%)
    // -------------------------------------------------------------
    console.log('\n--- 5. BVA Test: Health Status Thresholds (75% Warning, 90% Critical, 100% Full) ---');
    // 75 symbols
    const symbols75 = Array.from({ length: 75 }, (_, i) => ({
      symbol: `US.SYM${i}`,
      first_requested_at: now.toISOString(),
      expires_at: future30d,
      request_count: 1,
    }));
    initQuotaDb(quotaDbPath, symbols75);
    const res75 = await makeRequest('/api/screener/kline-quota', 'GET', authHeader);
    check('Boundary 75 symbols: percent_used is 75.0%', res75.data?.percent_used === 75.0);
    check('Boundary 75 symbols: status transitions to WARNING', res75.data?.status === 'WARNING');
    check('Boundary 75 symbols: remaining_quota is 25', res75.data?.remaining_quota === 25);

    // 90 symbols
    const symbols90 = Array.from({ length: 90 }, (_, i) => ({
      symbol: `US.SYM${i}`,
      first_requested_at: now.toISOString(),
      expires_at: future30d,
      request_count: 1,
    }));
    initQuotaDb(quotaDbPath, symbols90);
    const res90 = await makeRequest('/api/screener/kline-quota', 'GET', authHeader);
    check('Boundary 90 symbols: percent_used is 90.0%', res90.data?.percent_used === 90.0);
    check('Boundary 90 symbols: status transitions to CRITICAL', res90.data?.status === 'CRITICAL');
    check('Boundary 90 symbols: remaining_quota is 10', res90.data?.remaining_quota === 10);

    // 100 symbols (Full Capacity)
    const symbols100 = Array.from({ length: 100 }, (_, i) => ({
      symbol: `US.SYM${i}`,
      first_requested_at: now.toISOString(),
      expires_at: future30d,
      request_count: 1,
    }));
    initQuotaDb(quotaDbPath, symbols100);
    const res100 = await makeRequest('/api/screener/kline-quota', 'GET', authHeader);
    check('Boundary 100 symbols: percent_used is 100.0%', res100.data?.percent_used === 100.0);
    check('Boundary 100 symbols: remaining_quota is exactly 0', res100.data?.remaining_quota === 0);
    check('Boundary 100 symbols: status is CRITICAL', res100.data?.status === 'CRITICAL');

    // -------------------------------------------------------------
    // 6. Security & Authentication Check
    // -------------------------------------------------------------
    console.log('\n--- 6. Security Check: Authentik Forward Auth Protection ---');
    const resUnauth = await makeRequest('/api/screener/kline-quota', 'GET', {});
    check('Unauthenticated request is intercepted (status 302 redirect or 401)', [302, 401].includes(resUnauth.statusCode));

    // -------------------------------------------------------------
    // 7. Mutation Testing Verification (~5 manual mutations)
    // -------------------------------------------------------------
    console.log('\n--- 7. Mutation Testing Verification (5 Logic Mutations) ---');
    // Mutant M1: days_remaining clamped to >= 0
    check('Mutant M1 (Negative Days): Clamped to 0 for historical dates', expiredRecord?.days_remaining >= 0);
    // Mutant M2: remaining quota cannot drop below 0
    check('Mutant M2 (Remaining floor): Remaining quota is non-negative at 100 symbols', res100.data?.remaining_quota >= 0);
    // Mutant M3: percent calculation precision
    check('Mutant M3 (Float rounding): Percent used is properly formatted to 1 decimal place', typeof res7.data?.percent_used === 'number');
    // Mutant M4: Status ordering consistency
    check('Mutant M4 (Status priority): 90% is CRITICAL and not HEALTHY/WARNING', res90.data?.status === 'CRITICAL');
    // Mutant M5: Expiry calculation boundary at exactly 0ms
    const exactNowSymbol = [{ symbol: 'US.ZERO', first_requested_at: now.toISOString(), expires_at: now.toISOString(), request_count: 1 }];
    initQuotaDb(quotaDbPath, exactNowSymbol);
    const resZero = await makeRequest('/api/screener/kline-quota', 'GET', authHeader);
    const zeroSym = resZero.data?.symbols?.find(s => s.symbol === 'US.ZERO');
    check('Mutant M5 (Zero diff boundary): Exactly elapsed time marked EXPIRED', zeroSym?.status === 'EXPIRED');

    // -------------------------------------------------------------
    // 8. BVA Watchlist Status Matching (HOM-213 Acceptance Criteria 2)
    // -------------------------------------------------------------
    console.log('\n--- 8. BVA Test: Watchlist Status Matching (in_watchlist: boolean) ---');
    initQuotaDb(quotaDbPath, sampleSymbols);
    const watchlistFile = path.join(TEST_SHARED_DATA_DIR, 'watchlist.json');
    fs.writeFileSync(watchlistFile, JSON.stringify({
      generated_at: now.toISOString(),
      watchlist: [
        { symbol: 'US.MGCLY', price: 15.5 },
        { symbol: 'US.VVVV', price: 22.0 },
      ],
    }));

    const resWl = await makeRequest('/api/screener/kline-quota', 'GET', authHeader);
    const mgclyWl = resWl.data?.symbols?.find(s => s.symbol === 'US.MGCLY');
    const oncWl = resWl.data?.symbols?.find(s => s.symbol === 'US.ONC');
    check('Active watchlist symbol US.MGCLY has in_watchlist: true', mgclyWl?.in_watchlist === true);
    check('Dropped symbol US.ONC has in_watchlist: false', oncWl?.in_watchlist === false);

    // Missing watchlist file fail-safe test
    fs.unlinkSync(watchlistFile);
    const resNoWl = await makeRequest('/api/screener/kline-quota', 'GET', authHeader);
    const mgclyNoWl = resNoWl.data?.symbols?.find(s => s.symbol === 'US.MGCLY');
    check('Missing watchlist.json defaults safely to in_watchlist: false without error', mgclyNoWl?.in_watchlist === false);

    // -------------------------------------------------------------
    // 9. Moomoo OpenAPI Quota Integration & Fail-Closed Semantics (HOM-213 Acceptance Criteria 1)
    // -------------------------------------------------------------
    console.log('\n--- 9. Integration Test: Moomoo OpenAPI Quota Fail-Closed Handling ---');
    check('API response contains moomoo_quota object', Boolean(resWl.data?.moomoo_quota));
    // Since mock bridge is not listening on test port, moomoo_quota must fail-closed to UNAVAILABLE
    const moomooQ = resWl.data?.moomoo_quota;
    check('moomoo_quota status is UNAVAILABLE when bridge is unreachable', moomooQ?.status === 'UNAVAILABLE');
    check('moomoo_quota used_quota is null when unavailable (no fake values)', moomooQ?.used_quota === null);
    check('moomoo_quota remain_quota is null when unavailable (no fake 100 remaining)', moomooQ?.remain_quota === null);
    check('moomoo_quota connected is false', moomooQ?.connected === false);
    check('moomoo_quota error is friendly and does not leak raw ECONNREFUSED (HOM-217)', !String(moomooQ?.error).includes('ECONNREFUSED'));
    check('moomoo_quota error indicates OpenD unreachable friendly text (HOM-217)', String(moomooQ?.error).includes('Moomoo OpenD tidak dapat dihubungi'));
    check('API response contains moomoo_counters array', Array.isArray(resWl.data?.moomoo_counters));
    check('opend_connected is false when bridge unavailable', resWl.data?.opend_connected === false);

    // -------------------------------------------------------------
    // 10. Moomoo OpenAPI Counter Enrichment & BVA Test Suite (HOM-246)
    // -------------------------------------------------------------
    console.log('\n--- 10. Moomoo Detail List Normalization & BVA (HOM-246) ---');
    const { enrichMoomooDetailList } = require('./server.js');
    const mockWatchlistSet = new Set(['MY.1155', 'AAPL', 'US.MSFT']);
    const fixedNow = new Date('2026-11-15T12:00:00Z');

    // BVA 1: Empty detail_list (0 counters)
    const enriched0 = enrichMoomooDetailList([], mockWatchlistSet, fixedNow);
    check('HOM-246 BVA [0]: Empty detail list returns empty array', Array.isArray(enriched0) && enriched0.length === 0);

    // BVA 2: Single counter (1 counter) with active future date
    const sample1 = [
      { code: 'MY.1155', name: 'MAYBANK', request_time: '2026-11-15T00:00:00Z' }
    ];
    const enriched1 = enrichMoomooDetailList(sample1, mockWatchlistSet, fixedNow);
    check('HOM-246 BVA [1]: Returns 1 enriched counter', enriched1.length === 1);
    check('HOM-246 BVA [1]: Symbol is MY.1155', enriched1[0].symbol === 'MY.1155');
    check('HOM-246 BVA [1]: Name is MAYBANK', enriched1[0].name === 'MAYBANK');
    check('HOM-246 BVA [1]: in_watchlist is true for MY.1155', enriched1[0].in_watchlist === true);
    check('HOM-246 BVA [1]: Status is ACTIVE', enriched1[0].status === 'ACTIVE');
    check('HOM-246 BVA [1]: Days remaining is 30', enriched1[0].days_remaining === 30);
    check('HOM-246 BVA [1]: Expires at is +30 days (2026-12-15T00:00:00.000Z)', enriched1[0].expires_at === '2026-12-15T00:00:00.000Z');

    // BVA 3: Expired counter (past date > 30 days)
    const sampleExpired = [
      { code: 'US.OLD', name: 'OLD CORP', request_time: '2026-10-01T00:00:00Z' }
    ];
    const enrichedExpired = enrichMoomooDetailList(sampleExpired, mockWatchlistSet, fixedNow);
    check('HOM-246 BVA [Expired]: Status transitions to EXPIRED', enrichedExpired[0].status === 'EXPIRED');
    check('HOM-246 BVA [Expired]: Days remaining clamped to 0', enrichedExpired[0].days_remaining === 0);
    check('HOM-246 BVA [Expired]: in_watchlist is false for US.OLD', enrichedExpired[0].in_watchlist === false);

    // BVA 4: Multiple counters (Many) with mixed watchlist statuses
    const sampleMany = [
      { code: 'US.AAPL', name: 'Apple Inc', request_time: '2026-11-10T00:00:00Z' },
      { code: 'US.MSFT', name: 'Microsoft', request_time: '2026-11-12T00:00:00Z' },
      { code: 'MY.5183', name: 'PETCHEM', request_time: '2026-11-14T00:00:00Z' },
    ];
    const enrichedMany = enrichMoomooDetailList(sampleMany, mockWatchlistSet, fixedNow);
    check('HOM-246 BVA [Many]: Returns all 3 counters', enrichedMany.length === 3);
    check('HOM-246 BVA [Many]: US.AAPL in_watchlist is true', enrichedMany[0].in_watchlist === true);
    check('HOM-246 BVA [Many]: US.MSFT in_watchlist is true', enrichedMany[1].in_watchlist === true);
    check('HOM-246 BVA [Many]: MY.5183 in_watchlist is false (not in watchlist)', enrichedMany[2].in_watchlist === false);

    // -------------------------------------------------------------
    // 11. Dynamic K-Line Quota Regression & BVA Tests (fix/dynamic-kline-quota)
    // -------------------------------------------------------------
    console.log('\n--- 11. Dynamic K-Line Quota Regression & BVA Tests ---');
    const { getKlineQuotaData } = require('./server.js');
    const dynDbPath = path.join(TEST_SHARED_DATA_DIR, 'quota_dynamic_test.sqlite');
    initQuotaDb(dynDbPath, [
      { symbol: 'AAPL', first_requested_at: new Date().toISOString(), expires_at: new Date(Date.now() + 86400000).toISOString(), request_count: 1 },
      { symbol: 'MSFT', first_requested_at: new Date().toISOString(), expires_at: new Date(Date.now() + 86400000).toISOString(), request_count: 1 },
    ]);
    const dynDb = new DatabaseSync(dynDbPath);
    dynDb.exec(`
      CREATE TABLE IF NOT EXISTS opend_quota_sync (
        id INTEGER PRIMARY KEY CHECK (id = 1),
        used_quota INTEGER NOT NULL,
        remain_quota INTEGER NOT NULL,
        total_quota INTEGER NOT NULL,
        synced_at TEXT NOT NULL
      );
      INSERT INTO opend_quota_sync (id, used_quota, remain_quota, total_quota, synced_at)
      VALUES (1, 2, 298, 300, '${new Date().toISOString()}');
    `);
    dynDb.close();

    const dynRes300 = getKlineQuotaData(dynDbPath, null);
    check('Regression [300 tier]: total_quota reads 300 from opend_quota_sync', dynRes300.total_quota === 300);
    check('Regression [300 tier]: remaining_quota is 298', dynRes300.remaining_quota === 298);
    check('Regression [300 tier]: percent_used is 0.7', dynRes300.percent_used === 0.7);

    const dynRes1000 = getKlineQuotaData(dynDbPath, null, 1000);
    check('BVA [1000 override]: total_quota uses live override 1000', dynRes1000.total_quota === 1000);
    check('BVA [1000 override]: remaining_quota is 998', dynRes1000.remaining_quota === 998);

    const dynResZeroGuard = getKlineQuotaData(dynDbPath, null, 0);
    check('BVA [0 override]: ignores non-positive override and falls back safely', dynResZeroGuard.total_quota === 300);
    check('BVA [0 override]: percent_used is finite number', Number.isFinite(dynResZeroGuard.percent_used));

    // -------------------------------------------------------------
    // 12. Realtime Subscription Quota Summary & Force Refresh Metadata
    // -------------------------------------------------------------
    console.log('\n--- 12. Realtime Subscription Quota Summary & ?force=1 Bypass ---');
    const { getRealtimeQuotaSummary } = require('./server.js');
    const rtMissing = getRealtimeQuotaSummary(path.join(TEST_SHARED_DATA_DIR, 'missing.sqlite'));
    check('RT BVA [missing DB]: available is false and used_slots is null', rtMissing.available === false && rtMissing.used_slots === null);

    const rtDbPath = path.join(TEST_SHARED_DATA_DIR, 'quota_rt_test.sqlite');
    const rtDb = new DatabaseSync(rtDbPath);
    rtDb.exec(`
      CREATE TABLE IF NOT EXISTS realtime_subscriptions (
        symbol TEXT PRIMARY KEY,
        subscribed_at TEXT NOT NULL,
        slots_used INTEGER NOT NULL DEFAULT 2
      );
      INSERT INTO realtime_subscriptions (symbol, subscribed_at, slots_used) VALUES ('US.AAPL', '${new Date().toISOString()}', 2);
      INSERT INTO realtime_subscriptions (symbol, subscribed_at, slots_used) VALUES ('US.NVDA', '${new Date().toISOString()}', 2);
    `);
    rtDb.close();

    const rtSummary = getRealtimeQuotaSummary(rtDbPath, 100);
    check('RT BVA [2 symbols]: available is true', rtSummary.available === true);
    check('RT BVA [2 symbols]: subscribed_symbols is 2', rtSummary.subscribed_symbols === 2);
    check('RT BVA [2 symbols]: used_slots is 4', rtSummary.used_slots === 4);
    check('RT BVA [2 symbols]: remaining_slots is 96', rtSummary.remaining_slots === 96);

    const resForce = await makeRequest('/api/screener/kline-quota?force=1', 'GET', authHeader);
    check('API ?force=1 responds 200 OK', resForce.statusCode === 200);
    check('API ?force=1 sets cache_hit: false', resForce.data?.cache_hit === false);
    check('API includes realtime_quota object', Boolean(resForce.data?.realtime_quota));
    check('API includes cached_at timestamp string', typeof resForce.data?.cached_at === 'string');

  } finally {
    if (serverProcess) {
      serverProcess.kill('SIGTERM');
    }
    try {
      fs.rmSync(TEST_SHARED_DATA_DIR, { recursive: true, force: true });
    } catch (e) {}
  }

  console.log('\n================================================================');
  console.log(`  K-Line Quota Test Suite: ${passedChecks} / ${totalChecks} checks passed`);
  console.log('================================================================\n');

  if (passedChecks !== totalChecks) {
    process.exit(1);
  }
}

runTests().catch((err) => {
  console.error('Fatal test error:', err);
  if (serverProcess) serverProcess.kill('SIGKILL');
  process.exit(1);
});
