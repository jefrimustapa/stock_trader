import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const __dirname = path.dirname(fileURLToPath(import.meta.url));

async function runTests() {
  console.log('[Test Suite] HOM-528 Authentik SSO Session Expiry & Polling Cache Regression');

  // 1. Regression checks on source files (must fail on old code)
  const portfolioSrc = fs.readFileSync(path.join(__dirname, 'src/pages/PortfolioPage.jsx'), 'utf8');
  assert.ok(
    portfolioSrc.includes('apiFetch'),
    'Regression: PortfolioPage.jsx must use apiFetch instead of raw fetch()'
  );
  assert.ok(
    !portfolioSrc.includes("await fetch('/api/portfolio')"),
    'Regression: PortfolioPage.jsx must not call raw fetch("/api/portfolio") with default redirect: follow'
  );

  const appSrc = fs.readFileSync(path.join(__dirname, 'src/App.jsx'), 'utf8');
  assert.ok(
    appSrc.includes('apiFetch'),
    'Regression: App.jsx must use apiFetch'
  );

  const serverSrc = fs.readFileSync(path.join(__dirname, 'server.js'), 'utf8');
  const ttlMatch = serverSrc.match(/PORTFOLIO_CACHE_TTL_MS\s*=\s*(\d+)/);
  assert.ok(ttlMatch && Number(ttlMatch[1]) >= 4000, 'Regression: PORTFOLIO_CACHE_TTL_MS must be >= 4000ms');

  // 2. Unit & BVA/Branch tests on apiFetch
  const { apiFetch, SessionExpiredError, isSessionExpiredResponse } = await import('./src/utils/apiFetch.js');

  // BVA: isSessionExpiredResponse boundary cases
  assert.equal(isSessionExpiredResponse(null), false, 'null response -> false');
  assert.equal(isSessionExpiredResponse(undefined), false, 'undefined response -> false');
  assert.equal(isSessionExpiredResponse({ type: 'opaqueredirect', status: 0, ok: false }), true, 'opaqueredirect -> true');
  assert.equal(isSessionExpiredResponse({ type: 'basic', status: 401, ok: false }), true, 'status 401 -> true');
  assert.equal(isSessionExpiredResponse({ type: 'basic', status: 302, ok: false }), true, 'status 302 -> true');
  assert.equal(isSessionExpiredResponse({ type: 'basic', status: 200, ok: true }), false, 'status 200 -> false');
  assert.equal(isSessionExpiredResponse({ type: 'basic', status: 403, ok: false }), false, 'status 403 -> false');
  assert.equal(isSessionExpiredResponse({ type: 'basic', status: 500, ok: false }), false, 'status 500 -> false');

  // Mock global window & fetch
  const dispatchedEvents = [];
  globalThis.window = {
    dispatchEvent: (ev) => dispatchedEvents.push(ev.type),
  };
  globalThis.CustomEvent = class CustomEvent {
    constructor(type) {
      this.type = type;
    }
  };

  let capturedInit = null;

  // Case A: opaqueredirect (302 from Authentik/NPM with redirect: 'manual')
  dispatchedEvents.length = 0;
  globalThis.fetch = async (_url, init) => {
    capturedInit = init;
    return { type: 'opaqueredirect', status: 0, ok: false };
  };
  await assert.rejects(
    () => apiFetch('/api/portfolio'),
    (err) => err instanceof SessionExpiredError && err.isAuthExpired === true
  );
  assert.equal(capturedInit.redirect, 'manual', 'apiFetch must default to redirect: manual');
  assert.deepEqual(dispatchedEvents, ['auth-session-expired']);

  // Case B: HTTP 401 Unauthorized
  dispatchedEvents.length = 0;
  globalThis.fetch = async () => ({ type: 'basic', status: 401, ok: false });
  await assert.rejects(
    () => apiFetch('/api/portfolio'),
    (err) => err instanceof SessionExpiredError && err.isAuthExpired === true
  );
  assert.deepEqual(dispatchedEvents, ['auth-session-expired']);

  // Case C: HTTP 302 explicit
  dispatchedEvents.length = 0;
  globalThis.fetch = async () => ({ type: 'basic', status: 302, ok: false });
  await assert.rejects(
    () => apiFetch('/api/portfolio'),
    (err) => err instanceof SessionExpiredError && err.isAuthExpired === true
  );
  assert.deepEqual(dispatchedEvents, ['auth-session-expired']);

  // Case D: HTTP 200 OK
  dispatchedEvents.length = 0;
  globalThis.fetch = async () => ({ type: 'basic', status: 200, ok: true, json: async () => ({ ok: true }) });
  const okRes = await apiFetch('/api/portfolio');
  assert.equal(okRes.status, 200);
  assert.deepEqual(dispatchedEvents, []);

  // Case E: HTTP 500 Server Error (must NOT trigger SessionExpiredError)
  dispatchedEvents.length = 0;
  globalThis.fetch = async () => ({ type: 'basic', status: 500, ok: false });
  const errRes = await apiFetch('/api/portfolio');
  assert.equal(errRes.status, 500);
  assert.deepEqual(dispatchedEvents, []);

  // Case F: Raw network TypeError without redirect (must NOT trigger SessionExpiredError)
  dispatchedEvents.length = 0;
  globalThis.fetch = async () => {
    throw new TypeError('Failed to fetch');
  };
  await assert.rejects(
    () => apiFetch('/api/portfolio'),
    (err) => err instanceof TypeError && !(err instanceof SessionExpiredError)
  );
  assert.deepEqual(dispatchedEvents, []);

  console.log('[PASS] All HOM-528 session expiry unit & regression tests passed.');

  // =========================================================================
  // 3. HOM-534: Silent SSO Refresh, Single-Flight Lock, Tier 1/2 & Retry Tests
  // =========================================================================
  console.log('[Test Suite] HOM-534 Silent SSO Refresh & Automatic Retry');

  // Helper to create mock DOM + sessionStorage + location environment
  function setupBrowserMocks({
    iframeOutcome = 'success',
    initialTs = null,
    origin = 'https://trade.julietmike.net',
    href = 'https://trade.julietmike.net/#/agents',
  } = {}) {
    const store = new Map();
    if (initialTs !== null) {
      store.set('ak_auto_refresh_ts', String(initialTs));
    }
    const redirects = [];
    const createdIframes = [];
    const events = [];

    globalThis.sessionStorage = {
      getItem: (k) => (store.has(k) ? store.get(k) : null),
      setItem: (k, v) => store.set(k, String(v)),
      removeItem: (k) => store.delete(k),
    };

    globalThis.window = {
      dispatchEvent: (ev) => events.push(ev.type),
      location: {
        origin,
        href,
        assign: (url) => redirects.push(url),
      },
    };

    globalThis.document = {
      body: {
        appendChild: (el) => {
          createdIframes.push(el);
          // Simulate async iframe load/error
          setTimeout(() => {
            if (iframeOutcome === 'timeout') return;
            if (iframeOutcome === 'error' && typeof el.onerror === 'function') {
              el.onerror(new Error('X-Frame-Options blocked'));
            } else if (typeof el.onload === 'function') {
              el.onload();
            }
          }, 5);
        },
      },
      createElement: (tag) => {
        assert.equal(tag, 'iframe');
        return {
          style: {},
          attributes: {},
          setAttribute: function (k, v) { this.attributes[k] = v; },
          remove: function () { this.removed = true; },
          src: '',
          onload: null,
          onerror: null,
          removed: false,
        };
      },
    };

    return { store, redirects, createdIframes, events };
  }

  // Case G (HOM-534 Regression): Tier 1 hidden iframe succeeds -> probe returns 200 -> original request retried -> 200 OK
  {
    const { createdIframes, events, redirects } = setupBrowserMocks({ iframeOutcome: 'success' });
    let apiCalls = 0;
    let probeCalls = 0;
    let sessionRefreshed = false;

    globalThis.fetch = async (url) => {
      if (url === '/api/status') {
        probeCalls += 1;
        return { type: 'basic', status: sessionRefreshed ? 200 : 302, ok: sessionRefreshed };
      }
      apiCalls += 1;
      if (apiCalls === 1) {
        // Simulate iframe minting cookie during load
        sessionRefreshed = true;
        return { type: 'opaqueredirect', status: 0, ok: false };
      }
      return { type: 'basic', status: 200, ok: true, json: async () => ({ deliberations: [] }) };
    };

    const res = await apiFetch('/api/agents/activity?limit=50');
    assert.equal(res.status, 200, 'HOM-534 Regression: apiFetch must silently refresh and retry to 200');
    assert.equal(apiCalls, 2, 'Original API call must be retried once after silent refresh');
    assert.equal(probeCalls, 1, 'Must probe /api/status once after iframe load');
    assert.equal(createdIframes.length, 1, 'Must create 1 hidden iframe');
    assert.equal(createdIframes[0].removed, true, 'Hidden iframe must be cleaned up');
    assert.equal(redirects.length, 0, 'Must NOT trigger top-level redirect when Tier 1 succeeds');
    assert.equal(events.includes('auth-session-expired'), false, 'Must NOT dispatch auth-session-expired when Tier 1 succeeds');
  }

  // Case H (Single-Flight Lock): 4 concurrent expired requests trigger only 1 refresh attempt
  {
    const { createdIframes, events } = setupBrowserMocks({ iframeOutcome: 'success' });
    let activityCalls = 0;
    let probeCalls = 0;

    globalThis.fetch = async (url) => {
      if (url === '/api/status') {
        probeCalls += 1;
        return { type: 'basic', status: 200, ok: true };
      }
      activityCalls += 1;
      if (activityCalls <= 4) {
        return { type: 'opaqueredirect', status: 0, ok: false };
      }
      return { type: 'basic', status: 200, ok: true };
    };

    const results = await Promise.all([
      apiFetch('/api/agents/activity'),
      apiFetch('/api/agents/orders'),
      apiFetch('/api/agents/pause-buying'),
      apiFetch('/api/trading-enabled'),
    ]);
    assert.equal(results.every((r) => r.status === 200), true, 'All 4 concurrent requests must resolve 200 after single-flight refresh');
    assert.equal(createdIframes.length, 1, 'Single-flight lock: 4 concurrent expired calls must create only 1 iframe');
    assert.equal(probeCalls, 1, 'Single-flight lock: must probe /api/status only once');
    assert.equal(events.includes('auth-session-expired'), false);
  }

  // Case I (Tier 2 Fallback): Tier 1 fails (probe still 302) + sessionStorage empty -> triggers top-level redirect once
  {
    const { store, redirects, events } = setupBrowserMocks({ iframeOutcome: 'error' });
    globalThis.fetch = async () => ({ type: 'opaqueredirect', status: 0, ok: false });

    await assert.rejects(
      () => apiFetch('/api/agents/activity'),
      (err) => err && err.isAuthRedirecting === true && !err.isAuthExpired
    );
    assert.equal(redirects.length, 1, 'Tier 2 must trigger top-level redirect when Tier 1 fails and cooldown is clear');
    assert.ok(
      redirects[0].startsWith('/outpost.goauthentik.io/start?rd='),
      'Redirect URL must target /outpost.goauthentik.io/start?rd=...'
    );
    assert.ok(store.get('ak_auto_refresh_ts'), 'Must store ak_auto_refresh_ts in sessionStorage');
    assert.equal(events.includes('auth-session-expired'), false, 'Must NOT flash auth-session-expired while redirecting');
  }

  // Case J (BVA Loop Guard): Tier 1 fails + ak_auto_refresh_ts is < 30s ago -> must NOT redirect, must throw SessionExpiredError
  {
    const recentTs = Date.now() - 10000; // 10s ago (< 30s)
    const { redirects, events } = setupBrowserMocks({ iframeOutcome: 'error', initialTs: recentTs });
    globalThis.fetch = async () => ({ type: 'opaqueredirect', status: 0, ok: false });

    await assert.rejects(
      () => apiFetch('/api/agents/activity'),
      (err) => err instanceof SessionExpiredError && err.isAuthExpired === true
    );
    assert.equal(redirects.length, 0, 'Loop guard: must NOT redirect again within 30s');
    assert.deepEqual(events, ['auth-session-expired'], 'Loop guard must dispatch auth-session-expired');
  }

  // Case K (BVA Boundary): ak_auto_refresh_ts is >= 30s ago (30001ms) -> cooldown expired -> allows Tier 2 redirect
  {
    const oldTs = Date.now() - 30001;
    const { redirects, events } = setupBrowserMocks({ iframeOutcome: 'error', initialTs: oldTs });
    globalThis.fetch = async () => ({ type: 'opaqueredirect', status: 0, ok: false });

    await assert.rejects(
      () => apiFetch('/api/agents/activity'),
      (err) => err && err.isAuthRedirecting === true
    );
    assert.equal(redirects.length, 1, 'BVA > 30s: must allow Tier 2 redirect after 30s cooldown');
    assert.equal(events.includes('auth-session-expired'), false);
  }

  // Clean up mocks
  delete globalThis.document;
  delete globalThis.sessionStorage;

  console.log('[PASS] All HOM-534 silent SSO refresh & BVA tests passed.');
}

runTests().catch((err) => {
  console.error('[FAIL]', err);
  process.exit(1);
});
