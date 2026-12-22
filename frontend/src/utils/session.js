/**
 * Prototype browser session & user identity helpers.
 * Note: Stores only opaque prototype identifiers (never API keys or secrets).
 */

const USER_ID_KEY = 'twiggy_genie_user_id';
const ACTIVE_SESSION_KEY = 'twiggy_genie_active_session_id';
const RECENT_SESSIONS_KEY = 'twiggy_genie_recent_sessions';

function randomToken(len = 8) {
  if (typeof crypto !== 'undefined' && crypto.getRandomValues) {
    const bytes = new Uint8Array(len);
    crypto.getRandomValues(bytes);
    return Array.from(bytes, (b) => b.toString(16).padStart(2, '0'))
      .join('')
      .slice(0, len);
  }
  return Math.random().toString(36).slice(2, 2 + len);
}

export function getOrCreatePrototypeUserId() {
  try {
    const existing = window.localStorage.getItem(USER_ID_KEY);
    if (existing && existing.trim()) {
      return existing.trim();
    }
    const created = `genie_user_${randomToken(8)}`;
    window.localStorage.setItem(USER_ID_KEY, created);
    return created;
  } catch {
    return `genie_user_${randomToken(8)}`;
  }
}

export function getStoredActiveSessionId() {
  try {
    return window.sessionStorage.getItem(ACTIVE_SESSION_KEY) || null;
  } catch {
    return null;
  }
}

export function setStoredActiveSessionId(sessionId) {
  try {
    if (sessionId) {
      window.sessionStorage.setItem(ACTIVE_SESSION_KEY, sessionId);
    } else {
      window.sessionStorage.removeItem(ACTIVE_SESSION_KEY);
    }
  } catch {
    // Ignore storage errors in restricted environments
  }
}

export function getStoredRecentSessions(userId) {
  try {
    const raw = window.localStorage.getItem(RECENT_SESSIONS_KEY);
    if (!raw) return [];
    const parsed = JSON.parse(raw);
    if (!Array.isArray(parsed)) return [];
    return parsed.filter((s) => s && s.userId === userId && s.sessionId);
  } catch {
    return [];
  }
}

export function saveRecentSession(userId, sessionId, title) {
  if (!userId || !sessionId) return [];
  try {
    const raw = window.localStorage.getItem(RECENT_SESSIONS_KEY);
    const all = raw ? JSON.parse(raw) : [];
    const safeList = Array.isArray(all) ? all : [];
    const filtered = safeList.filter(
      (item) => !(item.userId === userId && item.sessionId === sessionId)
    );
    const updated = [
      {
        userId,
        sessionId,
        title: (title || 'New Order Chat').slice(0, 48),
        updatedAt: new Date().toISOString(),
      },
      ...filtered,
    ].slice(0, 10);
    window.localStorage.setItem(RECENT_SESSIONS_KEY, JSON.stringify(updated));
    return updated.filter((s) => s.userId === userId);
  } catch {
    return [];
  }
}
