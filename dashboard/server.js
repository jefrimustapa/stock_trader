const express = require('express');
const fs = require('fs');
const path = require('path');
const crypto = require('crypto');
const jwt = require('jsonwebtoken');
const axios = require('axios');

const app = express();
const port = process.env.PORT || 3000;

app.use(express.json());
app.use(express.text({ type: ['text/plain', 'text/*'] }));
app.use(express.urlencoded({ extended: true }));

const SHARED_DATA_DIR = process.env.SHARED_DATA_DIR || '/app/shared_data';
const AUTHENTIK_CLIENT_ID = (process.env.AUTHENTIK_CLIENT_ID || '').trim();
const AUTHENTIK_ISSUER_URL = (process.env.AUTHENTIK_ISSUER_URL || 'https://auth.julietmike.net/application/o/stock-trader/').trim();
const AUTHENTIK_JWKS_URL = (process.env.AUTHENTIK_JWKS_URL || 'https://auth.julietmike.net/application/o/stock-trader/jwks/').trim();
const AUTHENTIK_LOGIN_URL = (process.env.AUTHENTIK_LOGIN_URL || 'https://auth.julietmike.net/flows/-/default/authentication/').trim();

// Authentik SSO logout endpoint: defaults to Authentik dedicated stock-trader invalidation flow (HOM-156, HOM-158, HOM-159, HOM-160).
// In Authentik, using the dedicated stock-trader-invalidation-flow ensures that after session invalidation,
// the user is directed back to the stock-trader application flow instead of being dumped at Authentik's /if/user/ portal.
const DEFAULT_AUTHENTIK_LOGOUT_URL = 'https://auth.julietmike.net/if/flow/stock-trader-invalidation-flow/';

let rawLogoutUrl = (process.env.AUTHENTIK_LOGOUT_URL || DEFAULT_AUTHENTIK_LOGOUT_URL).trim();
// If configured with legacy default invalidation flow, normalize to stock-trader-invalidation-flow
if (rawLogoutUrl.includes('/flows/-/default/invalidation') || rawLogoutUrl.includes('/if/flow/default-invalidation-flow')) {
    rawLogoutUrl = DEFAULT_AUTHENTIK_LOGOUT_URL;
}
const AUTHENTIK_LOGOUT_URL = rawLogoutUrl;
const FORWARD_AUTH_SECRET = (process.env.FORWARD_AUTH_SECRET || '').trim();
const BRIDGE_SERVICE_TOKEN = (process.env.BRIDGE_SERVICE_TOKEN || '').trim();
const BRIDGE_URL = (process.env.BRIDGE_URL || 'http://mcp-bridge:8000').trim();

// Fail-fast startup validation: AUTHENTIK_CLIENT_ID is mandatory unless disabled for beta testing
if (!AUTHENTIK_CLIENT_ID && process.env.DISABLE_AUTHENTIK_AUTH !== 'true') {
    console.error('[Dashboard Error] FATAL: Missing AUTHENTIK_CLIENT_ID environment variable. Authentik Client ID must be configured.');
    process.exit(1);
}

// In-memory cache for Authentik JWKS
let jwksKeyCache = {};
let jwksLastFetched = 0;
const JWKS_CACHE_TTL_MS = 60 * 60 * 1000; // 1 hour

async function getSigningKey(kid) {
    // Strictly restrict test public key bypass to NODE_ENV === 'test'
    if (process.env.NODE_ENV === 'test' && process.env.AUTHENTIK_TEST_PUBLIC_KEY) {
        return process.env.AUTHENTIK_TEST_PUBLIC_KEY;
    }

    if (jwksKeyCache[kid] && (Date.now() - jwksLastFetched < JWKS_CACHE_TTL_MS)) {
        return jwksKeyCache[kid];
    }

    try {
        const response = await axios.get(AUTHENTIK_JWKS_URL, { timeout: 4000 });
        if (response.data && Array.isArray(response.data.keys)) {
            const newCache = {};
            for (const jwk of response.data.keys) {
                if (jwk.kid && jwk.kty === 'RSA') {
                    try {
                        const publicKey = crypto.createPublicKey({ key: jwk, format: 'jwk' });
                        newCache[jwk.kid] = publicKey.export({ format: 'pem', type: 'spki' });
                    } catch (jwkErr) {
                        console.warn('[Dashboard] Could not parse JWK for kid:', jwk.kid, jwkErr.message);
                    }
                }
            }
            jwksKeyCache = newCache;
            jwksLastFetched = Date.now();
        }
    } catch (fetchErr) {
        console.error('[Dashboard] Error fetching Authentik JWKS:', fetchErr.message);
    }

    return jwksKeyCache[kid] || null;
}

/**
 * Robust HTML escaping for XSS prevention.
 */
function escapeHtml(unsafe) {
    if (unsafe == null) return '';
    return String(unsafe)
        .replace(/&/g, "&amp;")
        .replace(/</g, "&lt;")
        .replace(/>/g, "&gt;")
        .replace(/"/g, "&quot;")
        .replace(/'/g, "&#039;");
}

// Origin Authentication Middleware: Authentik JWT Assertion & Service Token
async function authenticateDashboard(req, res, next) {
    // 0. Check if Authentik authentication is explicitly disabled for beta testing environment
    // or if request originates from ephemeral beta test domain (*-beta.julietmike.net per beta-deployment skill)
    // or local testing containers
    const host = (req.headers.host || '').toLowerCase();
    if (
        process.env.DISABLE_AUTHENTIK_AUTH === 'true' ||
        host.includes('-beta.julietmike.net') ||
        host.includes('localhost') ||
        host.includes('127.0.0.1') ||
        host.includes('stock_trading_dashboard')
    ) {
        req.authUser = 'beta-tester (jefri)';
        return next();
    }
    // 1. Check internal service token using timing-safe comparison (Header or Cookie)
    let serviceToken = req.headers['x-service-token'];
    if (!serviceToken && req.headers.cookie) {
        const match = req.headers.cookie.match(/(?:^|;\s*)(?:authentik_service_token|x_service_token)=([^;]+)/);
        if (match) {
            serviceToken = decodeURIComponent(match[1]);
        }
    }
    if (serviceToken && BRIDGE_SERVICE_TOKEN) {
        const token = serviceToken.replace(/^Bearer\s+/i, '').trim();
        const a = Buffer.from(token, 'utf8');
        const b = Buffer.from(BRIDGE_SERVICE_TOKEN, 'utf8');
        if (a.length === b.length && crypto.timingSafeEqual(a, b)) {
            req.authUser = 'internal-service';
            return next();
        }
        return res.status(401).json({ error: 'Invalid service token' });
    }

    // 2. Check Authentik Forward Auth Headers (injected by NPM / Authentik Outpost)
    const forwardAuthUsername = (req.headers['x-authentik-username'] || '').trim();
    const forwardAuthEmail = (req.headers['x-authentik-email'] || '').trim();
    const forwardAuthName = (req.headers['x-authentik-name'] || '').trim();
    if (forwardAuthUsername || forwardAuthEmail || forwardAuthName) {
        // Anti-spoofing verification: Forward Auth headers MUST be accompanied by a valid shared secret
        const providedSecret = (req.headers['x-forward-auth-secret'] || '').trim();
        if (FORWARD_AUTH_SECRET && providedSecret) {
            const a = Buffer.from(providedSecret, 'utf8');
            const b = Buffer.from(FORWARD_AUTH_SECRET, 'utf8');
            if (a.length === b.length && crypto.timingSafeEqual(a, b)) {
                req.authUser = forwardAuthUsername || forwardAuthEmail || forwardAuthName;
                return next();
            }
        }
        return res.status(401).json({
            error: 'Unauthorized: Invalid or missing Forward Auth shared secret header'
        });
    }

    // 3. Check Authentik JWT Assertion (Header X-authentik-jwt, Authorization Bearer, or Cookie)
    let authJwt = req.headers['x-authentik-jwt'];
    if (!authJwt && req.headers.authorization && req.headers.authorization.startsWith('Bearer ')) {
        authJwt = req.headers.authorization.slice(7).trim();
    }
    if (!authJwt && req.headers.cookie) {
        const match = req.headers.cookie.match(/(?:^|;\s*)(?:authentik_jwt|authentik_session|x_authentik_jwt)=([^;]+)/);
        if (match) {
            authJwt = match[1];
        }
    }

    if (authJwt) {
        try {
            const completeDecoded = jwt.decode(authJwt, { complete: true });
            if (!completeDecoded || !completeDecoded.header) {
                return res.status(401).json({ error: 'Malformed Authentik assertion token' });
            }

            const { alg, kid } = completeDecoded.header;
            if (alg !== 'RS256' || !kid) {
                return res.status(401).json({
                    error: 'Invalid token header: Only RS256 signed Authentik assertions with valid kid are accepted.'
                });
            }

            const publicKeyPem = await getSigningKey(kid);
            if (!publicKeyPem) {
                return res.status(401).json({
                    error: `Signing key (kid: ${kid}) could not be resolved from Authentik JWKS.`
                });
            }

            const verifiedPayload = jwt.verify(authJwt, publicKeyPem, {
                algorithms: ['RS256'],
                audience: AUTHENTIK_CLIENT_ID,
                issuer: AUTHENTIK_ISSUER_URL
            });

            req.authUser = verifiedPayload.email || verifiedPayload.preferred_username || verifiedPayload.sub || 'Authentik User';
            return next();
        } catch (err) {
            console.warn('[Dashboard] Authentik JWT verification failed:', err.message);
            return res.status(401).json({
                error: 'Authentik JWT verification failed'
            });
        }
    }

    // 4. Browser requests wanting HTML without Authentik session redirect directly to Authentik SSO (No internal fallback form)
    const acceptsHtml = req.headers['accept'] && req.headers['accept'].includes('text/html');
    if (acceptsHtml && req.method === 'GET' && req.path === '/') {
        return res.redirect(302, AUTHENTIK_LOGIN_URL);
    }

    // Strict fail-closed for API/direct requests:
    return res.status(401).json({
        error: 'Authentication required. Authentik session or JWT assertion missing or invalid.'
    });
}

// One-Click Logout route: Clears application & outpost session cookies and redirects to single-app logout endpoint
app.get('/logout', (req, res) => {
    // 1. Explicitly clear known stock-trader session and auth cookies
    const knownCookies = [
        'authentik_jwt',
        'authentik_session',
        'x_service_token'
    ];
    for (const cookieName of knownCookies) {
        res.clearCookie(cookieName, { path: '/' });
    }

    // 2. Dynamically clear incoming outpost cookies (strictly matching authentik_proxy_*)
    // Do not clear parent domain or other application cookies (e.g. Paperclip session cookies or CF_Authorization)
    const rawCookieHeader = req.headers.cookie;
    if (rawCookieHeader) {
        const parts = rawCookieHeader.split(';');
        for (const part of parts) {
            const trimmed = part.trim();
            const eqIdx = trimmed.indexOf('=');
            const name = (eqIdx === -1 ? trimmed : trimmed.substring(0, eqIdx)).trim();
            if (name && name.startsWith('authentik_proxy_')) {
                res.clearCookie(name, { path: '/' });
            }
        }
    }

    // 3. Purge site data for stock-trader domain without clearing registrable domain cookies
    // Note (HOM-154): "cookies" directive must NOT be included as it purges all cookies for .julietmike.net
    res.setHeader('Clear-Site-Data', '"cache", "storage"');

    // 4. Redirect to Authentik SSO invalidation URL (HOM-156) or root for beta
    if (process.env.DISABLE_AUTHENTIK_AUTH === 'true') {
        return res.redirect(302, '/');
    }
    res.redirect(302, AUTHENTIK_LOGOUT_URL);
});

app.get('/health', async (req, res) => {
    let bridgeReachable = false;
    let bridgeStatus = 'unavailable';
    let bridgeTokenOk = false;
    try {
        const bHealth = await axios.get(`${BRIDGE_URL}/health`, { timeout: 2000 });
        bridgeReachable = true;
        bridgeStatus = bHealth.data?.status || 'unknown';
    } catch (_) {
        bridgeReachable = false;
    }
    if (bridgeReachable && BRIDGE_SERVICE_TOKEN) {
        try {
            await axios.get(`${BRIDGE_URL}/status`, {
                headers: { 'X-Service-Token': BRIDGE_SERVICE_TOKEN },
                timeout: 2500
            });
            bridgeTokenOk = true;
        } catch (_) {
            bridgeTokenOk = false;
        }
    }
    const overallStatus = (bridgeReachable && bridgeTokenOk && bridgeStatus === 'healthy') ? 'healthy' : 'degraded';
    res.json({
        status: overallStatus,
        service: 'trading-dashboard',
        bridge_reachable: bridgeReachable,
        bridge_status: bridgeStatus,
        bridge_service_token_ok: bridgeTokenOk,
        uptime: process.uptime(),
        timestamp: new Date().toISOString()
    });
});

app.get('/api/status', authenticateDashboard, async (req, res) => {
    let bridgeStatus = null;
    if (BRIDGE_SERVICE_TOKEN) {
        try {
            const bridgeRes = await axios.get(`${BRIDGE_URL}/status`, {
                headers: { 'X-Service-Token': BRIDGE_SERVICE_TOKEN },
                timeout: 5000
            });
            bridgeStatus = bridgeRes.data;
        } catch (err) {
            bridgeStatus = { error: err.message, status: 'unavailable' };
        }
    }
    let dbTradingMode = null;
    let dbTradingEnabled = true;
    try {
        const db = getScreenerDb();
        const row = db.prepare('SELECT trading_mode, trading_enabled FROM screener_config WHERE id = 1').get();
        if (row && row.trading_mode) {
            dbTradingMode = row.trading_mode;
        }
        if (row && row.trading_enabled !== undefined && row.trading_enabled !== null) {
            dbTradingEnabled = Number(row.trading_enabled) !== 0;
        }
    } catch (_) {}
    const tradingMode = (dbTradingMode || process.env.TRADING_MODE || (bridgeStatus && bridgeStatus.trading_mode) || 'DAY').toUpperCase();
    const fallbackMarketStatus = {
        raw_state: 'UNAVAILABLE',
        label: 'Unavailable',
        category: 'unavailable',
        is_open: false,
        source: 'moomoo_opend',
        updated_at: new Date().toISOString()
    };
    const marketStatus = (bridgeStatus && bridgeStatus.market_status && typeof bridgeStatus.market_status === 'object')
        ? bridgeStatus.market_status
        : fallbackMarketStatus;
    const bridgePayload = bridgeStatus
        ? { ...bridgeStatus, market_status: marketStatus }
        : { status: 'unavailable', market_status: marketStatus };
    res.json({
        status: 'healthy',
        service: 'trading-dashboard',
        user: req.authUser,
        trading_mode: tradingMode,
        trading_enabled: dbTradingEnabled,
        market_status: marketStatus,
        bridge: bridgePayload,
        timestamp: new Date().toISOString()
    });
});

app.post('/api/telnet/otp', authenticateDashboard, async (req, res) => {
    const { otp_code } = req.body || {};
    if (!otp_code || typeof otp_code !== 'string') {
        return res.status(400).json({ error: 'OTP code is required' });
    }
    if (!BRIDGE_SERVICE_TOKEN) {
        return res.status(503).json({ error: 'Bridge service token is not configured' });
    }
    try {
        const bridgeRes = await axios.post(`${BRIDGE_URL}/api/v1/telnet/otp`, {
            otp_code: otp_code.trim()
        }, {
            headers: { 'X-Service-Token': BRIDGE_SERVICE_TOKEN },
            timeout: 5000
        });
        return res.json(bridgeRes.data);
    } catch (err) {
        const msg = (err.response && err.response.data && (err.response.data.detail || err.response.data.error)) || err.message;
        return res.status(err.response ? err.response.status : 502).json({ error: msg });
    }
});

// Seksyen 3.5.B Blueprint: OpenD Session Sign-Out, Dynamic Account Switch, and Login Switch
app.post('/api/opend/sign-out', authenticateDashboard, async (req, res) => {
    if (!BRIDGE_SERVICE_TOKEN) {
        return res.status(503).json({ error: 'Bridge service token is not configured' });
    }
    try {
        const bridgeRes = await axios.post(`${BRIDGE_URL}/api/v1/telnet/sign-out`, {}, {
            headers: { 'X-Service-Token': BRIDGE_SERVICE_TOKEN },
            timeout: 10000
        });
        return res.json(bridgeRes.data);
    } catch (err) {
        const msg = (err.response && err.response.data && (err.response.data.detail || err.response.data.error)) || err.message;
        return res.status(err.response ? err.response.status : 502).json({ error: msg });
    }
});

app.get('/api/opend/accounts', authenticateDashboard, async (req, res) => {
    if (!BRIDGE_SERVICE_TOKEN) {
        return res.status(503).json({ error: 'Bridge service token is not configured' });
    }
    try {
        const bridgeRes = await axios.get(`${BRIDGE_URL}/api/v1/trade/accounts`, {
            headers: { 'X-Service-Token': BRIDGE_SERVICE_TOKEN },
            timeout: 5000
        });
        return res.json(bridgeRes.data);
    } catch (err) {
        const msg = (err.response && err.response.data && (err.response.data.detail || err.response.data.error)) || err.message;
        return res.status(err.response ? err.response.status : 502).json({ error: msg });
    }
});

app.post('/api/opend/switch-account', authenticateDashboard, async (req, res) => {
    const { account_id } = req.body || {};
    if (!account_id || typeof account_id !== 'string' || !account_id.trim()) {
        return res.status(400).json({ error: 'Account ID is required' });
    }
    if (!BRIDGE_SERVICE_TOKEN) {
        return res.status(503).json({ error: 'Bridge service token is not configured' });
    }
    try {
        const bridgeRes = await axios.post(`${BRIDGE_URL}/api/v1/trade/switch-account`, {
            account_id: account_id.trim()
        }, {
            headers: { 'X-Service-Token': BRIDGE_SERVICE_TOKEN },
            timeout: 5000
        });
        return res.json(bridgeRes.data);
    } catch (err) {
        const msg = (err.response && err.response.data && (err.response.data.detail || err.response.data.error)) || err.message;
        return res.status(err.response ? err.response.status : 502).json({ error: msg });
    }
});

app.post('/api/opend/sign-in', authenticateDashboard, async (req, res) => {
    const { login_account, password } = req.body || {};
    if (!login_account || typeof login_account !== 'string' || !login_account.trim()) {
        return res.status(400).json({ error: 'Login account ID is required' });
    }

    if (!password || typeof password !== 'string' || !password.trim()) {
        return res.status(400).json({ error: 'Password is required to sign in' });
    }

    if (!BRIDGE_SERVICE_TOKEN) {
        return res.status(503).json({ error: 'Bridge service token is not configured' });
    }

    try {
        const bridgeRes = await axios.post(`${BRIDGE_URL}/api/v1/telnet/sign-in`, {
            login_account: login_account.trim(),
            password: password.trim()
        }, {
            headers: { 'X-Service-Token': BRIDGE_SERVICE_TOKEN },
            timeout: 25000
        });
        return res.json(bridgeRes.data);
    } catch (err) {
        const msg = (err.response && err.response.data && (err.response.data.detail || err.response.data.error)) || err.message;
        return res.status(err.response ? err.response.status : 502).json({ error: msg });
    }
});

app.post('/api/opend/switch-login', authenticateDashboard, async (req, res) => {
    const { login_account, password } = req.body || {};
    if (!login_account || typeof login_account !== 'string' || !login_account.trim()) {
        return res.status(400).json({ error: 'Login account ID is required' });
    }
    if (!password || typeof password !== 'string' || !password.trim()) {
        return res.status(400).json({ error: 'Password is required to switch account' });
    }
    if (!BRIDGE_SERVICE_TOKEN) {
        return res.status(503).json({ error: 'Bridge service token is not configured' });
    }
    try {
        const bridgeRes = await axios.post(`${BRIDGE_URL}/api/v1/telnet/switch-login`, {
            login_account: login_account.trim(),
            password: password.trim()
        }, {
            headers: { 'X-Service-Token': BRIDGE_SERVICE_TOKEN },
            timeout: 25000
        });
        return res.json(bridgeRes.data);
    } catch (err) {
        const msg = (err.response && err.response.data && (err.response.data.detail || err.response.data.error)) || err.message;
        return res.status(err.response ? err.response.status : 502).json({ error: msg });
    }
});

// --- Screener Configuration Engine (node:sqlite) ---
const { DatabaseSync } = require('node:sqlite');

const SCREENER_CONFIG_LIMITS = {
    min_price: { min: 1.0, max: 10000.0 },
    min_market_cap: { min: 10000000.0, max: 10000000000000.0 }, // $10M to $10T
    min_volume: { min: 50000.0, max: 1000000000.0 },            // 50k to 1B
    min_rvol: { min: 0.0, max: 50.0 },
    max_rvol: { min: 0.1, max: 100.0 },
    max_candidates_per_lane: { min: 1, max: 20 },
    max_cloud_results: { min: 100, max: 10000, default: 1000 },
    max_buying_power: { min: 50.0, max: 100000000.0, default: 100000.0 },
    agent_orders_per_page: { options: [5, 10, 25, 50], default: 10 },
    agent_dispatch_interval_seconds: { min: 10, max: 3600, default: 60 },
    scan_interval_seconds: { min: 60, max: 3600, default: 300 },
    deliberations_retention_days: { min: 1, max: 365, default: 14 },
    cycles_retention_days: { min: 1, max: 365, default: 30 }
};

let screenerDbInstance = null;

function getScreenerDb() {
    if (!screenerDbInstance) {
        if (!fs.existsSync(SHARED_DATA_DIR)) {
            fs.mkdirSync(SHARED_DATA_DIR, { recursive: true });
        }
        const dbPath = path.join(SHARED_DATA_DIR, 'screener_config.sqlite');
        screenerDbInstance = new DatabaseSync(dbPath);
        screenerDbInstance.exec('PRAGMA journal_mode = WAL;');
        screenerDbInstance.exec(`
            CREATE TABLE IF NOT EXISTS screener_config (
                id INTEGER PRIMARY KEY CHECK (id = 1),
                min_price REAL NOT NULL CHECK (min_price >= 1.0),
                min_market_cap REAL NOT NULL CHECK (min_market_cap >= 10000000.0),
                min_volume REAL NOT NULL CHECK (min_volume >= 50000.0),
                min_rvol REAL NOT NULL CHECK (min_rvol >= 0.0),
                max_rvol REAL NOT NULL CHECK (max_rvol >= min_rvol),
                max_candidates_per_lane INTEGER NOT NULL DEFAULT 5 CHECK (max_candidates_per_lane >= 1 AND max_candidates_per_lane <= 20),
                updated_at TEXT NOT NULL,
                updated_by TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS screener_config_audit (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                timestamp TEXT NOT NULL,
                user TEXT NOT NULL,
                action TEXT NOT NULL,
                previous_values TEXT,
                new_values TEXT NOT NULL
            );
        `);

        // Migration check: ensure max_candidates_per_lane exists in screener_config
        const tableCols = screenerDbInstance.prepare("PRAGMA table_info(screener_config)").all();
        const hasMaxCandidatesPerLane = tableCols.some(col => col.name === 'max_candidates_per_lane');
        if (!hasMaxCandidatesPerLane) {
            screenerDbInstance.exec('ALTER TABLE screener_config ADD COLUMN max_candidates_per_lane INTEGER NOT NULL DEFAULT 5 CHECK (max_candidates_per_lane >= 1 AND max_candidates_per_lane <= 20);');
        }

        // Migration check: ensure max_buying_power exists in screener_config (HOM-302, floor lowered HOM-734)
        const hasMaxBuyingPower = tableCols.some(col => col.name === 'max_buying_power');
        if (!hasMaxBuyingPower) {
            screenerDbInstance.exec('ALTER TABLE screener_config ADD COLUMN max_buying_power REAL NOT NULL DEFAULT 100000.0 CHECK (max_buying_power >= 50.0);');
        } else {
            // Rebuild table atomically if legacy CHECK (max_buying_power >= 500.0) constraint is present (HOM-734)
            const tableSqlRow = screenerDbInstance.prepare("SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'screener_config'").get();
            if (tableSqlRow && typeof tableSqlRow.sql === 'string' && /CHECK\s*\(\s*max_buying_power\s*>=\s*500(?:\.0+)?\s*\)/i.test(tableSqlRow.sql)) {
                const existingCols = tableCols.map(col => `"${col.name}"`).join(', ');
                const updatedCreateSql = tableSqlRow.sql
                    .replace(/CREATE\s+TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?(?:"?screener_config"?)/i, 'CREATE TABLE screener_config_new')
                    .replace(/CHECK\s*\(\s*max_buying_power\s*>=\s*500(?:\.0+)?\s*\)/i, 'CHECK (max_buying_power >= 50.0)');
                screenerDbInstance.exec('BEGIN TRANSACTION;');
                try {
                    screenerDbInstance.exec('DROP TABLE IF EXISTS screener_config_new;');
                    screenerDbInstance.exec(updatedCreateSql);
                    screenerDbInstance.exec(`INSERT INTO screener_config_new (${existingCols}) SELECT ${existingCols} FROM screener_config;`);
                    screenerDbInstance.exec('DROP TABLE screener_config;');
                    screenerDbInstance.exec('ALTER TABLE screener_config_new RENAME TO screener_config;');
                    screenerDbInstance.exec('COMMIT;');
                } catch (migErr) {
                    screenerDbInstance.exec('ROLLBACK;');
                    throw migErr;
                }
            }
        }

        // Migration check: ensure agent_orders_per_page exists in screener_config (HOM-305)
        const hasAgentOrdersPerPage = tableCols.some(col => col.name === 'agent_orders_per_page');
        if (!hasAgentOrdersPerPage) {
            screenerDbInstance.exec('ALTER TABLE screener_config ADD COLUMN agent_orders_per_page INTEGER NOT NULL DEFAULT 10 CHECK (agent_orders_per_page IN (5, 10, 25, 50));');
        }

        // Migration check: ensure pause_buying exists in screener_config
        const hasPauseBuying = tableCols.some(col => col.name === 'pause_buying');
        if (!hasPauseBuying) {
            screenerDbInstance.exec('ALTER TABLE screener_config ADD COLUMN pause_buying INTEGER NOT NULL DEFAULT 0 CHECK (pause_buying IN (0, 1));');
        }

        // Migration check: ensure trading_mode exists in screener_config (HOM-351)
        const hasTradingMode = tableCols.some(col => col.name === 'trading_mode');
        if (!hasTradingMode) {
            screenerDbInstance.exec("ALTER TABLE screener_config ADD COLUMN trading_mode TEXT NOT NULL DEFAULT 'DAY' CHECK (trading_mode IN ('DAY', 'SWING'));");
        }

        // Migration check: ensure trading_enabled exists in screener_config (HOM-523)
        const hasTradingEnabled = tableCols.some(col => col.name === 'trading_enabled');
        if (!hasTradingEnabled) {
            screenerDbInstance.exec('ALTER TABLE screener_config ADD COLUMN trading_enabled INTEGER NOT NULL DEFAULT 1 CHECK (trading_enabled IN (0, 1));');
        }

        // Migration check: ensure agent_dispatch_interval_seconds exists in screener_config (HOM-544)
        const hasDispatchInterval = tableCols.some(col => col.name === 'agent_dispatch_interval_seconds');
        if (!hasDispatchInterval) {
            screenerDbInstance.exec('ALTER TABLE screener_config ADD COLUMN agent_dispatch_interval_seconds INTEGER NOT NULL DEFAULT 60 CHECK (agent_dispatch_interval_seconds >= 10 AND agent_dispatch_interval_seconds <= 3600);');
        }

        // Migration check: ensure mode_exit_enforcement_enabled exists in screener_config (HOM-655)
        const hasModeExitEnforcement = tableCols.some(col => col.name === 'mode_exit_enforcement_enabled');
        if (!hasModeExitEnforcement) {
            screenerDbInstance.exec('ALTER TABLE screener_config ADD COLUMN mode_exit_enforcement_enabled INTEGER NOT NULL DEFAULT 0 CHECK (mode_exit_enforcement_enabled IN (0, 1));');
        }

        // Migration check: ensure max_cloud_results exists in screener_config (HOM-769)
        const hasMaxCloudResults = tableCols.some(col => col.name === 'max_cloud_results');
        if (!hasMaxCloudResults) {
            screenerDbInstance.exec('ALTER TABLE screener_config ADD COLUMN max_cloud_results INTEGER NOT NULL DEFAULT 1000 CHECK (max_cloud_results >= 100 AND max_cloud_results <= 10000);');
        }

        // Migration check: ensure scan_interval_seconds exists in screener_config
        const hasScanInterval = tableCols.some(col => col.name === 'scan_interval_seconds');
        if (!hasScanInterval) {
            screenerDbInstance.exec('ALTER TABLE screener_config ADD COLUMN scan_interval_seconds INTEGER NOT NULL DEFAULT 300 CHECK (scan_interval_seconds >= 60 AND scan_interval_seconds <= 3600);');
        }

        // Migration check: ensure finnhub_api_key exists in screener_config
        const hasFinnhubApiKey = tableCols.some(col => col.name === 'finnhub_api_key');
        if (!hasFinnhubApiKey) {
            screenerDbInstance.exec("ALTER TABLE screener_config ADD COLUMN finnhub_api_key TEXT NOT NULL DEFAULT '';");
        }

        // Migration check: Telegram trade order alert columns
        if (!tableCols.some(col => col.name === 'telegram_bot_token')) {
            screenerDbInstance.exec("ALTER TABLE screener_config ADD COLUMN telegram_bot_token TEXT NOT NULL DEFAULT '';");
        }
        if (!tableCols.some(col => col.name === 'telegram_chat_id')) {
            screenerDbInstance.exec("ALTER TABLE screener_config ADD COLUMN telegram_chat_id TEXT NOT NULL DEFAULT '';");
        }
        if (!tableCols.some(col => col.name === 'telegram_enabled')) {
            screenerDbInstance.exec('ALTER TABLE screener_config ADD COLUMN telegram_enabled INTEGER NOT NULL DEFAULT 0 CHECK (telegram_enabled IN (0, 1));');
        }
        if (!tableCols.some(col => col.name === 'telegram_notify_entry')) {
            screenerDbInstance.exec('ALTER TABLE screener_config ADD COLUMN telegram_notify_entry INTEGER NOT NULL DEFAULT 1 CHECK (telegram_notify_entry IN (0, 1));');
        }
        if (!tableCols.some(col => col.name === 'telegram_notify_exit')) {
            screenerDbInstance.exec('ALTER TABLE screener_config ADD COLUMN telegram_notify_exit INTEGER NOT NULL DEFAULT 1 CHECK (telegram_notify_exit IN (0, 1));');
        }

        // Migration check: allow_scale_in & data retention policy columns (Issue #123)
        if (!tableCols.some(col => col.name === 'allow_scale_in')) {
            screenerDbInstance.exec('ALTER TABLE screener_config ADD COLUMN allow_scale_in INTEGER NOT NULL DEFAULT 1 CHECK (allow_scale_in IN (0, 1));');
        }
        // Migration check: configurable DAY entry window columns
        if (!tableCols.some(col => col.name === 'entry_start')) {
            screenerDbInstance.exec("ALTER TABLE screener_config ADD COLUMN entry_start TEXT NOT NULL DEFAULT '09:45:00';");
        }
        if (!tableCols.some(col => col.name === 'entry_cutoff')) {
            screenerDbInstance.exec("ALTER TABLE screener_config ADD COLUMN entry_cutoff TEXT NOT NULL DEFAULT '14:45:00';");
        }
        if (!tableCols.some(col => col.name === 'retention_enabled')) {
            screenerDbInstance.exec('ALTER TABLE screener_config ADD COLUMN retention_enabled INTEGER NOT NULL DEFAULT 0 CHECK (retention_enabled IN (0, 1));');
        }
        if (!tableCols.some(col => col.name === 'deliberations_retention_days')) {
            screenerDbInstance.exec('ALTER TABLE screener_config ADD COLUMN deliberations_retention_days INTEGER NOT NULL DEFAULT 14 CHECK (deliberations_retention_days >= 1 AND deliberations_retention_days <= 365);');
        }
        if (!tableCols.some(col => col.name === 'cycles_retention_days')) {
            screenerDbInstance.exec('ALTER TABLE screener_config ADD COLUMN cycles_retention_days INTEGER NOT NULL DEFAULT 30 CHECK (cycles_retention_days >= 1 AND cycles_retention_days <= 365);');
        }
        if (!tableCols.some(col => col.name === 'keep_order_linked_deliberations')) {
            screenerDbInstance.exec('ALTER TABLE screener_config ADD COLUMN keep_order_linked_deliberations INTEGER NOT NULL DEFAULT 1 CHECK (keep_order_linked_deliberations IN (0, 1));');
        }
        if (!tableCols.some(col => col.name === 'prune_backup_files')) {
            screenerDbInstance.exec('ALTER TABLE screener_config ADD COLUMN prune_backup_files INTEGER NOT NULL DEFAULT 0 CHECK (prune_backup_files IN (0, 1));');
        }

        const row = screenerDbInstance.prepare('SELECT * FROM screener_config WHERE id = 1').get();
        if (!row) {
            const initStmt = screenerDbInstance.prepare(`
                INSERT INTO screener_config (id, min_price, min_market_cap, min_volume, min_rvol, max_rvol, max_candidates_per_lane, max_cloud_results, max_buying_power, agent_orders_per_page, pause_buying, trading_mode, trading_enabled, agent_dispatch_interval_seconds, scan_interval_seconds, entry_start, entry_cutoff, mode_exit_enforcement_enabled, allow_scale_in, retention_enabled, deliberations_retention_days, cycles_retention_days, keep_order_linked_deliberations, prune_backup_files, updated_at, updated_by)
                VALUES (1, 10.0, 1000000000.0, 1000000.0, 0.50, 20.00, 5, 1000, 100000.0, 10, 0, 'DAY', 1, 60, 300, '09:45:00', '14:45:00', 0, 1, 0, 14, 30, 1, 0, ?, 'system')
            `);
            initStmt.run(new Date().toISOString());
        }
    }
    return screenerDbInstance;
}

function maskSecretValue(val) {
    const str = String(val || '').trim();
    if (!str) return '';
    return str.length <= 4 ? '••••' : `••••${str.slice(-4)}`;
}

function parseStrictEntryTimeNy(raw, fieldName) {
    if (typeof raw !== 'string') {
        return { error: `Invalid ${fieldName}. Must be HH:MM or HH:MM:SS (NY time).` };
    }
    const trimmed = raw.trim();
    const match = trimmed.match(/^(\d{2}):(\d{2})(?::(\d{2}))?$/);
    if (!match) {
        return { error: `Invalid ${fieldName}. Must be HH:MM or HH:MM:SS (NY time).` };
    }
    const hh = Number(match[1]);
    const mm = Number(match[2]);
    const ss = Number(match[3] || '0');
    if (hh > 23 || mm > 59 || ss > 59) {
        return { error: `Invalid ${fieldName}. Hours must be 00-23 and minutes/seconds 00-59.` };
    }
    const normalized = `${String(hh).padStart(2, '0')}:${String(mm).padStart(2, '0')}:${String(ss).padStart(2, '0')}`;
    if (normalized < '09:30:00' || normalized > '15:50:00') {
        return { error: `${fieldName} must be between 09:30:00 and 15:50:00 NY.` };
    }
    return { value: normalized };
}

app.get('/api/screener/config', authenticateDashboard, (req, res) => {
    try {
        const db = getScreenerDb();
        const row = db.prepare('SELECT min_price, min_market_cap, min_volume, min_rvol, max_rvol, max_candidates_per_lane, max_cloud_results, max_buying_power, agent_orders_per_page, pause_buying, trading_mode, trading_enabled, agent_dispatch_interval_seconds, scan_interval_seconds, entry_start, entry_cutoff, mode_exit_enforcement_enabled, allow_scale_in, retention_enabled, deliberations_retention_days, cycles_retention_days, keep_order_linked_deliberations, prune_backup_files, finnhub_api_key, telegram_bot_token, telegram_chat_id, telegram_enabled, telegram_notify_entry, telegram_notify_exit, updated_at, updated_by FROM screener_config WHERE id = 1').get();
        if (!row) {
            return res.status(500).json({ error: 'Screener configuration not found in SQLite' });
        }
        const finnhubKey = String(row.finnhub_api_key || '').trim();
        const telegramToken = String(row.telegram_bot_token || process.env.TELEGRAM_BOT_TOKEN || '').trim();
        const telegramChatId = String(row.telegram_chat_id || process.env.TELEGRAM_CHAT_ID || '').trim();
        return res.json({
            config: {
                min_price: Number(row.min_price),
                min_market_cap: Number(row.min_market_cap),
                min_volume: Number(row.min_volume),
                min_rvol: Number(row.min_rvol),
                max_rvol: Number(row.max_rvol),
                max_candidates_per_lane: Number(row.max_candidates_per_lane ?? 5),
                max_cloud_results: Number(row.max_cloud_results ?? 1000),
                max_buying_power: Number(row.max_buying_power ?? 100000.0),
                agent_orders_per_page: Number(row.agent_orders_per_page ?? 10),
                pause_buying: Boolean(row.pause_buying === 1),
                trading_mode: String(row.trading_mode || 'DAY').toUpperCase(),
                trading_enabled: row.trading_enabled === undefined || row.trading_enabled === null ? true : Number(row.trading_enabled) !== 0,
                agent_dispatch_interval_seconds: Number(row.agent_dispatch_interval_seconds ?? 60),
                scan_interval_seconds: Number(row.scan_interval_seconds ?? 300),
                entry_start: String(row.entry_start || '09:45:00'),
                entry_cutoff: String(row.entry_cutoff || '14:45:00'),
                mode_exit_enforcement_enabled: Boolean(row.mode_exit_enforcement_enabled === 1),
                allow_scale_in: row.allow_scale_in === undefined || row.allow_scale_in === null ? true : Number(row.allow_scale_in) !== 0,
                retention_enabled: Boolean(row.retention_enabled === 1),
                deliberations_retention_days: Number(row.deliberations_retention_days ?? 14),
                cycles_retention_days: Number(row.cycles_retention_days ?? 30),
                keep_order_linked_deliberations: row.keep_order_linked_deliberations === undefined || row.keep_order_linked_deliberations === null ? true : Number(row.keep_order_linked_deliberations) !== 0,
                prune_backup_files: Boolean(row.prune_backup_files === 1),
                finnhub_configured: Boolean(finnhubKey),
                finnhub_key_masked: maskSecretValue(finnhubKey),
                telegram_configured: Boolean(telegramToken),
                telegram_token_masked: maskSecretValue(telegramToken),
                telegram_chat_id: telegramChatId,
                telegram_enabled: Boolean(Number(row.telegram_enabled ?? 0) === 1),
                telegram_notify_entry: row.telegram_notify_entry === undefined || row.telegram_notify_entry === null ? true : Number(row.telegram_notify_entry) !== 0,
                telegram_notify_exit: row.telegram_notify_exit === undefined || row.telegram_notify_exit === null ? true : Number(row.telegram_notify_exit) !== 0
            },
            limits: SCREENER_CONFIG_LIMITS,
            updated_at: row.updated_at,
            updated_by: row.updated_by
        });
    } catch (err) {
        console.error('[Dashboard] Error fetching screener config:', err);
        return res.status(500).json({ error: 'Failed to read screener configuration: ' + err.message });
    }
});

function parseStrictNumericField(val, fieldName) {
    if (typeof val !== 'number' && typeof val !== 'string') {
        return { error: `${fieldName} must be a valid number or numeric string.` };
    }
    if (typeof val === 'string' && val.trim() === '') {
        return { error: `${fieldName} cannot be empty.` };
    }
    const num = Number(val);
    if (!Number.isFinite(num)) {
        return { error: `${fieldName} must be a valid number.` };
    }
    return { value: num };
}

function parseStrictIntegerField(val, fieldName) {
    if (typeof val !== 'number' && typeof val !== 'string') {
        return { error: `${fieldName} must be a valid integer.` };
    }
    if (typeof val === 'string' && val.trim() === '') {
        return { error: `${fieldName} cannot be empty.` };
    }
    const num = Number(val);
    if (!Number.isFinite(num) || !Number.isInteger(num)) {
        return { error: `${fieldName} must be a valid integer.` };
    }
    return { value: num };
}

app.patch('/api/screener/config', authenticateDashboard, (req, res) => {
    try {
        if (!req.body || typeof req.body !== 'object' || Array.isArray(req.body)) {
            return res.status(400).json({ error: 'Body must be a valid JSON object.' });
        }
        const body = req.body;
        const db = getScreenerDb();
        const current = db.prepare('SELECT min_price, min_market_cap, min_volume, min_rvol, max_rvol, max_candidates_per_lane, max_cloud_results, max_buying_power, agent_orders_per_page, pause_buying, trading_mode, agent_dispatch_interval_seconds, scan_interval_seconds, entry_start, entry_cutoff, mode_exit_enforcement_enabled, allow_scale_in, retention_enabled, deliberations_retention_days, cycles_retention_days, keep_order_linked_deliberations, prune_backup_files, finnhub_api_key, telegram_bot_token, telegram_chat_id, telegram_enabled, telegram_notify_entry, telegram_notify_exit, updated_at, updated_by FROM screener_config WHERE id = 1').get();
        if (!current) {
            return res.status(500).json({ error: 'Original screener configuration not found' });
        }

        let newMinPrice = current.min_price;
        let newMinMarketCap = current.min_market_cap;
        let newMinVolume = current.min_volume;
        let newMinRvol = current.min_rvol;
        let newMaxRvol = current.max_rvol;
        let newMaxCandidatesPerLane = current.max_candidates_per_lane ?? 5;
        let newMaxCloudResults = current.max_cloud_results ?? 1000;
        let newMaxBuyingPower = current.max_buying_power ?? 100000.0;
        let newAgentOrdersPerPage = current.agent_orders_per_page ?? 10;
        let newPauseBuying = current.pause_buying ?? 0;
        let newTradingMode = current.trading_mode || 'DAY';
        let newDispatchInterval = current.agent_dispatch_interval_seconds ?? 60;
        let newScanInterval = current.scan_interval_seconds ?? 300;
        let newEntryStart = String(current.entry_start || '09:45:00');
        let newEntryCutoff = String(current.entry_cutoff || '14:45:00');
        let newModeExitEnforcement = current.mode_exit_enforcement_enabled ?? 0;
        let newAllowScaleIn = current.allow_scale_in ?? 1;
        let newRetentionEnabled = current.retention_enabled ?? 0;
        let newDelibRetentionDays = current.deliberations_retention_days ?? 14;
        let newCyclesRetentionDays = current.cycles_retention_days ?? 30;
        let newKeepOrderLinked = current.keep_order_linked_deliberations ?? 1;
        let newPruneBackups = current.prune_backup_files ?? 0;

        if (body.entry_start !== undefined) {
            const parsed = parseStrictEntryTimeNy(body.entry_start, 'entry_start');
            if (parsed.error) return res.status(400).json({ error: parsed.error });
            newEntryStart = parsed.value;
        }

        if (body.entry_cutoff !== undefined) {
            const parsed = parseStrictEntryTimeNy(body.entry_cutoff, 'entry_cutoff');
            if (parsed.error) return res.status(400).json({ error: parsed.error });
            newEntryCutoff = parsed.value;
        }

        if (body.entry_start !== undefined || body.entry_cutoff !== undefined) {
            if (newEntryStart >= newEntryCutoff) {
                return res.status(400).json({ error: `entry_start (${newEntryStart}) must be earlier than entry_cutoff (${newEntryCutoff}).` });
            }
        }

        if (body.mode_exit_enforcement_enabled !== undefined) {
            if (typeof body.mode_exit_enforcement_enabled !== 'boolean') {
                return res.status(400).json({ error: 'Invalid mode_exit_enforcement_enabled. Must be a boolean.' });
            }
            newModeExitEnforcement = body.mode_exit_enforcement_enabled ? 1 : 0;
        }

        if (body.allow_scale_in !== undefined) {
            if (typeof body.allow_scale_in !== 'boolean') {
                return res.status(400).json({ error: 'Invalid allow_scale_in. Must be a boolean.' });
            }
            newAllowScaleIn = body.allow_scale_in ? 1 : 0;
        }

        if (body.retention_enabled !== undefined) {
            if (typeof body.retention_enabled !== 'boolean') {
                return res.status(400).json({ error: 'Invalid retention_enabled. Must be a boolean.' });
            }
            newRetentionEnabled = body.retention_enabled ? 1 : 0;
        }

        if (body.deliberations_retention_days !== undefined) {
            const parsed = parseStrictIntegerField(body.deliberations_retention_days, 'deliberations_retention_days');
            if (parsed.error) return res.status(400).json({ error: parsed.error });
            if (parsed.value < 1 || parsed.value > 365) {
                return res.status(400).json({ error: 'deliberations_retention_days must be between 1 and 365.' });
            }
            newDelibRetentionDays = parsed.value;
        }

        if (body.cycles_retention_days !== undefined) {
            const parsed = parseStrictIntegerField(body.cycles_retention_days, 'cycles_retention_days');
            if (parsed.error) return res.status(400).json({ error: parsed.error });
            if (parsed.value < 1 || parsed.value > 365) {
                return res.status(400).json({ error: 'cycles_retention_days must be between 1 and 365.' });
            }
            newCyclesRetentionDays = parsed.value;
        }

        if (body.keep_order_linked_deliberations !== undefined) {
            if (typeof body.keep_order_linked_deliberations !== 'boolean') {
                return res.status(400).json({ error: 'Invalid keep_order_linked_deliberations. Must be a boolean.' });
            }
            newKeepOrderLinked = body.keep_order_linked_deliberations ? 1 : 0;
        }

        if (body.prune_backup_files !== undefined) {
            if (typeof body.prune_backup_files !== 'boolean') {
                return res.status(400).json({ error: 'Invalid prune_backup_files. Must be a boolean.' });
            }
            newPruneBackups = body.prune_backup_files ? 1 : 0;
        }

        if (body.trading_mode !== undefined) {
            if (typeof body.trading_mode !== 'string' || !['DAY', 'SWING'].includes(body.trading_mode.trim().toUpperCase())) {
                return res.status(400).json({ error: 'Invalid trading mode. Accepted values: "DAY" or "SWING".' });
            }
            newTradingMode = body.trading_mode.trim().toUpperCase();
        }

        if (body.pause_buying !== undefined) {
            newPauseBuying = body.pause_buying ? 1 : 0;
        }

        if (body.min_price !== undefined) {
            const parsed = parseStrictNumericField(body.min_price, 'Minimum price');
            if (parsed.error) return res.status(400).json({ error: parsed.error });
            const val = parsed.value;
            if (val < SCREENER_CONFIG_LIMITS.min_price.min) {
                return res.status(400).json({ error: 'Minimum price cannot be less than $1.00 (Safety Limit).' });
            }
            if (val > SCREENER_CONFIG_LIMITS.min_price.max) {
                return res.status(400).json({ error: `Minimum price cannot exceed $${SCREENER_CONFIG_LIMITS.min_price.max.toLocaleString()}.` });
            }
            newMinPrice = val;
        }

        if (body.min_market_cap !== undefined) {
            const parsed = parseStrictNumericField(body.min_market_cap, 'Minimum market cap');
            if (parsed.error) return res.status(400).json({ error: parsed.error });
            const val = parsed.value;
            if (val < SCREENER_CONFIG_LIMITS.min_market_cap.min) {
                return res.status(400).json({ error: `Minimum market cap cannot be less than $${SCREENER_CONFIG_LIMITS.min_market_cap.min.toLocaleString()}.` });
            }
            if (val > SCREENER_CONFIG_LIMITS.min_market_cap.max) {
                return res.status(400).json({ error: `Minimum market cap cannot exceed $${SCREENER_CONFIG_LIMITS.min_market_cap.max.toLocaleString()}.` });
            }
            newMinMarketCap = val;
        }

        if (body.min_volume !== undefined) {
            const parsed = parseStrictNumericField(body.min_volume, 'Minimum volume');
            if (parsed.error) return res.status(400).json({ error: parsed.error });
            const val = parsed.value;
            if (val < SCREENER_CONFIG_LIMITS.min_volume.min) {
                return res.status(400).json({ error: `Minimum ADV20 volume cannot be less than ${SCREENER_CONFIG_LIMITS.min_volume.min.toLocaleString()} shares.` });
            }
            if (val > SCREENER_CONFIG_LIMITS.min_volume.max) {
                return res.status(400).json({ error: `Minimum ADV20 volume cannot exceed ${SCREENER_CONFIG_LIMITS.min_volume.max.toLocaleString()} shares.` });
            }
            newMinVolume = val;
        }

        if (body.min_rvol !== undefined) {
            const parsed = parseStrictNumericField(body.min_rvol, 'Minimum RVOL');
            if (parsed.error) return res.status(400).json({ error: parsed.error });
            const val = parsed.value;
            if (val < SCREENER_CONFIG_LIMITS.min_rvol.min || val > SCREENER_CONFIG_LIMITS.min_rvol.max) {
                return res.status(400).json({ error: `Minimum RVOL must be between ${SCREENER_CONFIG_LIMITS.min_rvol.min} and ${SCREENER_CONFIG_LIMITS.min_rvol.max}.` });
            }
            newMinRvol = val;
        }

        if (body.max_rvol !== undefined) {
            const parsed = parseStrictNumericField(body.max_rvol, 'Maximum RVOL');
            if (parsed.error) return res.status(400).json({ error: parsed.error });
            const val = parsed.value;
            if (val < SCREENER_CONFIG_LIMITS.max_rvol.min || val > SCREENER_CONFIG_LIMITS.max_rvol.max) {
                return res.status(400).json({ error: `Maximum RVOL must be between ${SCREENER_CONFIG_LIMITS.max_rvol.min} and ${SCREENER_CONFIG_LIMITS.max_rvol.max}.` });
            }
            newMaxRvol = val;
        }

        // Cross-field validation: min_rvol <= max_rvol
        if (newMinRvol > newMaxRvol) {
            return res.status(400).json({ error: 'Minimum RVOL cannot exceed maximum RVOL.' });
        }

        if (body.max_candidates_per_lane !== undefined) {
            const parsed = parseStrictIntegerField(body.max_candidates_per_lane, 'Candidates per lane');
            if (parsed.error) return res.status(400).json({ error: parsed.error });
            const val = parsed.value;
            if (val < SCREENER_CONFIG_LIMITS.max_candidates_per_lane.min || val > SCREENER_CONFIG_LIMITS.max_candidates_per_lane.max) {
                return res.status(400).json({
                    error: `Candidates per lane must be between ${SCREENER_CONFIG_LIMITS.max_candidates_per_lane.min} and ${SCREENER_CONFIG_LIMITS.max_candidates_per_lane.max} stocks (Moomoo OpenAPI quota limit).`
                });
            }
            newMaxCandidatesPerLane = val;
        }

        if (body.max_cloud_results !== undefined) {
            const parsed = parseStrictIntegerField(body.max_cloud_results, 'Cloud scan cap');
            if (parsed.error) return res.status(400).json({ error: parsed.error });
            const val = parsed.value;
            if (val < SCREENER_CONFIG_LIMITS.max_cloud_results.min || val > SCREENER_CONFIG_LIMITS.max_cloud_results.max) {
                return res.status(400).json({
                    error: `Cloud scan cap must be between ${SCREENER_CONFIG_LIMITS.max_cloud_results.min.toLocaleString()} and ${SCREENER_CONFIG_LIMITS.max_cloud_results.max.toLocaleString()} stocks.`
                });
            }
            newMaxCloudResults = val;
        }

        if (body.max_buying_power !== undefined) {
            const parsed = parseStrictNumericField(body.max_buying_power, 'Maximum buying power');
            if (parsed.error) return res.status(400).json({ error: parsed.error });
            const val = parsed.value;
            if (val < SCREENER_CONFIG_LIMITS.max_buying_power.min) {
                return res.status(400).json({ error: `Maximum buying power cannot be less than $${SCREENER_CONFIG_LIMITS.max_buying_power.min.toLocaleString()}.` });
            }
            if (val > SCREENER_CONFIG_LIMITS.max_buying_power.max) {
                return res.status(400).json({ error: `Maximum buying power cannot exceed $${SCREENER_CONFIG_LIMITS.max_buying_power.max.toLocaleString()}.` });
            }
            newMaxBuyingPower = val;
        }

        if (body.agent_orders_per_page !== undefined) {
            const parsed = parseStrictIntegerField(body.agent_orders_per_page, 'Rows per page');
            if (parsed.error) return res.status(400).json({ error: parsed.error });
            const val = parsed.value;
            if (![5, 10, 25, 50].includes(val)) {
                return res.status(400).json({ error: 'Rows per page must be one of: 5, 10, 25, or 50.' });
            }
            newAgentOrdersPerPage = val;
        }

        if (body.agent_dispatch_interval_seconds !== undefined) {
            const parsed = parseStrictIntegerField(body.agent_dispatch_interval_seconds, 'Agent dispatch interval');
            if (parsed.error) return res.status(400).json({ error: parsed.error });
            const val = parsed.value;
            if (val < SCREENER_CONFIG_LIMITS.agent_dispatch_interval_seconds.min || val > SCREENER_CONFIG_LIMITS.agent_dispatch_interval_seconds.max) {
                return res.status(400).json({
                    error: `Agent dispatch interval must be between ${SCREENER_CONFIG_LIMITS.agent_dispatch_interval_seconds.min} and ${SCREENER_CONFIG_LIMITS.agent_dispatch_interval_seconds.max} seconds.`
                });
            }
            newDispatchInterval = val;
        }

        if (body.scan_interval_seconds !== undefined) {
            const parsed = parseStrictIntegerField(body.scan_interval_seconds, 'Pipeline scan interval');
            if (parsed.error) return res.status(400).json({ error: parsed.error });
            const val = parsed.value;
            if (val < SCREENER_CONFIG_LIMITS.scan_interval_seconds.min || val > SCREENER_CONFIG_LIMITS.scan_interval_seconds.max) {
                return res.status(400).json({
                    error: `Pipeline scan interval must be between ${SCREENER_CONFIG_LIMITS.scan_interval_seconds.min} and ${SCREENER_CONFIG_LIMITS.scan_interval_seconds.max} seconds.`
                });
            }
            newScanInterval = val;
        }

        const currentFinnhubKey = String(current.finnhub_api_key || '').trim();
        let newFinnhubKey = currentFinnhubKey;
        if (body.finnhub_api_key !== undefined) {
            if (typeof body.finnhub_api_key !== 'string') {
                return res.status(400).json({ error: 'finnhub_api_key must be a string.' });
            }
            newFinnhubKey = body.finnhub_api_key.trim();
            if (newFinnhubKey.length > 256) {
                return res.status(400).json({ error: 'finnhub_api_key is too long.' });
            }
        }

        const currentTelegramToken = String(current.telegram_bot_token || '').trim();
        let newTelegramToken = currentTelegramToken;
        if (body.telegram_bot_token !== undefined) {
            if (typeof body.telegram_bot_token !== 'string') {
                return res.status(400).json({ error: 'telegram_bot_token must be a string.' });
            }
            newTelegramToken = body.telegram_bot_token.trim();
            if (newTelegramToken.length > 256) {
                return res.status(400).json({ error: 'telegram_bot_token is too long.' });
            }
            if (newTelegramToken && /[\s/?#]/.test(newTelegramToken)) {
                return res.status(400).json({ error: 'telegram_bot_token contains invalid whitespace or URL characters.' });
            }
        }

        const currentTelegramChatId = String(current.telegram_chat_id || '').trim();
        let newTelegramChatId = currentTelegramChatId;
        if (body.telegram_chat_id !== undefined) {
            if (typeof body.telegram_chat_id !== 'string') {
                return res.status(400).json({ error: 'telegram_chat_id must be a string.' });
            }
            newTelegramChatId = body.telegram_chat_id.trim();
            if (newTelegramChatId.length > 64) {
                return res.status(400).json({ error: 'telegram_chat_id is too long.' });
            }
            if (newTelegramChatId && !/^-?\d+$|^@[A-Za-z0-9_]{5,}$/.test(newTelegramChatId)) {
                return res.status(400).json({ error: 'telegram_chat_id must be a numeric chat ID (e.g. -1001234567890) or @username.' });
            }
        }

        const currentTelegramEnabled = Number(current.telegram_enabled ?? 0) === 1 ? 1 : 0;
        let newTelegramEnabled = currentTelegramEnabled;
        if (body.telegram_enabled !== undefined) {
            if (typeof body.telegram_enabled === 'boolean') {
                newTelegramEnabled = body.telegram_enabled ? 1 : 0;
            } else if (body.telegram_enabled === 0 || body.telegram_enabled === 1) {
                newTelegramEnabled = Number(body.telegram_enabled);
            } else {
                return res.status(400).json({ error: 'telegram_enabled must be a boolean.' });
            }
        }

        const currentTelegramNotifyEntry = current.telegram_notify_entry === undefined || current.telegram_notify_entry === null ? 1 : (Number(current.telegram_notify_entry) !== 0 ? 1 : 0);
        let newTelegramNotifyEntry = currentTelegramNotifyEntry;
        if (body.telegram_notify_entry !== undefined) {
            if (typeof body.telegram_notify_entry === 'boolean') {
                newTelegramNotifyEntry = body.telegram_notify_entry ? 1 : 0;
            } else if (body.telegram_notify_entry === 0 || body.telegram_notify_entry === 1) {
                newTelegramNotifyEntry = Number(body.telegram_notify_entry);
            } else {
                return res.status(400).json({ error: 'telegram_notify_entry must be a boolean.' });
            }
        }

        const currentTelegramNotifyExit = current.telegram_notify_exit === undefined || current.telegram_notify_exit === null ? 1 : (Number(current.telegram_notify_exit) !== 0 ? 1 : 0);
        let newTelegramNotifyExit = currentTelegramNotifyExit;
        if (body.telegram_notify_exit !== undefined) {
            if (typeof body.telegram_notify_exit === 'boolean') {
                newTelegramNotifyExit = body.telegram_notify_exit ? 1 : 0;
            } else if (body.telegram_notify_exit === 0 || body.telegram_notify_exit === 1) {
                newTelegramNotifyExit = Number(body.telegram_notify_exit);
            } else {
                return res.status(400).json({ error: 'telegram_notify_exit must be a boolean.' });
            }
        }

        const hasChanges = (
            newMinPrice !== current.min_price ||
            newMinMarketCap !== current.min_market_cap ||
            newMinVolume !== current.min_volume ||
            newMinRvol !== current.min_rvol ||
            newMaxRvol !== current.max_rvol ||
            newMaxCandidatesPerLane !== (current.max_candidates_per_lane ?? 5) ||
            newMaxCloudResults !== (current.max_cloud_results ?? 1000) ||
            newMaxBuyingPower !== (current.max_buying_power ?? 100000.0) ||
            newAgentOrdersPerPage !== (current.agent_orders_per_page ?? 10) ||
            newPauseBuying !== (current.pause_buying ?? 0) ||
            newTradingMode !== (current.trading_mode || 'DAY') ||
            newDispatchInterval !== (current.agent_dispatch_interval_seconds ?? 60) ||
            newScanInterval !== (current.scan_interval_seconds ?? 300) ||
            newEntryStart !== String(current.entry_start || '09:45:00') ||
            newEntryCutoff !== String(current.entry_cutoff || '14:45:00') ||
            newModeExitEnforcement !== (current.mode_exit_enforcement_enabled ?? 0) ||
            newAllowScaleIn !== (current.allow_scale_in ?? 1) ||
            newRetentionEnabled !== (current.retention_enabled ?? 0) ||
            newDelibRetentionDays !== (current.deliberations_retention_days ?? 14) ||
            newCyclesRetentionDays !== (current.cycles_retention_days ?? 30) ||
            newKeepOrderLinked !== (current.keep_order_linked_deliberations ?? 1) ||
            newPruneBackups !== (current.prune_backup_files ?? 0) ||
            newFinnhubKey !== currentFinnhubKey ||
            newTelegramToken !== currentTelegramToken ||
            newTelegramChatId !== currentTelegramChatId ||
            newTelegramEnabled !== currentTelegramEnabled ||
            newTelegramNotifyEntry !== currentTelegramNotifyEntry ||
            newTelegramNotifyExit !== currentTelegramNotifyExit
        );

        if (!hasChanges) {
            return res.json({
                message: 'Tiada perubahan konfigurasi',
                config: {
                    min_price: current.min_price,
                    min_market_cap: current.min_market_cap,
                    min_volume: current.min_volume,
                    min_rvol: current.min_rvol,
                    max_rvol: current.max_rvol,
                    max_candidates_per_lane: current.max_candidates_per_lane ?? 5,
                    max_cloud_results: current.max_cloud_results ?? 1000,
                    max_buying_power: current.max_buying_power ?? 100000.0,
                    agent_orders_per_page: current.agent_orders_per_page ?? 10,
                    pause_buying: Boolean((current.pause_buying ?? 0) === 1),
                    trading_mode: String(current.trading_mode || 'DAY').toUpperCase(),
                    agent_dispatch_interval_seconds: current.agent_dispatch_interval_seconds ?? 60,
                    scan_interval_seconds: current.scan_interval_seconds ?? 300,
                    entry_start: String(current.entry_start || '09:45:00'),
                    entry_cutoff: String(current.entry_cutoff || '14:45:00'),
                    mode_exit_enforcement_enabled: Boolean((current.mode_exit_enforcement_enabled ?? 0) === 1),
                    allow_scale_in: (current.allow_scale_in ?? 1) !== 0,
                    retention_enabled: Boolean((current.retention_enabled ?? 0) === 1),
                    deliberations_retention_days: Number(current.deliberations_retention_days ?? 14),
                    cycles_retention_days: Number(current.cycles_retention_days ?? 30),
                    keep_order_linked_deliberations: (current.keep_order_linked_deliberations ?? 1) !== 0,
                    prune_backup_files: Boolean((current.prune_backup_files ?? 0) === 1),
                    finnhub_configured: Boolean(currentFinnhubKey),
                    finnhub_key_masked: maskSecretValue(currentFinnhubKey),
                    telegram_configured: Boolean(currentTelegramToken || process.env.TELEGRAM_BOT_TOKEN),
                    telegram_token_masked: maskSecretValue(currentTelegramToken || String(process.env.TELEGRAM_BOT_TOKEN || '').trim()),
                    telegram_chat_id: currentTelegramChatId || String(process.env.TELEGRAM_CHAT_ID || '').trim(),
                    telegram_enabled: Boolean(currentTelegramEnabled === 1),
                    telegram_notify_entry: Boolean(currentTelegramNotifyEntry === 1),
                    telegram_notify_exit: Boolean(currentTelegramNotifyExit === 1)
                },
                limits: SCREENER_CONFIG_LIMITS,
                updated_at: current.updated_at,
                updated_by: current.updated_by
            });
        }

        const now = new Date().toISOString();
        const user = String(req.authUser || 'anonymous').replace(/[\r\n]/g, '').slice(0, 100);

        const prevValues = JSON.stringify({
            min_price: current.min_price,
            min_market_cap: current.min_market_cap,
            min_volume: current.min_volume,
            min_rvol: current.min_rvol,
            max_rvol: current.max_rvol,
            max_candidates_per_lane: current.max_candidates_per_lane ?? 5,
            max_cloud_results: current.max_cloud_results ?? 1000,
            max_buying_power: current.max_buying_power ?? 100000.0,
            agent_orders_per_page: current.agent_orders_per_page ?? 10,
            pause_buying: current.pause_buying ?? 0,
            trading_mode: current.trading_mode || 'DAY',
            agent_dispatch_interval_seconds: current.agent_dispatch_interval_seconds ?? 60,
            scan_interval_seconds: current.scan_interval_seconds ?? 300,
            entry_start: String(current.entry_start || '09:45:00'),
            entry_cutoff: String(current.entry_cutoff || '14:45:00'),
            mode_exit_enforcement_enabled: current.mode_exit_enforcement_enabled ?? 0,
            allow_scale_in: current.allow_scale_in ?? 1,
            retention_enabled: current.retention_enabled ?? 0,
            deliberations_retention_days: current.deliberations_retention_days ?? 14,
            cycles_retention_days: current.cycles_retention_days ?? 30,
            keep_order_linked_deliberations: current.keep_order_linked_deliberations ?? 1,
            prune_backup_files: current.prune_backup_files ?? 0,
            finnhub_api_key: currentFinnhubKey ? '[REDACTED]' : '',
            telegram_bot_token: currentTelegramToken ? '[REDACTED]' : '',
            telegram_chat_id: currentTelegramChatId,
            telegram_enabled: currentTelegramEnabled,
            telegram_notify_entry: currentTelegramNotifyEntry,
            telegram_notify_exit: currentTelegramNotifyExit
        });

        const newValues = JSON.stringify({
            min_price: newMinPrice,
            min_market_cap: newMinMarketCap,
            min_volume: newMinVolume,
            min_rvol: newMinRvol,
            max_rvol: newMaxRvol,
            max_candidates_per_lane: newMaxCandidatesPerLane,
            max_cloud_results: newMaxCloudResults,
            max_buying_power: newMaxBuyingPower,
            agent_orders_per_page: newAgentOrdersPerPage,
            pause_buying: newPauseBuying,
            trading_mode: newTradingMode,
            agent_dispatch_interval_seconds: newDispatchInterval,
            scan_interval_seconds: newScanInterval,
            entry_start: newEntryStart,
            entry_cutoff: newEntryCutoff,
            mode_exit_enforcement_enabled: newModeExitEnforcement,
            allow_scale_in: newAllowScaleIn,
            retention_enabled: newRetentionEnabled,
            deliberations_retention_days: newDelibRetentionDays,
            cycles_retention_days: newCyclesRetentionDays,
            keep_order_linked_deliberations: newKeepOrderLinked,
            prune_backup_files: newPruneBackups,
            finnhub_api_key: newFinnhubKey ? '[REDACTED]' : '',
            telegram_bot_token: newTelegramToken ? '[REDACTED]' : '',
            telegram_chat_id: newTelegramChatId,
            telegram_enabled: newTelegramEnabled,
            telegram_notify_entry: newTelegramNotifyEntry,
            telegram_notify_exit: newTelegramNotifyExit
        });

        const updateStmt = db.prepare(`
            UPDATE screener_config
            SET min_price = ?, min_market_cap = ?, min_volume = ?, min_rvol = ?, max_rvol = ?, max_candidates_per_lane = ?, max_cloud_results = ?, max_buying_power = ?, agent_orders_per_page = ?, pause_buying = ?, trading_mode = ?, agent_dispatch_interval_seconds = ?, scan_interval_seconds = ?, entry_start = ?, entry_cutoff = ?, mode_exit_enforcement_enabled = ?, allow_scale_in = ?, retention_enabled = ?, deliberations_retention_days = ?, cycles_retention_days = ?, keep_order_linked_deliberations = ?, prune_backup_files = ?, finnhub_api_key = ?, telegram_bot_token = ?, telegram_chat_id = ?, telegram_enabled = ?, telegram_notify_entry = ?, telegram_notify_exit = ?, updated_at = ?, updated_by = ?
            WHERE id = 1
        `);
        updateStmt.run(newMinPrice, newMinMarketCap, newMinVolume, newMinRvol, newMaxRvol, newMaxCandidatesPerLane, newMaxCloudResults, newMaxBuyingPower, newAgentOrdersPerPage, newPauseBuying, newTradingMode, newDispatchInterval, newScanInterval, newEntryStart, newEntryCutoff, newModeExitEnforcement, newAllowScaleIn, newRetentionEnabled, newDelibRetentionDays, newCyclesRetentionDays, newKeepOrderLinked, newPruneBackups, newFinnhubKey, newTelegramToken, newTelegramChatId, newTelegramEnabled, newTelegramNotifyEntry, newTelegramNotifyExit, now, user);
        process.env.TRADING_MODE = newTradingMode;

        const auditStmt = db.prepare(`
            INSERT INTO screener_config_audit (timestamp, user, action, previous_values, new_values)
            VALUES (?, ?, 'UPDATE_CONFIG', ?, ?)
        `);
        auditStmt.run(now, user, prevValues, newValues);

        return res.json({
            message: 'Konfigurasi screener berjaya dikemas kini',
            config: {
                min_price: newMinPrice,
                min_market_cap: newMinMarketCap,
                min_volume: newMinVolume,
                min_rvol: newMinRvol,
                max_rvol: newMaxRvol,
                max_candidates_per_lane: newMaxCandidatesPerLane,
                max_cloud_results: newMaxCloudResults,
                max_buying_power: newMaxBuyingPower,
                agent_orders_per_page: newAgentOrdersPerPage,
                pause_buying: Boolean(newPauseBuying === 1),
                trading_mode: newTradingMode,
                agent_dispatch_interval_seconds: newDispatchInterval,
                scan_interval_seconds: newScanInterval,
                entry_start: newEntryStart,
                entry_cutoff: newEntryCutoff,
                mode_exit_enforcement_enabled: Boolean(newModeExitEnforcement === 1),
                allow_scale_in: Boolean(newAllowScaleIn === 1),
                retention_enabled: Boolean(newRetentionEnabled === 1),
                deliberations_retention_days: newDelibRetentionDays,
                cycles_retention_days: newCyclesRetentionDays,
                keep_order_linked_deliberations: Boolean(newKeepOrderLinked === 1),
                prune_backup_files: Boolean(newPruneBackups === 1),
                finnhub_configured: Boolean(newFinnhubKey),
                finnhub_key_masked: maskSecretValue(newFinnhubKey),
                telegram_configured: Boolean(newTelegramToken || process.env.TELEGRAM_BOT_TOKEN),
                telegram_token_masked: maskSecretValue(newTelegramToken || String(process.env.TELEGRAM_BOT_TOKEN || '').trim()),
                telegram_chat_id: newTelegramChatId || String(process.env.TELEGRAM_CHAT_ID || '').trim(),
                telegram_enabled: Boolean(newTelegramEnabled === 1),
                telegram_notify_entry: Boolean(newTelegramNotifyEntry === 1),
                telegram_notify_exit: Boolean(newTelegramNotifyExit === 1)
            },
            limits: SCREENER_CONFIG_LIMITS,
            updated_at: now,
            updated_by: user
        });
    } catch (err) {
        console.error('[Dashboard] Error updating screener config:', err);
        return res.status(500).json({ error: 'Gagal mengemas kini konfigurasi screener: ' + err.message });
    }
});

// Endpoint: Send test Telegram notification using saved settings
app.post('/api/telegram/test', authenticateDashboard, async (req, res) => {
    try {
        const db = getScreenerDb();
        const row = db.prepare('SELECT telegram_bot_token, telegram_chat_id FROM screener_config WHERE id = 1').get();
        const token = String((row && row.telegram_bot_token) || process.env.TELEGRAM_BOT_TOKEN || '').trim();
        const chatId = String((row && row.telegram_chat_id) || process.env.TELEGRAM_CHAT_ID || '').trim();

        if (!token || !chatId) {
            return res.status(400).json({ error: 'Telegram Bot Token and Chat ID must be saved before sending a test alert.' });
        }

        const now = new Date();
        const fmtZone = (tz) => {
            const parts = new Intl.DateTimeFormat('en-CA', {
                timeZone: tz,
                year: 'numeric',
                month: '2-digit',
                day: '2-digit',
                hour: '2-digit',
                minute: '2-digit',
                second: '2-digit',
                hourCycle: 'h23',
            }).formatToParts(now);
            const map = {};
            for (const p of parts) {
                if (p.type !== 'literal') map[p.type] = p.value;
            }
            const hr = map.hour === '24' ? '00' : map.hour;
            return `${map.year}-${map.month}-${map.day} ${hr}:${map.minute}:${map.second}`;
        };
        const nowText = `${fmtZone('Asia/Kuala_Lumpur')} MYT | ${fmtZone('America/New_York')} NY`;
        const tgUrl = `https://api.telegram.org/bot${token}/sendMessage`;
        const tgRes = await fetch(tgUrl, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({
                chat_id: chatId,
                text: `[TEST] Stock Trader Telegram alerts are connected.\nTime: ${nowText}`,
                disable_web_page_preview: true,
            }),
            signal: AbortSignal.timeout(5000),
        });

        if (!tgRes.ok) {
            console.warn(`[Dashboard] Telegram test failed with HTTP ${tgRes.status} (token redacted).`);
            return res.status(502).json({ error: `Telegram API rejected the test message (HTTP ${tgRes.status}).` });
        }

        const data = await tgRes.json().catch(() => ({}));
        if (!data || data.ok !== true) {
            console.warn('[Dashboard] Telegram test returned ok=false (token redacted).');
            return res.status(502).json({ error: 'Telegram API returned an error for the test message.' });
        }

        return res.json({ status: 'OK', message: 'Test Telegram message sent successfully.' });
    } catch (err) {
        const isTimeout = err && (err.name === 'TimeoutError' || err.name === 'AbortError');
        if (isTimeout) {
            console.warn('[Dashboard] Telegram test timed out after 5s (token redacted).');
            return res.status(504).json({ error: 'Telegram API request timed out after 5 seconds.' });
        }
        console.warn('[Dashboard] Telegram test error:', err ? err.name : 'UnknownError', '(token redacted)');
        return res.status(502).json({ error: 'Failed to reach Telegram API.' });
    }
});

// Endpoint: Pertukaran Mod Dagangan Interaktif (DAY vs SWING) - HOM-351
app.post('/api/trading-mode', authenticateDashboard, async (req, res) => {
    try {
        if (!req.body || typeof req.body !== 'object') {
            return res.status(400).json({ error: 'Body must be a valid JSON object.' });
        }
        const { mode } = req.body;
        if (!mode || typeof mode !== 'string' || !mode.trim()) {
            return res.status(400).json({ error: 'Parameter "mode" (string: DAY or SWING) is required.' });
        }
        const normalizedMode = mode.trim().toUpperCase();
        if (normalizedMode !== 'DAY' && normalizedMode !== 'SWING') {
            return res.status(400).json({ error: 'Invalid trading mode. Accepted values: "DAY" or "SWING".' });
        }

        const db = getScreenerDb();
        const current = db.prepare('SELECT trading_mode FROM screener_config WHERE id = 1').get();
        const prevMode = current && current.trading_mode ? current.trading_mode : 'DAY';
        const now = new Date().toISOString();
        const user = String(req.authUser || 'anonymous').replace(/[\r\n]/g, '').slice(0, 100);

        db.prepare('UPDATE screener_config SET trading_mode = ?, updated_at = ?, updated_by = ? WHERE id = 1').run(normalizedMode, now, user);
        db.prepare(`
            INSERT INTO screener_config_audit (timestamp, user, action, previous_values, new_values)
            VALUES (?, ?, 'UPDATE_TRADING_MODE', ?, ?)
        `).run(now, user, JSON.stringify({ trading_mode: prevMode }), JSON.stringify({ trading_mode: normalizedMode }));

        process.env.TRADING_MODE = normalizedMode;

        return res.json({
            status: 'OK',
            trading_mode: normalizedMode,
            message: `Mod dagangan berjaya ditukar kepada ${normalizedMode}.`
        });
    } catch (err) {
        console.error('[Dashboard] Error toggling trading_mode:', err);
        return res.status(500).json({ error: 'Gagal mengemas kini mod dagangan: ' + err.message });
    }
});

app.get('/api/screener/config/audit', authenticateDashboard, (req, res) => {
    try {
        const db = getScreenerDb();
        const rows = db.prepare('SELECT id, timestamp, user, action, previous_values, new_values FROM screener_config_audit ORDER BY id DESC LIMIT 20').all();
        return res.json({ audit: rows || [] });
    } catch (err) {
        console.error('[Dashboard] Error fetching screener config audit:', err);
        return res.status(500).json({ error: 'Gagal membaca log audit: ' + err.message });
    }
});

// --- K-Line Quota Reader (node:sqlite) & Moomoo Quota Normalizer ---
function getActiveWatchlistSymbols(customWatchlistPath = null) {
    const watchlistFilePath = customWatchlistPath || path.join(SHARED_DATA_DIR, 'watchlist.json');
    const activeWatchlistSymbols = new Set();
    if (fs.existsSync(watchlistFilePath)) {
        try {
            const rawWl = JSON.parse(fs.readFileSync(watchlistFilePath, 'utf8'));
            const wlArr = Array.isArray(rawWl?.watchlist) ? rawWl.watchlist : [];
            for (const item of wlArr) {
                if (item && item.symbol) {
                    activeWatchlistSymbols.add(String(item.symbol).trim().toUpperCase());
                }
            }
        } catch (e) {
            console.warn('[Dashboard] Could not parse watchlist.json for quota status:', e.message);
        }
    }
    return activeWatchlistSymbols;
}

function enrichMoomooDetailList(detailList, activeWatchlistSymbols, referenceTime = new Date()) {
    if (!Array.isArray(detailList)) return [];
    const nowMs = referenceTime.getTime();
    return detailList.map(item => {
        const rawCode = (item && (item.code || item.symbol)) ? String(item.code || item.symbol) : '';
        const cleanSym = rawCode.trim().toUpperCase();
        const symWithoutPrefix = cleanSym.replace(/^[A-Z]+\./, '');
        const inWatchlist = activeWatchlistSymbols.has(cleanSym) ||
                            activeWatchlistSymbols.has(symWithoutPrefix) ||
                            Array.from(activeWatchlistSymbols).some(s => s.endsWith('.' + cleanSym) || cleanSym.endsWith('.' + s));

        let expiresAt = null;
        let daysRemaining = null;
        let isExpired = false;

        const reqTime = item && item.request_time ? String(item.request_time) : null;
        if (reqTime) {
            const reqDate = new Date(reqTime);
            if (!isNaN(reqDate.getTime())) {
                const expDate = new Date(reqDate.getTime() + 30 * 24 * 60 * 60 * 1000);
                expiresAt = expDate.toISOString();
                const diffMs = expDate.getTime() - nowMs;
                daysRemaining = Math.max(0, Math.ceil(diffMs / (1000 * 60 * 60 * 24)));
                isExpired = diffMs <= 0;
            }
        }

        return {
            symbol: cleanSym,
            code: cleanSym,
            name: (item && item.name) ? item.name : 'N/A',
            request_time: reqTime,
            expires_at: expiresAt,
            days_remaining: daysRemaining,
            in_watchlist: inWatchlist,
            status: isExpired ? 'EXPIRED' : 'ACTIVE'
        };
    });
}

function getKlineQuotaData(customDbPath = null, customWatchlistPath = null, totalQuotaOverride = null) {
    const quotaDbPath = customDbPath || path.join(SHARED_DATA_DIR, 'quota_tracker.sqlite');
    const envFallback = Number(process.env.MAX_KLINE_30D_SYMBOLS);
    const fallbackTotal = (Number.isFinite(envFallback) && envFallback > 0) ? Math.floor(envFallback) : 100;
    const overrideTotal = (typeof totalQuotaOverride === 'number' && Number.isFinite(totalQuotaOverride) && totalQuotaOverride > 0)
        ? Math.floor(totalQuotaOverride)
        : null;
    const initialTotal = overrideTotal ?? fallbackTotal;
    const now = new Date();
    const nowMs = now.getTime();
    const activeWatchlistSymbols = getActiveWatchlistSymbols(customWatchlistPath);

    if (!fs.existsSync(quotaDbPath)) {
        return {
            total_quota: initialTotal,
            used_quota: 0,
            remaining_quota: initialTotal,
            percent_used: 0.0,
            status: 'HEALTHY',
            as_of: now.toISOString(),
            symbols: [],
            db_exists: false
        };
    }

    let db;
    try {
        db = new DatabaseSync(quotaDbPath, { readOnly: true });
        const tableCheck = db.prepare("SELECT name FROM sqlite_master WHERE type='table' AND name='kline_quota_history'").get();
        if (!tableCheck) {
            db.close();
            return {
                total_quota: initialTotal,
                used_quota: 0,
                remaining_quota: initialTotal,
                percent_used: 0.0,
                status: 'HEALTHY',
                as_of: now.toISOString(),
                symbols: [],
                db_exists: false
            };
        }

        let syncedTotal = null;
        try {
            const syncTableCheck = db.prepare("SELECT name FROM sqlite_master WHERE type='table' AND name='opend_quota_sync'").get();
            if (syncTableCheck) {
                const syncRow = db.prepare("SELECT total_quota FROM opend_quota_sync WHERE id = 1").get();
                if (syncRow && Number.isFinite(Number(syncRow.total_quota)) && Number(syncRow.total_quota) > 0) {
                    syncedTotal = Math.floor(Number(syncRow.total_quota));
                }
            }
        } catch (syncErr) {
            console.warn('[Dashboard] Could not read opend_quota_sync:', syncErr.message);
        }

        const totalQuota = overrideTotal ?? syncedTotal ?? fallbackTotal;

        const rows = db.prepare(`
            SELECT symbol, first_requested_at, expires_at, request_count
            FROM kline_quota_history
            ORDER BY expires_at ASC, symbol ASC
        `).all();

        db.close();

        const symbols = (rows || []).map(row => {
            const expDate = new Date(row.expires_at);
            const expMs = expDate.getTime();
            const diffMs = expMs - nowMs;
            const daysRemaining = Number.isFinite(expMs)
                ? Math.max(0, Math.ceil(diffMs / (1000 * 60 * 60 * 24)))
                : 0;
            const isExpired = Number.isFinite(expMs) ? (diffMs <= 0) : true;

            const cleanSym = String(row.symbol || '').trim().toUpperCase();
            const symWithoutPrefix = cleanSym.replace(/^[A-Z]+\./, '');
            const inWatchlist = activeWatchlistSymbols.has(cleanSym) ||
                                activeWatchlistSymbols.has(symWithoutPrefix) ||
                                Array.from(activeWatchlistSymbols).some(s => s.endsWith('.' + cleanSym) || cleanSym.endsWith('.' + s));

            return {
                symbol: row.symbol,
                first_requested_at: row.first_requested_at,
                expires_at: row.expires_at,
                request_count: Number(row.request_count) || 1,
                days_remaining: daysRemaining,
                status: isExpired ? 'EXPIRED' : 'ACTIVE',
                in_watchlist: inWatchlist
            };
        });

        const activeSymbols = symbols.filter(s => s.status === 'ACTIVE');
        const usedQuota = activeSymbols.length;
        const remainingQuota = Math.max(0, totalQuota - usedQuota);
        const percentUsed = totalQuota > 0 ? Number(((usedQuota / totalQuota) * 100).toFixed(1)) : 0.0;

        let status = 'HEALTHY';
        if (percentUsed >= 90) {
            status = 'CRITICAL';
        } else if (percentUsed >= 75) {
            status = 'WARNING';
        }

        return {
            total_quota: totalQuota,
            used_quota: usedQuota,
            remaining_quota: remainingQuota,
            percent_used: percentUsed,
            status,
            as_of: now.toISOString(),
            symbols,
            db_exists: true
        };
    } catch (err) {
        if (db) {
            try { db.close(); } catch (e) {}
        }
        console.error('[Dashboard] Error reading kline quota db:', err);
        throw err;
    }
}

function getRealtimeQuotaSummary(customDbPath = null, totalSlotsOverride = null) {
    const quotaDbPath = customDbPath || path.join(SHARED_DATA_DIR, 'quota_tracker.sqlite');
    const envFallback = Number(process.env.MAX_KLINE_30D_SYMBOLS);
    const fallbackTotal = (Number.isFinite(envFallback) && envFallback > 0) ? Math.floor(envFallback) : 100;
    const overrideTotal = (typeof totalSlotsOverride === 'number' && Number.isFinite(totalSlotsOverride) && totalSlotsOverride > 0)
        ? Math.floor(totalSlotsOverride)
        : null;

    const emptyResult = {
        subscribed_symbols: null,
        used_slots: null,
        total_slots: overrideTotal ?? fallbackTotal,
        remaining_slots: null,
        available: false
    };

    if (!fs.existsSync(quotaDbPath)) {
        return emptyResult;
    }

    let db;
    try {
        db = new DatabaseSync(quotaDbPath, { readOnly: true });
        const rtTableCheck = db.prepare("SELECT name FROM sqlite_master WHERE type='table' AND name='realtime_subscriptions'").get();
        if (!rtTableCheck) {
            db.close();
            return emptyResult;
        }
        let syncedTotal = null;
        const syncTableCheck = db.prepare("SELECT name FROM sqlite_master WHERE type='table' AND name='opend_quota_sync'").get();
        if (syncTableCheck) {
            const syncRow = db.prepare("SELECT total_quota FROM opend_quota_sync WHERE id = 1").get();
            if (syncRow && typeof syncRow.total_quota !== 'boolean' && Number.isFinite(Number(syncRow.total_quota)) && Number(syncRow.total_quota) > 0) {
                syncedTotal = Math.floor(Number(syncRow.total_quota));
            }
        }
        const row = db.prepare("SELECT COUNT(*) as cnt, COALESCE(SUM(slots_used), 0) as used_slots FROM realtime_subscriptions").get();
        db.close();

        const subscribedSymbols = Math.max(0, Number(row?.cnt) || 0);
        const rawUsedSlots = row?.used_slots != null &&
            typeof row.used_slots !== 'boolean' &&
            !(typeof row.used_slots === 'string' && row.used_slots.trim() === '') &&
            Number.isFinite(Number(row.used_slots))
            ? Number(row.used_slots)
            : (subscribedSymbols * 2);
        const usedSlots = Math.max(0, rawUsedSlots);
        const totalSlots = overrideTotal ?? syncedTotal ?? fallbackTotal;
        const remainingSlots = Math.max(0, totalSlots - usedSlots);

        return {
            subscribed_symbols: subscribedSymbols,
            used_slots: usedSlots,
            total_slots: totalSlots,
            remaining_slots: remainingSlots,
            available: true
        };
    } catch (err) {
        if (db) {
            try { db.close(); } catch (e) {}
        }
        console.warn('[Dashboard] Could not read realtime_subscriptions:', err.message);
        return emptyResult;
    }
}

let moomooQuotaCache = {
    data: null,
    cachedAt: 0
};

async function getMoomooOpenApiQuota(customBridgeUrl = null, forceRefresh = false) {
    const now = Date.now();
    if (!forceRefresh && moomooQuotaCache.data && (now - moomooQuotaCache.cachedAt < 30000)) {
        return {
            ...moomooQuotaCache.data,
            cache_hit: true,
            cached_at: new Date(moomooQuotaCache.cachedAt).toISOString()
        };
    }
    const targetUrl = customBridgeUrl || BRIDGE_URL;
    if (!BRIDGE_SERVICE_TOKEN) {
        return {
            status: 'UNAVAILABLE',
            connected: false,
            used_quota: null,
            remain_quota: null,
            total_quota: null,
            detail_list: [],
            cache_hit: false,
            cached_at: new Date(now).toISOString(),
            error: 'Bridge service token not configured'
        };
    }
    try {
        const bridgeRes = await axios.get(`${targetUrl}/api/v1/screener/moomoo-quota`, {
            headers: { 'X-Service-Token': BRIDGE_SERVICE_TOKEN },
            timeout: 2500
        });
        const result = {
            ...bridgeRes.data,
            cache_hit: false,
            cached_at: new Date(now).toISOString()
        };
        moomooQuotaCache = {
            data: bridgeRes.data,
            cachedAt: now
        };
        return result;
    } catch (err) {
        if (forceRefresh) {
            moomooQuotaCache = { data: null, cachedAt: 0 };
        }
        let errMsg = (err.response && err.response.data && (err.response.data.detail || err.response.data.error)) || err.message;
        if (/ECONNREFUSED|Connection refused|not reachable|ENOTFOUND|EAI_AGAIN|connect/i.test(errMsg)) {
            errMsg = 'Unable to connect to Moomoo OpenD';
        } else if (/ETIMEDOUT|timeout/i.test(errMsg)) {
            errMsg = 'Connection to Moomoo OpenD timed out';
        }
        return {
            status: 'UNAVAILABLE',
            connected: false,
            used_quota: null,
            remain_quota: null,
            total_quota: null,
            detail_list: [],
            cache_hit: false,
            cached_at: new Date(now).toISOString(),
            error: errMsg
        };
    }
}

app.get('/api/screener/kline-quota', authenticateDashboard, async (req, res) => {
    try {
        const forceParam = String(req.query?.force || '').toLowerCase();
        const forceRefresh = forceParam === '1' || forceParam === 'true';
        const moomooQuota = await getMoomooOpenApiQuota(null, forceRefresh);
        const liveTotalQuota = (moomooQuota && moomooQuota.connected && typeof moomooQuota.total_quota === 'number' && Number.isFinite(moomooQuota.total_quota) && moomooQuota.total_quota > 0)
            ? moomooQuota.total_quota
            : null;
        const quotaData = getKlineQuotaData(null, null, liveTotalQuota);
        const realtimeQuota = getRealtimeQuotaSummary(null, liveTotalQuota);
        const activeWatchlistSymbols = getActiveWatchlistSymbols();

        let enrichedMoomooQuota = { ...moomooQuota };
        if (moomooQuota && moomooQuota.connected && Array.isArray(moomooQuota.detail_list)) {
            enrichedMoomooQuota.detail_list = enrichMoomooDetailList(moomooQuota.detail_list, activeWatchlistSymbols);
        } else {
            enrichedMoomooQuota.detail_list = [];
        }

        return res.json({
            ...quotaData,
            realtime_quota: realtimeQuota,
            moomoo_quota: enrichedMoomooQuota,
            moomoo_counters: enrichedMoomooQuota.detail_list,
            opend_connected: Boolean(moomooQuota && moomooQuota.connected),
            cache_hit: Boolean(moomooQuota && moomooQuota.cache_hit),
            cached_at: moomooQuota?.cached_at || null
        });
    } catch (err) {
        console.error('[Dashboard] Error fetching kline quota data:', err);
        return res.status(500).json({ error: 'Gagal membaca data kuota K-line: ' + err.message });
    }
});

// In-Memory K-Line Cache
const klineCacheMap = new Map();

function getKlineTtlMs(interval) {
    if (interval === 'day') {
        return 30 * 1000; // 30s
    }
    return 10 * 1000; // 10s for 15m, 5m, 1m
}

app.get('/api/kline', authenticateDashboard, async (req, res) => {
    try {
        const symbol = req.query.symbol;
        if (!symbol || typeof symbol !== 'string') {
            return res.status(400).json({ error: 'Symbol parameter is required' });
        }
        const interval = String(req.query.interval || 'day').toLowerCase();
        const parsedNum = parseInt(req.query.num ?? '100', 10);
        const num = Number.isFinite(parsedNum) ? Math.max(10, Math.min(1000, parsedNum)) : 100;
        const rawAcquire = typeof req.query.acquire_sub === 'string' ? req.query.acquire_sub.trim().toLowerCase() : '';
        const acquireSubParam = (rawAcquire === 'true' || rawAcquire === 'false') ? rawAcquire : undefined;

        const cacheKey = `${symbol.toUpperCase()}:${interval}:${num}`;
        const cached = klineCacheMap.get(cacheKey);
        const ttl = getKlineTtlMs(interval);
        const now = Date.now();

        if (cached && (now - cached.timestamp < ttl)) {
            return res.json({
                ...cached.data,
                cached: true
            });
        }

        if (!BRIDGE_SERVICE_TOKEN) {
            return res.status(503).json({
                status: 'UNAVAILABLE',
                connected: false,
                symbol,
                interval,
                candles: [],
                error: 'Bridge service token is not configured'
            });
        }

        const targetUrl = BRIDGE_URL || 'http://mcp-bridge:8000';
        const bridgeParams = { symbol, interval, num };
        if (acquireSubParam !== undefined) {
            bridgeParams.acquire_sub = acquireSubParam;
        }
        const bridgeRes = await axios.get(`${targetUrl}/api/v1/kline`, {
            params: bridgeParams,
            headers: { 'X-Service-Token': BRIDGE_SERVICE_TOKEN },
            timeout: 6000
        });

        const result = bridgeRes.data;
        if (result.status === 'HEALTHY') {
            klineCacheMap.set(cacheKey, {
                data: result,
                timestamp: now
            });
        }

        return res.json({
            ...result,
            cached: false
        });
    } catch (err) {
        let errMsg = (err.response && err.response.data && (err.response.data.detail || err.response.data.error)) || err.message;
        if (/ECONNREFUSED|Connection refused|not reachable|ENOTFOUND|EAI_AGAIN|connect/i.test(errMsg)) {
            errMsg = 'Unable to connect to Moomoo OpenD';
        } else if (/ETIMEDOUT|timeout/i.test(errMsg)) {
            errMsg = 'Connection to Moomoo OpenD timed out';
        }
        return res.status(200).json({
            status: 'UNAVAILABLE',
            connected: false,
            symbol: req.query.symbol || '',
            interval: req.query.interval || 'day',
            candles: [],
            error: errMsg
        });
    }
});

app.post('/api/kline/release', authenticateDashboard, async (req, res) => {
    try {
        let body = req.body;
        if (typeof body === 'string') {
            try { body = JSON.parse(body); } catch (e) {}
        }
        const { symbol, interval } = body || {};
        if (!symbol || typeof symbol !== 'string') {
            return res.status(400).json({ error: 'Symbol parameter is required' });
        }
        if (!BRIDGE_SERVICE_TOKEN) {
            return res.status(200).json({ status: 'OK', released: symbol, active: false });
        }
        const targetUrl = BRIDGE_URL || 'http://mcp-bridge:8000';
        const bridgeRes = await axios.post(`${targetUrl}/api/v1/kline/release`, {
            symbol,
            interval: interval || 'day'
        }, {
            headers: {
                'Content-Type': 'application/json',
                'X-Service-Token': BRIDGE_SERVICE_TOKEN
            },
            timeout: 4000
        });
        return res.json(bridgeRes.data);
    } catch (err) {
        return res.status(200).json({ status: 'OK', released: req.body?.symbol, error: err.message });
    }
});

app.get('/api/kline/subscriptions', authenticateDashboard, async (req, res) => {
    try {
        if (!BRIDGE_SERVICE_TOKEN) {
            return res.status(500).json({ error: 'Bridge service token is not configured' });
        }
        const targetUrl = BRIDGE_URL || 'http://mcp-bridge:8000';
        const bridgeRes = await axios.get(`${targetUrl}/api/v1/kline/subscriptions`, {
            headers: { 'X-Service-Token': BRIDGE_SERVICE_TOKEN },
            timeout: 4000
        });
        return res.json(bridgeRes.data);
    } catch (err) {
        console.error('[Dashboard] Error fetching kline subscriptions from bridge:', err.message);
        return res.status(502).json({
            error: 'Gagal menghubungi pelayan Bridge K-line: ' + (err.response?.data?.error || err.message)
        });
    }
});

app.get('/api/data', authenticateDashboard, async (req, res) => {
    const watchlistFile = path.join(SHARED_DATA_DIR, 'watchlist.json');
    const sentinelFile = path.join(SHARED_DATA_DIR, 'sentinel_status.json');

    let watchlist = null;
    let sentinel = null;

    if (fs.existsSync(watchlistFile)) {
        try {
            watchlist = JSON.parse(fs.readFileSync(watchlistFile, 'utf8'));
        } catch (e) {}
    }

    if (fs.existsSync(sentinelFile)) {
        try {
            sentinel = JSON.parse(fs.readFileSync(sentinelFile, 'utf8'));
        } catch (e) {}
    }

    const moomooQuota = await getMoomooOpenApiQuota();

    res.json({
        user: req.authUser,
        watchlist,
        sentinel,
        moomoo_quota: moomooQuota,
        timestamp: new Date().toISOString()
    });
});

// Agent Coordination & Paper Trading Simulation Proxy Endpoints (HOM-291)
app.get('/api/agents/retention/status', authenticateDashboard, async (req, res) => {
    try {
        if (!BRIDGE_SERVICE_TOKEN) {
            return res.status(500).json({ error: 'Bridge service token is not configured' });
        }
        const targetUrl = BRIDGE_URL || 'http://mcp-bridge:8000';
        const bridgeRes = await axios.get(`${targetUrl}/api/v1/agents/retention/status`, {
            headers: { 'X-Service-Token': BRIDGE_SERVICE_TOKEN },
            timeout: 15000
        });
        return res.json(bridgeRes.data);
    } catch (err) {
        const statusCode = err?.response?.status || 502;
        return res.status(statusCode).json({ error: err?.response?.data?.detail || err.message || 'Failed to read retention status' });
    }
});

app.post('/api/agents/retention/preview', authenticateDashboard, async (req, res) => {
    try {
        if (!BRIDGE_SERVICE_TOKEN) {
            return res.status(500).json({ error: 'Bridge service token is not configured' });
        }
        const targetUrl = BRIDGE_URL || 'http://mcp-bridge:8000';
        const bridgeRes = await axios.post(`${targetUrl}/api/v1/agents/retention/preview`, req.body || {}, {
            headers: { 'X-Service-Token': BRIDGE_SERVICE_TOKEN },
            timeout: 30000
        });
        return res.json(bridgeRes.data);
    } catch (err) {
        const statusCode = err?.response?.status || 502;
        return res.status(statusCode).json({ error: err?.response?.data?.detail || err.message || 'Failed to preview retention cleanup' });
    }
});

app.post('/api/agents/retention/run', authenticateDashboard, async (req, res) => {
    try {
        if (!BRIDGE_SERVICE_TOKEN) {
            return res.status(500).json({ error: 'Bridge service token is not configured' });
        }
        const targetUrl = BRIDGE_URL || 'http://mcp-bridge:8000';
        const bridgeRes = await axios.post(`${targetUrl}/api/v1/agents/retention/run`, req.body || {}, {
            headers: { 'X-Service-Token': BRIDGE_SERVICE_TOKEN },
            timeout: 120000
        });
        return res.json(bridgeRes.data);
    } catch (err) {
        const statusCode = err?.response?.status || 502;
        return res.status(statusCode).json({ error: err?.response?.data?.detail || err.message || 'Failed to run retention cleanup' });
    }
});

// Backtest Replay API Proxy Endpoints (Phase 3)
const BACKTEST_RUN_ID_RE = /^[A-Za-z0-9_-]{1,64}$/;

function ensureBridgeToken(res) {
    if (!BRIDGE_SERVICE_TOKEN) {
        res.status(500).json({ error: 'Bridge service token is not configured' });
        return null;
    }
    return BRIDGE_URL || 'http://mcp-bridge:8000';
}

function handleBacktestProxyError(res, err, fallbackMsg) {
    const statusCode = err?.response?.status || 502;
    const detail = err?.response?.data?.detail ?? err?.response?.data?.error;
    let safeError = fallbackMsg;
    if (typeof detail === 'string' && detail.trim()) {
        safeError = detail;
    } else if (Array.isArray(detail) && detail.length > 0) {
        const parts = detail
            .map((d) => {
                if (typeof d === 'string') return d;
                if (d && typeof d.msg === 'string') {
                    const loc = Array.isArray(d.loc) ? d.loc.filter((p) => p !== 'body').join('.') : '';
                    return loc ? `${loc}: ${d.msg}` : d.msg;
                }
                return null;
            })
            .filter(Boolean);
        if (parts.length > 0) safeError = parts.join('; ');
    }
    return res.status(statusCode).json({ error: safeError });
}

app.post('/api/backtest/run', authenticateDashboard, async (req, res) => {
    const targetUrl = ensureBridgeToken(res);
    if (!targetUrl) return;
    try {
        const bridgeRes = await axios.post(`${targetUrl}/api/v1/backtest/run`, req.body || {}, {
            headers: { 'X-Service-Token': BRIDGE_SERVICE_TOKEN },
            timeout: 15000
        });
        return res.status(bridgeRes.status || 202).json(bridgeRes.data);
    } catch (err) {
        return handleBacktestProxyError(res, err, 'Failed to start backtest run');
    }
});

app.get('/api/backtest/runs', authenticateDashboard, async (req, res) => {
    const targetUrl = ensureBridgeToken(res);
    if (!targetUrl) return;
    const rawLimit = req.query.limit === undefined ? '20' : req.query.limit;
    const rawOffset = req.query.offset === undefined ? '0' : req.query.offset;
    if (typeof rawLimit !== 'string' || typeof rawOffset !== 'string' || !/^\d+$/.test(rawLimit) || !/^\d+$/.test(rawOffset)) {
        return res.status(422).json({ error: 'Invalid pagination parameters (limit 1-100, offset >= 0)' });
    }
    const limit = Number(rawLimit);
    const offset = Number(rawOffset);
    if (!Number.isInteger(limit) || limit < 1 || limit > 100 || !Number.isInteger(offset) || offset < 0) {
        return res.status(422).json({ error: 'Invalid pagination parameters (limit 1-100, offset >= 0)' });
    }
    try {
        const bridgeRes = await axios.get(`${targetUrl}/api/v1/backtest/runs`, {
            params: { limit, offset },
            headers: { 'X-Service-Token': BRIDGE_SERVICE_TOKEN },
            timeout: 15000
        });
        return res.json(bridgeRes.data);
    } catch (err) {
        return handleBacktestProxyError(res, err, 'Failed to list backtest runs');
    }
});

app.get('/api/backtest/runs/:runId', authenticateDashboard, async (req, res) => {
    const targetUrl = ensureBridgeToken(res);
    if (!targetUrl) return;
    const runId = String(req.params.runId || '').trim();
    if (!BACKTEST_RUN_ID_RE.test(runId)) {
        return res.status(400).json({ error: 'Invalid run_id format' });
    }
    try {
        const bridgeRes = await axios.get(`${targetUrl}/api/v1/backtest/runs/${encodeURIComponent(runId)}`, {
            headers: { 'X-Service-Token': BRIDGE_SERVICE_TOKEN },
            timeout: 15000
        });
        return res.json(bridgeRes.data);
    } catch (err) {
        return handleBacktestProxyError(res, err, 'Failed to load backtest run detail');
    }
});

app.post('/api/backtest/runs/:runId/cancel', authenticateDashboard, async (req, res) => {
    const targetUrl = ensureBridgeToken(res);
    if (!targetUrl) return;
    const runId = String(req.params.runId || '').trim();
    if (!BACKTEST_RUN_ID_RE.test(runId)) {
        return res.status(400).json({ error: 'Invalid run_id format' });
    }
    try {
        const bridgeRes = await axios.post(`${targetUrl}/api/v1/backtest/runs/${encodeURIComponent(runId)}/cancel`, {}, {
            headers: { 'X-Service-Token': BRIDGE_SERVICE_TOKEN },
            timeout: 15000
        });
        return res.json(bridgeRes.data);
    } catch (err) {
        return handleBacktestProxyError(res, err, 'Failed to cancel backtest run');
    }
});

app.delete('/api/backtest/runs/:runId', authenticateDashboard, async (req, res) => {
    const targetUrl = ensureBridgeToken(res);
    if (!targetUrl) return;
    const runId = String(req.params.runId || '').trim();
    if (!BACKTEST_RUN_ID_RE.test(runId)) {
        return res.status(400).json({ error: 'Invalid run_id format' });
    }
    try {
        const bridgeRes = await axios.delete(`${targetUrl}/api/v1/backtest/runs/${encodeURIComponent(runId)}`, {
            headers: { 'X-Service-Token': BRIDGE_SERVICE_TOKEN },
            timeout: 15000
        });
        return res.json(bridgeRes.data);
    } catch (err) {
        return handleBacktestProxyError(res, err, 'Failed to delete backtest run');
    }
});

app.get('/api/backtest/cache-status', authenticateDashboard, async (req, res) => {
    const targetUrl = ensureBridgeToken(res);
    if (!targetUrl) return;
    try {
        const bridgeRes = await axios.get(`${targetUrl}/api/v1/backtest/cache-status`, {
            headers: { 'X-Service-Token': BRIDGE_SERVICE_TOKEN },
            timeout: 15000
        });
        return res.json(bridgeRes.data);
    } catch (err) {
        return handleBacktestProxyError(res, err, 'Failed to read backtest cache status');
    }
});

app.get('/api/agents/retrospectives', authenticateDashboard, async (req, res) => {
    try {
        if (!BRIDGE_SERVICE_TOKEN) {
            return res.status(500).json({ error: 'Bridge service token is not configured' });
        }
        const targetUrl = BRIDGE_URL || 'http://mcp-bridge:8000';
        const limit = req.query.limit || 30;
        const bridgeRes = await axios.get(`${targetUrl}/api/v1/agents/retrospectives`, {
            params: { limit },
            headers: { 'X-Service-Token': BRIDGE_SERVICE_TOKEN },
            timeout: 15000
        });
        return res.json(bridgeRes.data);
    } catch (err) {
        const statusCode = err?.response?.status || 502;
        return res.status(statusCode).json({ error: err?.response?.data?.detail || err.message || 'Failed to fetch retrospectives' });
    }
});

app.post('/api/agents/retrospectives/generate', authenticateDashboard, async (req, res) => {
    try {
        if (!BRIDGE_SERVICE_TOKEN) {
            return res.status(500).json({ error: 'Bridge service token is not configured' });
        }
        const targetUrl = BRIDGE_URL || 'http://mcp-bridge:8000';
        const bridgeRes = await axios.post(`${targetUrl}/api/v1/agents/retrospectives/generate`, req.body || {}, {
            headers: { 'X-Service-Token': BRIDGE_SERVICE_TOKEN },
            timeout: 30000
        });
        return res.json(bridgeRes.data);
    } catch (err) {
        const statusCode = err?.response?.status || 502;
        return res.status(statusCode).json({ error: err?.response?.data?.detail || err.message || 'Failed to generate retrospective' });
    }
});

app.get('/api/agents/retrospectives/:trade_date', authenticateDashboard, async (req, res) => {
    try {
        if (!BRIDGE_SERVICE_TOKEN) {
            return res.status(500).json({ error: 'Bridge service token is not configured' });
        }
        const targetUrl = BRIDGE_URL || 'http://mcp-bridge:8000';
        const tradeDate = encodeURIComponent(String(req.params.trade_date || ''));
        const bridgeRes = await axios.get(`${targetUrl}/api/v1/agents/retrospectives/${tradeDate}`, {
            headers: { 'X-Service-Token': BRIDGE_SERVICE_TOKEN },
            timeout: 15000
        });
        return res.json(bridgeRes.data);
    } catch (err) {
        const statusCode = err?.response?.status || 502;
        return res.status(statusCode).json({ error: err?.response?.data?.detail || err.message || 'Failed to fetch retrospective detail' });
    }
});

app.get('/api/agents/activity', authenticateDashboard, async (req, res) => {
    try {
        if (!BRIDGE_SERVICE_TOKEN) {
            return res.status(500).json({ error: 'Bridge service token is not configured' });
        }
        const targetUrl = BRIDGE_URL || 'http://mcp-bridge:8000';
        const limit = req.query.limit || 10;
        const bridgeRes = await axios.get(`${targetUrl}/api/v1/agents/activity`, {
            params: { limit },
            headers: { 'X-Service-Token': BRIDGE_SERVICE_TOKEN },
            timeout: 5000
        });
        return res.json(bridgeRes.data);
    } catch (err) {
        console.error('[Dashboard] Error fetching agent activity from bridge:', err.message);
        return res.status(err.response?.status || 502).json({
            error: 'Gagal menghubungi pelayan Bridge untuk aktiviti ejen: ' + (err.response?.data?.detail || err.message)
        });
    }
});

// Canonical company info proxy cache (60s TTL, bounded size)
const companyInfoCacheMap = new Map();
const COMPANY_INFO_CACHE_TTL_MS = 60 * 1000;
const COMPANY_INFO_CACHE_MAX_ENTRIES = 500;

function normalizeCanonicalUsSymbol(rawSymbol) {
    if (!rawSymbol || typeof rawSymbol !== 'string') return '';
    const upper = rawSymbol.trim().toUpperCase();
    const clean = upper.startsWith('US.') ? upper.slice(3) : upper;
    if (!clean || clean.length > 12 || !/^[A-Z0-9.-]+$/.test(clean)) return '';
    return `US.${clean}`;
}

function setCompanyInfoCache(cacheKey, data, now) {
    if (companyInfoCacheMap.size >= COMPANY_INFO_CACHE_MAX_ENTRIES) {
        for (const [k, v] of companyInfoCacheMap.entries()) {
            if (now - v.timestamp >= COMPANY_INFO_CACHE_TTL_MS) {
                companyInfoCacheMap.delete(k);
            }
        }
        if (companyInfoCacheMap.size >= COMPANY_INFO_CACHE_MAX_ENTRIES) {
            const oldestKey = companyInfoCacheMap.keys().next().value;
            if (oldestKey) companyInfoCacheMap.delete(oldestKey);
        }
    }
    companyInfoCacheMap.set(cacheKey, { data, timestamp: now });
}

app.get('/api/market/company-info', authenticateDashboard, async (req, res) => {
    const rawSymbol = req.query.symbol;
    const cacheKey = normalizeCanonicalUsSymbol(rawSymbol);
    if (!cacheKey) {
        return res.status(400).json({ error: 'Invalid or missing symbol parameter' });
    }
    const force = String(req.query.refresh || '').toLowerCase() === 'true';
    const now = Date.now();
    const cached = companyInfoCacheMap.get(cacheKey);
    if (!force && cached && (now - cached.timestamp < COMPANY_INFO_CACHE_TTL_MS)) {
        return res.json({
            ...cached.data,
            cached: true,
        });
    }
    if (!BRIDGE_SERVICE_TOKEN) {
        return res.status(503).json({
            symbol: cacheKey,
            ticker: cacheKey.slice(3),
            profile: {},
            snapshot: {},
            sources: {
                sector_cache: { status: 'UNAVAILABLE' },
                finnhub: { status: 'UNAVAILABLE' },
                moomoo_snapshot: { status: 'UNAVAILABLE' },
            },
            error: 'Bridge service token is not configured',
        });
    }
    try {
        const targetUrl = BRIDGE_URL || 'http://mcp-bridge:8000';
        const bridgeRes = await axios.get(`${targetUrl}/api/v1/market/company-info`, {
            params: { symbol: cacheKey },
            headers: { 'X-Service-Token': BRIDGE_SERVICE_TOKEN },
            timeout: 12000,
        });
        const data = bridgeRes.data;
        setCompanyInfoCache(cacheKey, data, now);
        return res.json({
            ...data,
            cached: false,
        });
    } catch (err) {
        const statusCode = err.response?.status;
        if (statusCode === 400) {
            return res.status(400).json({
                error: err.response?.data?.detail || 'Invalid ticker symbol',
            });
        }
        const errMsg = err.response?.data?.detail || err.response?.data?.error || err.message;
        return res.status(502).json({
            symbol: cacheKey,
            ticker: cacheKey.slice(3),
            profile: {},
            snapshot: {},
            sources: {
                sector_cache: { status: 'ERROR' },
                finnhub: { status: 'ERROR' },
                moomoo_snapshot: { status: 'ERROR' },
            },
            error: errMsg,
        });
    }
});

app.get('/api/market/news/search', authenticateDashboard, async (req, res) => {
    try {
        if (!BRIDGE_SERVICE_TOKEN) {
            return res.status(500).json({ error: 'Bridge service token is not configured' });
        }
        const symbol = String(req.query.symbol || '').trim();
        if (!symbol) {
            return res.status(400).json({ error: 'Symbol is required' });
        }
        const targetUrl = BRIDGE_URL || 'http://mcp-bridge:8000';
        const bridgeRes = await axios.get(`${targetUrl}/api/v1/market/news/search`, {
            params: { symbol },
            headers: { 'X-Service-Token': BRIDGE_SERVICE_TOKEN },
            timeout: 12000
        });
        return res.json(bridgeRes.data);
    } catch (err) {
        console.error('[Dashboard] Error searching news from bridge:', err.message);
        return res.status(err.response?.status || 502).json({
            error: 'Failed to search news from Bridge: ' + (err.response?.data?.detail || err.message)
        });
    }
});

app.get(['/api/agents/orders', '/api/v1/agents/orders'], authenticateDashboard, async (req, res) => {
    try {
        if (!BRIDGE_SERVICE_TOKEN) {
            return res.status(500).json({ error: 'Bridge service token is not configured' });
        }
        const targetUrl = BRIDGE_URL || 'http://mcp-bridge:8000';
        const limit = req.query.limit || 50;
        const params = { limit };
        if (req.query.page) params.page = req.query.page;
        if (req.query.symbol) params.symbol = req.query.symbol;
        if (req.query.status) params.status = req.query.status;
        if (req.query.side) params.side = req.query.side;
        if (req.query.filter) params.filter = req.query.filter;
        if (req.query.search) params.search = req.query.search;
        if (req.query.qty_filter) params.qty_filter = req.query.qty_filter;
        if (req.query.pnl_filter) params.pnl_filter = req.query.pnl_filter;
        if (req.query.source) params.source = req.query.source;
        if (req.query.trading_mode) params.trading_mode = req.query.trading_mode;
        if (req.query.date_from) params.date_from = req.query.date_from;
        if (req.query.date_to) params.date_to = req.query.date_to;
        if (req.query.sort_by) params.sort_by = req.query.sort_by;
        if (req.query.sort_dir) params.sort_dir = req.query.sort_dir;

        const bridgeRes = await axios.get(`${targetUrl}/api/v1/agents/orders`, {
            params,
            headers: { 'X-Service-Token': BRIDGE_SERVICE_TOKEN },
            timeout: 15000
        });
        return res.json(bridgeRes.data);
    } catch (err) {
        console.error('[Dashboard] Error fetching agent orders from bridge:', err.message);
        return res.status(err.response?.status || 502).json({
            error: 'Gagal menghubungi pelayan Bridge untuk senarai pesanan ejen: ' + (err.response?.data?.detail || err.message)
        });
    }
});

app.get(['/api/agents/closed-trades', '/api/v1/agents/closed-trades'], authenticateDashboard, async (req, res) => {
    try {
        if (!BRIDGE_SERVICE_TOKEN) {
            return res.status(500).json({ error: 'Bridge service token is not configured' });
        }
        const targetUrl = BRIDGE_URL || 'http://mcp-bridge:8000';
        const limit = req.query.limit || 10;
        const params = { limit };
        if (req.query.page) params.page = req.query.page;
        if (req.query.symbol) params.symbol = req.query.symbol;
        if (req.query.result) params.result = req.query.result;

        const bridgeRes = await axios.get(`${targetUrl}/api/v1/agents/closed-trades`, {
            params,
            headers: { 'X-Service-Token': BRIDGE_SERVICE_TOKEN },
            timeout: 15000
        });
        return res.json(bridgeRes.data);
    } catch (err) {
        console.error('[Dashboard] Error fetching closed trades from bridge:', err.message);
        return res.status(err.response?.status || 502).json({
            error: 'Gagal menghubungi pelayan Bridge untuk senarai dagangan selesai: ' + (err.response?.data?.detail || err.message)
        });
    }
});

app.get('/api/analytics/pnl', authenticateDashboard, async (req, res) => {
    try {
        if (!BRIDGE_SERVICE_TOKEN) {
            return res.status(500).json({ error: 'Bridge service token is not configured' });
        }
        const targetUrl = BRIDGE_URL || 'http://mcp-bridge:8000';
        const bridgeRes = await axios.get(`${targetUrl}/api/v1/agents/closed-trades`, {
            params: { page: 1, limit: 10000 },
            headers: { 'X-Service-Token': BRIDGE_SERVICE_TOKEN },
            timeout: 15000
        });

        const data = bridgeRes.data || {};
        const trades = Array.isArray(data.trades) ? data.trades : [];
        const summary = data.summary || {};

        let unrealized = {
            total_unrealized_pl: 0,
            total_net_pl: 0,
            total_pl_pct: 0,
            total_net_pl_pct: 0,
            total_cost_basis: 0,
            position_count: 0,
            positions: []
        };

        const cachedPortfolio = portfolioCache?.payload || lastKnownPortfolio;
        if (cachedPortfolio && cachedPortfolio.summary) {
            unrealized = {
                total_unrealized_pl: Number(cachedPortfolio.summary.total_unrealized_pl || 0),
                total_net_pl: Number(cachedPortfolio.summary.total_net_pl ?? cachedPortfolio.summary.total_unrealized_pl ?? 0),
                total_pl_pct: Number(cachedPortfolio.summary.total_pl_pct || 0),
                total_net_pl_pct: Number(cachedPortfolio.summary.total_net_pl_pct ?? cachedPortfolio.summary.total_pl_pct ?? 0),
                total_cost_basis: Number(cachedPortfolio.summary.total_cost_basis || 0),
                position_count: Number(cachedPortfolio.summary.position_count || 0),
                positions: Array.isArray(cachedPortfolio.positions) ? cachedPortfolio.positions : []
            };
        } else {
            try {
                const portRes = await fetchPortfolioFromBridge(targetUrl);
                const rawPos = Array.isArray(portRes?.rawPositions) ? portRes.rawPositions : [];
                const activePos = rawPos.filter(p => (Number(p.qty) || 0) !== 0);
                let totalPl = 0;
                let totalCost = 0;
                for (const p of activePos) {
                    const qty = Number(p.qty) || 0;
                    const costP = Number(p.cost_price) || 0;
                    const mktP = Number(p.nominal_price || p.market_price || costP) || 0;
                    const plVal = p.pl_val !== undefined && p.pl_val !== null ? Number(p.pl_val) : (mktP - costP) * qty;
                    totalPl += plVal;
                    totalCost += Math.abs(qty) * costP;
                }
                unrealized = {
                    total_unrealized_pl: Number(totalPl.toFixed(2)),
                    total_net_pl: Number(totalPl.toFixed(2)),
                    total_pl_pct: totalCost > 0 ? Number(((totalPl / totalCost) * 100).toFixed(2)) : 0,
                    total_net_pl_pct: totalCost > 0 ? Number(((totalPl / totalCost) * 100).toFixed(2)) : 0,
                    total_cost_basis: Number(totalCost.toFixed(2)),
                    position_count: activePos.length,
                    positions: activePos
                };
            } catch (portErr) {
                console.warn('[Dashboard] Analytics unrealized P/L fallback:', portErr.message);
            }
        }

        return res.json({
            trades,
            total: data.total ?? trades.length,
            summary,
            unrealized_pnl: unrealized
        });
    } catch (err) {
        console.error('[Dashboard] Error fetching P/L analytics:', err.message);
        return res.status(err.response?.status || 502).json({
            error: 'Failed to fetch P/L analytics: ' + (err.response?.data?.detail || err.message)
        });
    }
});

app.post('/api/agents/simulate-run', authenticateDashboard, async (req, res) => {
    try {
        if (!BRIDGE_SERVICE_TOKEN) {
            return res.status(500).json({ error: 'Bridge service token is not configured' });
        }
        const targetUrl = BRIDGE_URL || 'http://mcp-bridge:8000';
        const bridgeRes = await axios.post(`${targetUrl}/api/v1/agents/simulate-run`, req.body || {}, {
            headers: {
                'Content-Type': 'application/json',
                'X-Service-Token': BRIDGE_SERVICE_TOKEN
            },
            timeout: 15000
        });
        return res.json(bridgeRes.data);
    } catch (err) {
        console.error('[Dashboard] Error triggering agent simulation run:', err.message);
        return res.status(err.response?.status || 502).json({
            error: 'Gagal mencetuskan kitaran simulasi saluran paip: ' + (err.response?.data?.detail || err.message)
        });
    }
});

app.post('/api/agents/orders/:order_id/cancel', authenticateDashboard, async (req, res) => {
    try {
        if (!BRIDGE_SERVICE_TOKEN) {
            return res.status(500).json({ error: 'Bridge service token is not configured' });
        }
        const targetUrl = BRIDGE_URL || 'http://mcp-bridge:8000';
        const { order_id } = req.params;
        const bridgeRes = await axios.post(`${targetUrl}/api/v1/agents/orders/${encodeURIComponent(order_id)}/cancel`, {}, {
            headers: {
                'Content-Type': 'application/json',
                'X-Service-Token': BRIDGE_SERVICE_TOKEN
            },
            timeout: 10000
        });
        return res.json(bridgeRes.data);
    } catch (err) {
        console.error('[Dashboard] Error cancelling agent order via bridge:', err.message);
        return res.status(err.response?.status || 502).json({
            error: 'Gagal membatalkan pesanan ejen: ' + (err.response?.data?.detail || err.message)
        });
    }
});

app.get('/api/trading-enabled', authenticateDashboard, (req, res) => {
    try {
        const db = getScreenerDb();
        const row = db.prepare('SELECT trading_enabled, updated_at, updated_by FROM screener_config WHERE id = 1').get();
        const tradingEnabled = row && row.trading_enabled !== undefined && row.trading_enabled !== null
            ? Number(row.trading_enabled) !== 0
            : true;
        return res.json({
            status: 'OK',
            trading_enabled: tradingEnabled,
            updated_at: row ? row.updated_at : null,
            updated_by: row ? row.updated_by : null
        });
    } catch (err) {
        console.error('[Dashboard] Error reading trading_enabled:', err);
        return res.status(500).json({ error: 'Failed to read trading status: ' + err.message });
    }
});

app.post('/api/trading-enabled', authenticateDashboard, (req, res) => {
    try {
        const { enabled } = req.body || {};
        if (typeof enabled !== 'boolean') {
            return res.status(400).json({ error: 'Parameter "enabled" (boolean) is required.' });
        }
        const db = getScreenerDb();
        const current = db.prepare('SELECT trading_enabled FROM screener_config WHERE id = 1').get();
        const prevVal = current && current.trading_enabled !== undefined && current.trading_enabled !== null
            ? Number(current.trading_enabled)
            : 1;
        const newVal = enabled ? 1 : 0;
        const now = new Date().toISOString();
        const user = String(req.authUser || 'anonymous').replace(/[\r\n]/g, '').slice(0, 100);

        db.prepare('UPDATE screener_config SET trading_enabled = ?, updated_at = ?, updated_by = ? WHERE id = 1').run(newVal, now, user);
        db.prepare(`
            INSERT INTO screener_config_audit (timestamp, user, action, previous_values, new_values)
            VALUES (?, ?, ?, ?, ?)
        `).run(now, user, enabled ? 'ENABLE_TRADING' : 'DISABLE_TRADING', JSON.stringify({ trading_enabled: prevVal }), JSON.stringify({ trading_enabled: newVal }));

        return res.json({
            status: 'OK',
            trading_enabled: enabled,
            updated_at: now,
            updated_by: user,
            message: enabled
                ? 'Trading enabled. L0-L4 pipeline and order execution are active.'
                : 'Trading disabled. All L0-L4 screening, buy, and sell activities are halted.'
        });
    } catch (err) {
        console.error('[Dashboard] Error toggling trading_enabled:', err);
        return res.status(500).json({ error: 'Failed to update trading status: ' + err.message });
    }
});

app.get('/api/agents/pause-buying', authenticateDashboard, (req, res) => {
    try {
        const db = getScreenerDb();
        const row = db.prepare('SELECT pause_buying FROM screener_config WHERE id = 1').get();
        return res.json({
            status: 'OK',
            pause_buying: Boolean(row && row.pause_buying === 1)
        });
    } catch (err) {
        return res.status(500).json({ error: 'Gagal membaca status jeda pembelian: ' + err.message });
    }
});

app.post('/api/agents/pause-buying', authenticateDashboard, async (req, res) => {
    try {
        const { paused } = req.body || {};
        if (typeof paused !== 'boolean') {
            return res.status(400).json({ error: 'Parameter "paused" (boolean) is required.' });
        }
        const db = getScreenerDb();
        const current = db.prepare('SELECT pause_buying FROM screener_config WHERE id = 1').get();
        const prevVal = current ? current.pause_buying : 0;
        const newVal = paused ? 1 : 0;
        const now = new Date().toISOString();
        const user = String(req.authUser || 'anonymous').replace(/[\r\n]/g, '').slice(0, 100);

        db.prepare('UPDATE screener_config SET pause_buying = ?, updated_at = ?, updated_by = ? WHERE id = 1').run(newVal, now, user);
        db.prepare(`
            INSERT INTO screener_config_audit (timestamp, user, action, previous_values, new_values)
            VALUES (?, ?, ?, ?, ?)
        `).run(now, user, paused ? 'PAUSE_BUYING' : 'RESUME_BUYING', JSON.stringify({ pause_buying: prevVal }), JSON.stringify({ pause_buying: newVal }));

        // Also notify bridge daemon if configured
        if (BRIDGE_SERVICE_TOKEN) {
            try {
                const targetUrl = BRIDGE_URL || 'http://mcp-bridge:8000';
                await axios.post(`${targetUrl}/api/v1/agents/pause-buying`, { paused }, {
                    headers: { 'Content-Type': 'application/json', 'X-Service-Token': BRIDGE_SERVICE_TOKEN },
                    timeout: 3000
                }).catch(() => {});
            } catch (_) {}
        }

        return res.json({
            status: 'OK',
            pause_buying: paused,
            message: paused 
                ? 'Pembelian baharu dijeda. Ejen L1-L4 hanya akan menganalisis pasaran dan menjaga kaunter sedia ada.' 
                : 'Pembelian baharu disambung semula secara normal.'
        });
    } catch (err) {
        console.error('[Dashboard] Error toggling pause_buying:', err);
        return res.status(500).json({ error: 'Gagal mengemas kini status jeda pembelian: ' + err.message });
    }
});

app.get('/api/trade/orders', authenticateDashboard, async (req, res) => {
    try {
        if (!BRIDGE_SERVICE_TOKEN) {
            return res.status(500).json({ error: 'Bridge service token is not configured' });
        }
        const targetUrl = BRIDGE_URL || 'http://mcp-bridge:8000';
        const bridgeRes = await axios.get(`${targetUrl}/api/v1/trade/orders`, {
            headers: { 'X-Service-Token': BRIDGE_SERVICE_TOKEN },
            timeout: 5000
        });
        return res.json(bridgeRes.data);
    } catch (err) {
        console.error('[Dashboard] Error fetching trade orders from bridge:', err.message);
        return res.status(err.response?.status || 502).json({
            error: 'Gagal mendapatkan rekod pesanan daripada Bridge: ' + (err.response?.data?.detail || err.message)
        });
    }
});

app.post('/api/trade/exit-request', authenticateDashboard, async (req, res) => {
    try {
        if (!BRIDGE_SERVICE_TOKEN) {
            return res.status(500).json({ error: 'Bridge service token tidak dikonfigurasi' });
        }
        const targetUrl = BRIDGE_URL || 'http://mcp-bridge:8000';
        const bridgeRes = await axios.post(`${targetUrl}/api/v1/trade/exit-request`, req.body, {
            headers: { 'X-Service-Token': BRIDGE_SERVICE_TOKEN },
            timeout: 8000
        });
        return res.json(bridgeRes.data);
    } catch (err) {
        console.error('[Dashboard] Error proxying exit request to bridge:', err.message);
        return res.status(err.response?.status || 502).json({
            error: 'Gagal melaksanakan pesanan keluar: ' + (err.response?.data?.detail?.error || err.response?.data?.detail || err.message)
        });
    }
});

let lastKnownPortfolio = null;
let portfolioCache = null;
let inFlightPortfolioPromise = null;
const PORTFOLIO_CACHE_TTL_MS = 4000;

async function fetchPortfolioFromBridge(targetUrl) {
    let bridgePositionsError = null;

    const [posRes, accRes] = await Promise.all([
        axios.get(`${targetUrl}/api/v1/trade/positions`, {
            headers: { 'X-Service-Token': BRIDGE_SERVICE_TOKEN },
            timeout: 5000
        }).catch(e => {
            bridgePositionsError = e.message;
            return { data: { positions: null, opend_status: 'DISCONNECTED', error: e.message } };
        }),
        axios.get(`${targetUrl}/api/v1/trade/accounts`, {
            headers: { 'X-Service-Token': BRIDGE_SERVICE_TOKEN },
            timeout: 5000
        }).catch(e => ({ data: { accounts: [], current_account_id: 'N/A' } }))
    ]);

    const rawPositions = posRes.data?.positions;
    const opendStatus = posRes.data?.opend_status || 'UNKNOWN';
    const bridgeStale = Boolean(posRes.data?.stale || posRes.data?.is_stale);
    const staleReason = posRes.data?.stale_reason || bridgePositionsError || posRes.data?.error || (opendStatus === 'DISCONNECTED' ? 'OpenD disconnected' : null);
    const hasTransientError = Boolean(bridgePositionsError || posRes.data?.error || rawPositions === null || opendStatus === 'DISCONNECTED' || bridgeStale);

    // Fallback to lastKnownPortfolio if transient error occurs and cached data exists
    if (hasTransientError && lastKnownPortfolio) {
        return {
            ...lastKnownPortfolio,
            opend_status: opendStatus,
            stale: true,
            is_stale: true,
            stale_reason: staleReason || 'OpenD disconnected',
            cached_at: posRes.data?.cached_at || lastKnownPortfolio.cached_at || null,
            last_good_at: posRes.data?.last_good_at || lastKnownPortfolio.last_good_at || null,
            updated_at: new Date().toISOString()
        };
    }

    return { posRes, accRes, rawPositions, opendStatus, bridgeStale, staleReason, hasTransientError };
}

app.get('/api/portfolio', authenticateDashboard, async (req, res) => {
    try {
        if (!BRIDGE_SERVICE_TOKEN) {
            return res.status(500).json({ error: 'Bridge service token is not configured' });
        }
        const forceRefresh = req.query?.refresh === 'true' || req.query?.force === 'true';
        if (!forceRefresh && portfolioCache && !portfolioCache.payload?.is_stale && (Date.now() - portfolioCache.fetchedAt) < PORTFOLIO_CACHE_TTL_MS) {
            return res.json(portfolioCache.payload);
        }
        const targetUrl = BRIDGE_URL || 'http://mcp-bridge:8000';
        if (!inFlightPortfolioPromise) {
            inFlightPortfolioPromise = fetchPortfolioFromBridge(targetUrl).finally(() => {
                inFlightPortfolioPromise = null;
            });
        }
        const bridgeResult = await inFlightPortfolioPromise;
        if (bridgeResult && bridgeResult.positions && !bridgeResult.posRes) {
            return res.json(bridgeResult);
        }
        const { posRes, accRes, rawPositions, opendStatus, staleReason, hasTransientError } = bridgeResult;

        const validPositionsList = Array.isArray(rawPositions) ? rawPositions : [];

// Moomoo US Equities Fee Model Calculation (HOM-374 / Issue #12, HOM-500)
const MOOMOO_INCLUDE_STAMP_DUTY = ['true', '1', 'yes'].includes(
    String(process.env.MOOMOO_INCLUDE_STAMP_DUTY || 'false').toLowerCase()
);

function calculateMoomooOrderFee(price, quantity, side = 'BUY', usdMyrRate = 4.45, includeStampDuty = MOOMOO_INCLUDE_STAMP_DUTY) {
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

function calculateMoomooRoundtripFees(boughtPrice, currentPrice, qty, usdMyrRate = 4.45, includeStampDuty = MOOMOO_INCLUDE_STAMP_DUTY) {
    const buyFee = calculateMoomooOrderFee(boughtPrice, qty, 'BUY', usdMyrRate, includeStampDuty);
    const estSellFee = calculateMoomooOrderFee(currentPrice, qty, 'SELL', usdMyrRate, includeStampDuty);
    const roundTripFee = Number((buyFee + estSellFee).toFixed(2));
    return { buyFee, estSellFee, roundTripFee };
}

        let totalCostBasis = 0;
        let totalPlVal = 0;
        let totalTodayUnrealizedPl = 0;
        let totalEstimatedFees = 0;
        let longMarketValue = 0;
        let shortLiability = 0;

        // Separate active positions (qty !== 0) from closed-today broker positions (qty === 0)
        const activePositionsList = validPositionsList.filter(p => (Number(p.qty) || 0) !== 0);
        const closedTodayPositions = validPositionsList
            .filter(p => (Number(p.qty) || 0) === 0)
            .map(p => ({
                position_id: p.position_id,
                symbol: p.code,
                clean_symbol: p.code ? (p.code.includes('.') ? p.code.split('.')[1] : p.code) : '',
                stock_name: p.stock_name || p.code,
                qty: 0,
                cost_price: Number(p.cost_price) || 0,
                nominal_price: Number(p.nominal_price) || 0,
                pl_val: Number(Number(p.pl_val || 0).toFixed(2)),
                pl_ratio: Number(Number(p.pl_ratio || 0).toFixed(2)),
                today_pl_val: Number(Number(p.today_pl_val || 0).toFixed(2)),
            }));
        const todayBrokerPl = Number(
            closedTodayPositions.reduce((sum, p) => sum + (Number(p.pl_val) || 0), 0).toFixed(2)
        );

        const coercePositivePrice = (val) => {
            if (typeof val !== 'number' && typeof val !== 'string') return null;
            if (typeof val === 'string' && val.trim() === '') return null;
            const num = Number(val);
            return Number.isFinite(num) && num > 0 ? num : null;
        };

        const positions = activePositionsList.map(p => {
            const rawQty = Number(p.qty) || 0;
            const side = rawQty < 0 ? 'SHORT' : 'LONG';
            const absQty = Math.abs(rawQty);
            const costPrice = Number(p.cost_price) || 0;
            const currentPrice = Number(p.nominal_price) || 0;
            const totalCost = Number((absQty * costPrice).toFixed(2));
            const marketValue = Number((absQty * currentPrice).toFixed(2));

            let plVal = 0;
            if (p.pl_val !== undefined && p.pl_val !== null) {
                plVal = Number(Number(p.pl_val).toFixed(2));
            } else {
                if (side === 'SHORT') {
                    plVal = Number(((costPrice - currentPrice) * absQty).toFixed(2));
                } else {
                    plVal = Number(((currentPrice - costPrice) * absQty).toFixed(2));
                }
            }
            const plPct = totalCost > 0 ? Number(((plVal / totalCost) * 100).toFixed(2)) : 0;

            const feeDetails = calculateMoomooRoundtripFees(costPrice, currentPrice, absQty);
            const estimatedFees = feeDetails.roundTripFee;
            const netPlVal = Number((plVal - estimatedFees).toFixed(2));
            const netPlPct = totalCost > 0 ? Number(((netPlVal / totalCost) * 100).toFixed(2)) : 0;

            if (side === 'SHORT') {
                shortLiability += marketValue;
            } else {
                longMarketValue += marketValue;
            }

            const todayPlVal = Number(Number(p.today_pl_val || 0).toFixed(2));
            totalCostBasis += totalCost;
            totalPlVal += plVal;
            totalTodayUnrealizedPl += todayPlVal;
            totalEstimatedFees += estimatedFees;

            const slPrice = coercePositivePrice(p.stop_loss_price);
            const tpPrice = coercePositivePrice(p.take_profit_price);

            return {
                position_id: p.position_id,
                symbol: p.code,
                clean_symbol: p.code ? (p.code.includes('.') ? p.code.split('.')[1] : p.code) : '',
                stock_name: p.stock_name || p.code,
                qty: rawQty,
                abs_qty: absQty,
                side: side,
                can_sell_qty: p.can_sell_qty !== undefined ? p.can_sell_qty : rawQty,
                bought_price: costPrice,
                current_price: currentPrice,
                stop_loss_price: slPrice,
                take_profit_price: tpPrice,
                tp1_hit: p.tp1_hit === true,
                trading_mode: p.trading_mode || null,
                total_cost: totalCost,
                market_value: marketValue,
                unrealized_pl: plVal,
                unrealized_pl_pct: plPct,
                today_pl_val: todayPlVal,
                today_net_pl_val: Number((todayPlVal - estimatedFees).toFixed(2)),
                estimated_fees: estimatedFees,
                buy_fee: feeDetails.buyFee,
                sell_fee: feeDetails.estSellFee,
                net_unrealized_pl: netPlVal,
                net_pl_pct: netPlPct,
                source: p.source || 'POSITION_RECONCILED',
                order_id: p.order_id || null,
                cycle_id: p.cycle_id || null,
                attribution_date: p.attribution_date || null
            };
        });

        longMarketValue = Number(longMarketValue.toFixed(2));
        shortLiability = Number(shortLiability.toFixed(2));
        const netAssetValue = Number((longMarketValue - shortLiability).toFixed(2));
        totalCostBasis = Number(totalCostBasis.toFixed(2));
        totalPlVal = Number(totalPlVal.toFixed(2));
        const totalEstimatedFeesVal = Number(totalEstimatedFees.toFixed(2));
        const totalNetPl = Number((totalPlVal - totalEstimatedFeesVal).toFixed(2));
        const todayGrossUnrealizedPl = Number(totalTodayUnrealizedPl.toFixed(2));
        const todayNetUnrealizedPl = Number((todayGrossUnrealizedPl - totalEstimatedFeesVal).toFixed(2));
        const totalPlPct = totalCostBasis > 0 ? Number(((totalPlVal / totalCostBasis) * 100).toFixed(2)) : 0;
        const totalNetPlPct = totalCostBasis > 0 ? Number(((totalNetPl / totalCostBasis) * 100).toFixed(2)) : 0;

        const nowIso = new Date().toISOString();
        const basePayload = {
            opend_status: opendStatus,
            account_id: accRes.data?.current_account_id || (lastKnownPortfolio ? lastKnownPortfolio.account_id : '3123530'),
            env: accRes.data?.env || (lastKnownPortfolio ? lastKnownPortfolio.env : 'SIMULATE'),
            summary: {
                total_cost_basis: totalCostBasis,
                total_market_value: longMarketValue,
                long_market_value: longMarketValue,
                short_liability: shortLiability,
                net_asset_value: netAssetValue,
                total_unrealized_pl: totalPlVal,
                total_gross_pl: totalPlVal,
                today_gross_unrealized_pl: todayGrossUnrealizedPl,
                today_net_unrealized_pl: todayNetUnrealizedPl,
                today_unrealized_pl: todayNetUnrealizedPl,
                total_estimated_fees: totalEstimatedFeesVal,
                total_net_pl: totalNetPl,
                total_pl_pct: totalPlPct,
                total_net_pl_pct: totalNetPlPct,
                position_count: positions.length,
                today_broker_pl: todayBrokerPl,
                closed_today_count: closedTodayPositions.length,
            },
            positions,
            closed_today_positions: closedTodayPositions,
            cached_at: posRes.data?.cached_at || nowIso,
            updated_at: nowIso
        };

        if (hasTransientError) {
            return res.json({
                ...basePayload,
                stale: true,
                is_stale: true,
                stale_reason: staleReason || 'OpenD stale cache',
                last_good_at: posRes.data?.last_good_at || lastKnownPortfolio?.last_good_at || null
            });
        }

        const payload = {
            ...basePayload,
            stale: false,
            is_stale: false,
            stale_reason: null,
            last_good_at: posRes.data?.last_good_at || nowIso
        };

        lastKnownPortfolio = payload;
        portfolioCache = { payload, fetchedAt: Date.now() };
        return res.json(payload);
    } catch (err) {
        console.error('[Dashboard] Error fetching portfolio:', err.message);
        if (lastKnownPortfolio) {
            return res.json({
                ...lastKnownPortfolio,
                stale: true,
                is_stale: true,
                stale_reason: err.message,
                updated_at: new Date().toISOString()
            });
        }
        return res.status(500).json({ error: 'Gagal mendapatkan data portfolio: ' + err.message });
    }
});

// Container Logs API endpoints (HOM-408 / Issue #36)
app.get('/api/system/logs', authenticateDashboard, async (req, res) => {
    try {
        if (!BRIDGE_SERVICE_TOKEN) {
            return res.status(500).json({ error: 'Bridge service token is not configured' });
        }
        const targetUrl = BRIDGE_URL || 'http://mcp-bridge:8000';
        const {
            container = 'bridge',
            start_time,
            end_time,
            all_time,
            limit = 300,
            before,
            level = 'ALL',
            search = '',
            agent_tier = '',
        } = req.query;

        const params = { container, limit, level, search };
        if (start_time) params.start_time = start_time;
        if (end_time) params.end_time = end_time;
        if (all_time !== undefined) params.all_time = all_time;
        if (before) params.before = before;
        if (agent_tier) params.agent_tier = agent_tier;

        const bridgeRes = await axios.get(`${targetUrl}/api/v1/system/logs`, {
            params,
            headers: { 'X-Service-Token': BRIDGE_SERVICE_TOKEN },
            timeout: 30000
        });
        return res.json(bridgeRes.data);
    } catch (err) {
        console.error('[Dashboard] Error fetching container logs:', err.message);
        const status = err.response?.status || 500;
        const detail = err.response?.data?.detail || err.response?.data?.error || err.message;
        return res.status(status).json({ error: `Gagal mendapatkan log kontena: ${detail}` });
    }
});

app.get('/api/system/containers', authenticateDashboard, async (req, res) => {
    try {
        if (!BRIDGE_SERVICE_TOKEN) {
            return res.status(500).json({ error: 'Bridge service token is not configured' });
        }
        const targetUrl = BRIDGE_URL || 'http://mcp-bridge:8000';
        const bridgeRes = await axios.get(`${targetUrl}/api/v1/system/containers`, {
            headers: { 'X-Service-Token': BRIDGE_SERVICE_TOKEN },
            timeout: 5000
        });
        return res.json(bridgeRes.data);
    } catch (err) {
        console.error('[Dashboard] Error fetching container status:', err.message);
        const status = err.response?.status || 500;
        const detail = err.response?.data?.detail || err.response?.data?.error || err.message;
        return res.status(status).json({ error: `Gagal mendapatkan senarai kontena: ${detail}` });
    }
});

const distDir = path.join(__dirname, "dist");
// Robust asset handler for both absolute /assets/ and relative sub-route /portfolio/assets/
app.use((req, res, next) => {
    const assetsIdx = req.path.indexOf("/assets/");
    if (assetsIdx !== -1) {
        const subPath = req.path.substring(assetsIdx + "/assets/".length);
        const targetFile = path.join(distDir, "assets", subPath);
        if (fs.existsSync(targetFile)) {
            return res.sendFile(targetFile);
        }
    }
    next();
});
app.use(express.static(distDir, { index: false }));
app.use("/assets", express.static(path.join(distDir, "assets")));

app.get("*", authenticateDashboard, (req, res) => {
    const distIndex = path.join(distDir, "index.html");
    if (fs.existsSync(distIndex)) {
        res.sendFile(distIndex);
    } else {
        res.sendFile(path.join(__dirname, "index.html"));
    }
});

if (require.main === module) {
    app.listen(port, () => {
        console.log(`[Dashboard] Trading Dashboard running on port ${port}`);
    });
}

module.exports = {
    app,
    getKlineQuotaData,
    getRealtimeQuotaSummary,
    getMoomooOpenApiQuota,
    getActiveWatchlistSymbols,
    enrichMoomooDetailList
};

