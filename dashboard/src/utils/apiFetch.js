const SILENT_REFRESH_TIMEOUT_MS = 4000;
const AUTO_REFRESH_STORAGE_KEY = 'ak_auto_refresh_ts';
const AUTO_REFRESH_COOLDOWN_MS = 30000;

let refreshPromise = null;

/**
 * Error thrown when an API request encounters an expired Authentik SSO session
 * (opaque redirect from NPM/Authentik outpost or HTTP 401/302).
 */
export class SessionExpiredError extends Error {
  constructor(message = 'Your SSO session has expired. Please reload to sign in again.') {
    super(message);
    this.name = 'SessionExpiredError';
    this.isAuthExpired = true;
  }
}

/**
 * Error thrown when a top-level Authentik outpost redirect has been initiated
 * to silently mint a new proxy cookie without flashing an expired-session banner.
 */
export class AuthRedirectingError extends Error {
  constructor(message = 'Refreshing SSO session...') {
    super(message);
    this.name = 'AuthRedirectingError';
    this.isAuthRedirecting = true;
  }
}

/**
 * Returns true when a Fetch Response indicates an expired SSO session.
 * With `redirect: 'manual'`, 302 redirects to the Authentik login outpost
 * produce `type === 'opaqueredirect'` (status 0) without triggering CORS.
 */
export function isSessionExpiredResponse(res) {
  if (!res) return false;
  return res.type === 'opaqueredirect' || res.status === 401 || res.status === 302;
}

function dispatchAuthEvent(eventName) {
  if (typeof window !== 'undefined' && typeof window.dispatchEvent === 'function') {
    window.dispatchEvent(new CustomEvent(eventName));
  }
}

/**
 * Tier 1: Attempt to mint a fresh Authentik proxy cookie via a hidden iframe
 * and verify with a lightweight `/api/status` probe.
 */
async function tryIframeSilentRefresh() {
  if (typeof document === 'undefined' || typeof document.createElement !== 'function' || !document.body) {
    return false;
  }

  const origin = (typeof window !== 'undefined' && window.location && window.location.origin) || '';
  const rdTarget = `${origin}/api/status`;
  const startUrl = `/outpost.goauthentik.io/start?rd=${encodeURIComponent(rdTarget)}`;

  const iframe = document.createElement('iframe');
  iframe.style.display = 'none';
  iframe.setAttribute('aria-hidden', 'true');

  try {
    await new Promise((resolve) => {
      let settled = false;
      const finish = () => {
        if (settled) return;
        settled = true;
        clearTimeout(timer);
        resolve();
      };
      const timer = setTimeout(finish, SILENT_REFRESH_TIMEOUT_MS);
      iframe.onload = finish;
      iframe.onerror = finish;
      iframe.src = startUrl;
      document.body.appendChild(iframe);
    });
  } finally {
    if (typeof iframe.remove === 'function') {
      iframe.remove();
    } else if (iframe.parentNode) {
      iframe.parentNode.removeChild(iframe);
    }
  }

  try {
    const probeRes = await fetch('/api/status', { redirect: 'manual', cache: 'no-store' });
    return Boolean(probeRes && probeRes.ok && !isSessionExpiredResponse(probeRes));
  } catch {
    return false;
  }
}

/**
 * Tier 2: Guarded top-level navigation to `/outpost.goauthentik.io/start` when
 * iframe framing is blocked (e.g., `X-Frame-Options: SAMEORIGIN`), rate-limited
 * to at most once per 30 seconds via `sessionStorage`.
 */
function tryGuardedTopLevelRedirect() {
  if (typeof window === 'undefined' || !window.location || typeof window.location.assign !== 'function') {
    return false;
  }

  const now = Date.now();
  let lastAttempt = 0;
  try {
    if (typeof sessionStorage !== 'undefined') {
      lastAttempt = Number(sessionStorage.getItem(AUTO_REFRESH_STORAGE_KEY) || 0);
    }
  } catch {
    lastAttempt = 0;
  }

  if (lastAttempt && now - lastAttempt < AUTO_REFRESH_COOLDOWN_MS) {
    return false;
  }

  try {
    if (typeof sessionStorage !== 'undefined') {
      sessionStorage.setItem(AUTO_REFRESH_STORAGE_KEY, String(now));
    }
  } catch {
    // Ignore storage errors; still perform single redirect.
  }

  const returnTo = window.location.href || '/';
  window.location.assign(`/outpost.goauthentik.io/start?rd=${encodeURIComponent(returnTo)}`);
  return true;
}

/**
 * Single-flight silent session refresh shared across concurrent `apiFetch` calls.
 * Returns `{ refreshed: boolean, redirecting: boolean }`.
 */
async function attemptSilentRefresh() {
  if (!refreshPromise) {
    refreshPromise = (async () => {
      const iframeOk = await tryIframeSilentRefresh();
      if (iframeOk) {
        return { refreshed: true, redirecting: false };
      }
      const redirecting = tryGuardedTopLevelRedirect();
      return { refreshed: false, redirecting };
    })().finally(() => {
      refreshPromise = null;
    });
  }
  return refreshPromise;
}

/**
 * Fetch wrapper that defaults to `redirect: 'manual'` so expired Authentik
 * sessions do not trigger cross-origin CORS `TypeError: Failed to fetch`.
 * Attempts a single-flight silent refresh and automatic retry before failing.
 */
export async function apiFetch(url, options = {}) {
  const { _isRetry = false, ...fetchOptions } = options;
  const res = await fetch(url, {
    redirect: 'manual',
    ...fetchOptions,
  });

  if (!isSessionExpiredResponse(res)) {
    return res;
  }

  if (!_isRetry) {
    const { refreshed, redirecting } = await attemptSilentRefresh();
    if (refreshed) {
      const retryRes = await fetch(url, {
        redirect: 'manual',
        ...fetchOptions,
      });
      if (!isSessionExpiredResponse(retryRes)) {
        dispatchAuthEvent('auth-session-recovered');
        return retryRes;
      }
    } else if (redirecting) {
      throw new AuthRedirectingError();
    }
  }

  dispatchAuthEvent('auth-session-expired');
  throw new SessionExpiredError();
}
