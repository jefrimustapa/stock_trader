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
}

runTests().catch((err) => {
  console.error('[FAIL]', err);
  process.exit(1);
});
