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
 * Returns true when a Fetch Response indicates an expired SSO session.
 * With `redirect: 'manual'`, 302 redirects to the Authentik login outpost
 * produce `type === 'opaqueredirect'` (status 0) without triggering CORS.
 */
export function isSessionExpiredResponse(res) {
  if (!res) return false;
  return res.type === 'opaqueredirect' || res.status === 401 || res.status === 302;
}

/**
 * Fetch wrapper that defaults to `redirect: 'manual'` so expired Authentik
 * sessions do not trigger cross-origin CORS `TypeError: Failed to fetch`.
 */
export async function apiFetch(url, options = {}) {
  const res = await fetch(url, {
    redirect: 'manual',
    ...options,
  });

  if (isSessionExpiredResponse(res)) {
    if (typeof window !== 'undefined' && typeof window.dispatchEvent === 'function') {
      window.dispatchEvent(new CustomEvent('auth-session-expired'));
    }
    throw new SessionExpiredError();
  }

  return res;
}
