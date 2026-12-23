export const EMAIL_PATTERN = /^[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}$/;

const AUTH_ROUTES = new Set(['/login', '/signup']);

export function parseAllergensInput(raw) {
  const seen = new Set();
  const normalized = [];
  for (const part of String(raw || '').split(',')) {
    const cleaned = part.trim().toLowerCase();
    if (cleaned && !seen.has(cleaned)) {
      seen.add(cleaned);
      normalized.push(cleaned);
    }
  }
  return normalized;
}

/**
 * Resolve a post-authentication redirect target safely.
 * Rejects external URLs, protocol-relative URLs (//...), backslash variants,
 * and authentication routes (/login, /signup) to prevent open redirects and loops.
 */
export function resolveAuthRedirectTarget(locationState, fallback = '/restaurants') {
  const from = locationState?.from;
  if (!from) return fallback;

  let rawTarget = '';
  if (typeof from === 'string') {
    rawTarget = from.trim();
  } else if (typeof from === 'object' && from !== null && typeof from.pathname === 'string') {
    const pathname = from.pathname.trim();
    const search = typeof from.search === 'string' ? from.search : '';
    const hash = typeof from.hash === 'string' ? from.hash : '';
    rawTarget = `${pathname}${search}${hash}`;
  }

  if (
    !rawTarget ||
    !rawTarget.startsWith('/') ||
    rawTarget.startsWith('//') ||
    rawTarget.includes('\\')
  ) {
    return fallback;
  }

  const pathnameOnly = rawTarget.split(/[?#]/, 1)[0];
  if (AUTH_ROUTES.has(pathnameOnly)) {
    return fallback;
  }

  return rawTarget;
}

export function buildSafeFromState(locationState) {
  const from = locationState?.from;
  if (!from) return undefined;
  const resolved = resolveAuthRedirectTarget(locationState, '');
  return resolved ? { from: resolved } : undefined;
}
