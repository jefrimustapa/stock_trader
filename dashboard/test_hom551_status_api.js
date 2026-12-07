/**
 * test_hom551_status_api.js
 * Unit / BVA test for GET /api/status market_status forwarding and Unavailable fallback (HOM-551).
 */

const assert = require('assert');
const http = require('http');
const { spawn } = require('child_process');
const path = require('path');
const fs = require('fs');

const TEST_PORT = 3897;
const MOCK_BRIDGE_PORT = 3898;
const TEST_SHARED_DATA_DIR = path.join(__dirname, 'test_shared_data_hom551_' + Date.now());
fs.mkdirSync(TEST_SHARED_DATA_DIR, { recursive: true });

function makeRequest(port, pathStr) {
  return new Promise((resolve, reject) => {
    const req = http.request({ hostname: '127.0.0.1', port, path: pathStr, method: 'GET' }, (res) => {
      let data = '';
      res.on('data', (chunk) => { data += chunk; });
      res.on('end', () => {
        resolve({ status: res.statusCode, data: JSON.parse(data) });
      });
    });
    req.on('error', reject);
    req.end();
  });
}

function waitForServer(port, retries = 30) {
  return new Promise((resolve, reject) => {
    const attempt = (n) => {
      http.get(`http://127.0.0.1:${port}/api/health`, (res) => {
        res.resume();
        resolve();
      }).on('error', () => {
        if (n <= 0) return reject(new Error('Server did not start'));
        setTimeout(() => attempt(n - 1), 150);
      });
    };
    attempt(retries);
  });
}

(async () => {
  let serverProc = null;
  let mockBridge = null;

  try {
    // 1. Test with mock bridge returning valid market_status
    mockBridge = http.createServer((req, res) => {
      if (req.url === '/status') {
        res.writeHead(200, { 'Content-Type': 'application/json' });
        res.end(JSON.stringify({
          service: 'mcp-bridge',
          trading_mode: 'DAY',
          opend_status: 'CONNECTED',
          market_status: {
            raw_state: 'MORNING',
            label: 'Regular',
            category: 'regular',
            is_open: true,
            source: 'moomoo_opend',
            updated_at: '2026-12-07T15:00:00+00:00',
          },
        }));
      } else {
        res.writeHead(404);
        res.end();
      }
    });
    await new Promise((r) => mockBridge.listen(MOCK_BRIDGE_PORT, '127.0.0.1', r));

    serverProc = spawn('node', [path.join(__dirname, 'server.js')], {
      env: {
        ...process.env,
        PORT: String(TEST_PORT),
        SHARED_DATA_DIR: TEST_SHARED_DATA_DIR,
        DISABLE_AUTHENTIK_AUTH: 'true',
        BRIDGE_URL: `http://127.0.0.1:${MOCK_BRIDGE_PORT}`,
        BRIDGE_SERVICE_TOKEN: 'test-token-hom551',
      },
      stdio: 'ignore',
    });

    await waitForServer(TEST_PORT);
    const okRes = await makeRequest(TEST_PORT, '/api/status');
    assert.strictEqual(okRes.status, 200);
    assert.strictEqual(okRes.data.market_status.label, 'Regular');
    assert.strictEqual(okRes.data.market_status.category, 'regular');
    assert.strictEqual(okRes.data.bridge.market_status.label, 'Regular');
    console.log('✓ PASS: GET /api/status forwards bridge market_status (top-level & bridge)');

    // 2. Stop mock bridge and verify Unavailable fallback when bridge is unreachable
    await new Promise((r) => mockBridge.close(r));
    mockBridge = null;

    const fallbackRes = await makeRequest(TEST_PORT, '/api/status');
    assert.strictEqual(fallbackRes.status, 200);
    assert.strictEqual(fallbackRes.data.market_status.label, 'Unavailable');
    assert.strictEqual(fallbackRes.data.market_status.category, 'unavailable');
    assert.strictEqual(fallbackRes.data.market_status.is_open, false);
    assert.strictEqual(fallbackRes.data.bridge.market_status.label, 'Unavailable');
    console.log('✓ PASS: GET /api/status falls back to Unavailable when bridge is unreachable');
  } finally {
    if (serverProc) serverProc.kill();
    if (mockBridge) mockBridge.close();
    fs.rmSync(TEST_SHARED_DATA_DIR, { recursive: true, force: true });
  }
})();
