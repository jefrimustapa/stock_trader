/**
 * test_trading_enabled_api.js
 * BVA & API Test Suite for Master Trading On/Off Toggle (HOM-523).
 */

const assert = require('assert');
const http = require('http');
const { spawn } = require('child_process');
const path = require('path');
const fs = require('fs');

console.log('================================================================');
console.log('  Master Trading On/Off API & BVA Test Suite (HOM-523)          ');
console.log('================================================================\n');

const TEST_PORT = 3903;
const TEST_SHARED_DATA_DIR = path.join(__dirname, 'test_shared_data_toggle_' + Date.now());
const TEST_SERVICE_TOKEN = 'test-token-hom-523';

if (!fs.existsSync(TEST_SHARED_DATA_DIR)) {
    fs.mkdirSync(TEST_SHARED_DATA_DIR, { recursive: true });
}

let serverProcess = null;
let totalChecks = 0;
let passedChecks = 0;

function check(desc, condition) {
    totalChecks++;
    if (condition) {
        console.log(`  PASS [${totalChecks}]: ${desc}`);
        passedChecks++;
    } else {
        console.error(`  FAIL [${totalChecks}]: ${desc}`);
        process.exitCode = 1;
    }
}

function makeRequest(pathStr, method = 'GET', headers = {}, body = null) {
    return new Promise((resolve, reject) => {
        const payload = body !== null ? JSON.stringify(body) : null;
        const reqHeaders = { ...headers };
        if (payload !== null) {
            reqHeaders['Content-Type'] = 'application/json';
            reqHeaders['Content-Length'] = Buffer.byteLength(payload);
        }

        const req = http.request({
            hostname: '127.0.0.1',
            port: TEST_PORT,
            path: pathStr,
            method,
            headers: reqHeaders,
        }, (res) => {
            let data = '';
            res.on('data', chunk => { data += chunk; });
            res.on('end', () => {
                let parsed = null;
                try { parsed = JSON.parse(data); } catch (_) {}
                resolve({ status: res.statusCode, data: parsed, raw: data });
            });
        });
        req.on('error', reject);
        if (payload !== null) req.write(payload);
        req.end();
    });
}

async function waitForServer() {
    for (let i = 0; i < 30; i++) {
        try {
            const res = await makeRequest('/health');
            if (res.status === 200) return;
        } catch (_) {}
        await new Promise(r => setTimeout(r, 250));
    }
    throw new Error('Dashboard server failed to start in time');
}

async function runTests() {
    serverProcess = spawn('node', ['server.js'], {
        cwd: __dirname,
        env: {
            ...process.env,
            PORT: String(TEST_PORT),
            SHARED_DATA_DIR: TEST_SHARED_DATA_DIR,
            AUTHENTIK_CLIENT_ID: 'test-client-id',
            DISABLE_AUTHENTIK_AUTH: 'true',
            BRIDGE_SERVICE_TOKEN: TEST_SERVICE_TOKEN,
            NODE_ENV: 'test',
        },
        stdio: ['ignore', 'pipe', 'pipe'],
    });

    try {
        await waitForServer();

        // 1. Default state is ON (true)
        const getInit = await makeRequest('/api/trading-enabled');
        check('GET /api/trading-enabled returns 200', getInit.status === 200);
        check('Default trading_enabled is true', getInit.data && getInit.data.trading_enabled === true);

        const cfgInit = await makeRequest('/api/screener/config');
        check('GET /api/screener/config includes trading_enabled=true', cfgInit.status === 200 && cfgInit.data.config.trading_enabled === true);

        const statusInit = await makeRequest('/api/status');
        check('GET /api/status includes trading_enabled=true', statusInit.status === 200 && statusInit.data.trading_enabled === true);

        // 2. BVA invalid types -> 400
        for (const badBody of [{}, { enabled: 'true' }, { enabled: 1 }, { enabled: 0 }, { enabled: null }]) {
            const badRes = await makeRequest('/api/trading-enabled', 'POST', {}, badBody);
            check(`POST /api/trading-enabled rejects invalid body ${JSON.stringify(badBody)} with 400`, badRes.status === 400);
        }

        // 3. Toggle OFF (false)
        const offRes = await makeRequest('/api/trading-enabled', 'POST', {}, { enabled: false });
        check('POST /api/trading-enabled {enabled:false} returns 200', offRes.status === 200);
        check('POST /api/trading-enabled {enabled:false} returns trading_enabled=false', offRes.data && offRes.data.trading_enabled === false);

        const getOff = await makeRequest('/api/trading-enabled');
        check('GET /api/trading-enabled persists false', getOff.status === 200 && getOff.data.trading_enabled === false);

        const statusOff = await makeRequest('/api/status');
        check('GET /api/status reflects trading_enabled=false', statusOff.status === 200 && statusOff.data.trading_enabled === false);

        // 4. Toggle ON (true)
        const onRes = await makeRequest('/api/trading-enabled', 'POST', {}, { enabled: true });
        check('POST /api/trading-enabled {enabled:true} returns 200', onRes.status === 200);
        check('POST /api/trading-enabled {enabled:true} returns trading_enabled=true', onRes.data && onRes.data.trading_enabled === true);

        // 5. Audit log contains DISABLE_TRADING and ENABLE_TRADING
        const auditRes = await makeRequest('/api/screener/config/audit');
        const actions = (auditRes.data && auditRes.data.audit ? auditRes.data.audit : []).map(a => a.action);
        check('Audit log records DISABLE_TRADING', actions.includes('DISABLE_TRADING'));
        check('Audit log records ENABLE_TRADING', actions.includes('ENABLE_TRADING'));

        // 6. BLUEPRINT.md Section 9 verification
        const blueprint = fs.readFileSync(path.join(__dirname, '..', 'BLUEPRINT.md'), 'utf8');
        check('BLUEPRINT.md documents Section 9 Deployment & Operational Governance', blueprint.includes('## 9. Deployment & Operational Governance'));
        check('BLUEPRINT.md documents pre-deploy state capture & conditional restore', blueprint.includes('If trading was ON') && blueprint.includes('If trading was already OFF'));

        console.log(`\nSummary: ${passedChecks}/${totalChecks} checks passed.`);
    } finally {
        if (serverProcess) serverProcess.kill('SIGTERM');
        fs.rmSync(TEST_SHARED_DATA_DIR, { recursive: true, force: true });
    }
}

runTests().catch(err => {
    console.error('Test runner error:', err);
    process.exit(1);
});
