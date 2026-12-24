import React from 'react';
import { Link, useLocation } from 'react-router-dom';
import { useApp } from '../context/AppContext';

export function getUserInitials(user) {
  if (!user) return '?';
  const name = (user.full_name || '').trim();
  if (name) {
    const parts = name.split(/\s+/).filter(Boolean);
    if (parts.length >= 2) {
      return `${parts[0][0]}${parts[parts.length - 1][0]}`.toUpperCase();
    }
    return parts[0].slice(0, 2).toUpperCase();
  }
  const email = (user.email || '').trim();
  if (email) {
    return email.slice(0, 2).toUpperCase();
  }
  return 'TG';
}

/**
 * Top-right header profile control.
 * - Authenticated users see their circular avatar with initials linking to /account.
 * - Signed-out visitors see Sign In and Create Account links (no fake account).
 */
export function ProfileAvatarControl() {
  const location = useLocation();
  const { authUser, authInitialized } = useApp();

  if (!authInitialized && !authUser) {
    return <div className="header-auth-skeleton" aria-hidden="true" />;
  }

  if (!authUser) {
    return (
      <div className="header-auth-links" aria-label="Account access">
        <Link
          to="/login"
          state={{ from: location }}
          className="header-auth-btn secondary"
        >
          Sign In
        </Link>
        <Link
          to="/signup"
          state={{ from: location }}
          className="header-auth-btn primary"
        >
          Create Account
        </Link>
      </div>
    );
  }

  const initials = getUserInitials(authUser);
  const displayName = authUser.full_name || authUser.email || 'Account';

  return (
    <Link
      to="/account"
      className="header-avatar-link"
      aria-label={`Open profile for ${displayName}`}
      title={`${displayName} — Profile & Preferences`}
    >
      <span className="header-avatar-circle" aria-hidden="true">
        {initials}
      </span>
    </Link>
  );
}
