import React, { useEffect, useState } from 'react';
import { Link, Navigate, useLocation, useNavigate } from 'react-router-dom';
import { EyeIcon, EyeOffIcon, GenieLogoIcon } from '../components/Icons';
import { useApp } from '../context/AppContext';

const EMAIL_PATTERN = /^[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}$/;

function resolveRedirectTarget(locationState) {
  const from = locationState?.from;
  if (!from) return '/restaurants';
  if (typeof from === 'string') {
    return from.startsWith('/') && !from.startsWith('//') && from !== '/login' ? from : '/restaurants';
  }
  const pathname = from.pathname || '/restaurants';
  const search = from.search || '';
  return pathname.startsWith('/') && !pathname.startsWith('//') && pathname !== '/login'
    ? `${pathname}${search}`
    : '/restaurants';
}

export function LoginPage() {
  const navigate = useNavigate();
  const location = useLocation();
  const { authUser, authInitialized, authLoading, authError, setAuthError, login } = useApp();

  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [showPassword, setShowPassword] = useState(false);
  const [localError, setLocalError] = useState(null);

  const redirectTarget = resolveRedirectTarget(location.state);

  useEffect(() => {
    setAuthError(null);
  }, [setAuthError]);

  if (authInitialized && authUser) {
    return <Navigate to={redirectTarget} replace />;
  }

  const handleSubmit = async (e) => {
    e.preventDefault();
    if (authLoading) return;

    setLocalError(null);
    setAuthError(null);

    const trimmedEmail = email.trim();
    if (!trimmedEmail) {
      setLocalError('Please enter your email address.');
      return;
    }
    if (trimmedEmail.length > 255 || !EMAIL_PATTERN.test(trimmedEmail)) {
      setLocalError('Please enter a valid email address.');
      return;
    }
    if (!password) {
      setLocalError('Please enter your password.');
      return;
    }
    if (password.length > 128) {
      setLocalError('Password must be 128 characters or fewer.');
      return;
    }

    const res = await login({ email: trimmedEmail, password });
    if (res?.ok) {
      setPassword('');
      navigate(redirectTarget, { replace: true });
    }
  };

  const displayedError = localError || authError;

  return (
    <main className="auth-standalone-shell" aria-label="Sign in to Twiggy Genie">
      <section className="auth-standalone-card">
        <div className="auth-header-brand">
          <Link to="/restaurants" aria-label="Twiggy Genie home" style={{ display: 'inline-flex' }}>
            <GenieLogoIcon size={44} />
          </Link>
          <h1>Sign in to Twiggy Genie</h1>
          <p>Access your saved preferences, cart, and orders</p>
        </div>

        {displayedError && (
          <div className="alert error" role="alert" style={{ marginBottom: 16 }}>
            {displayedError}
          </div>
        )}

        <form onSubmit={handleSubmit} noValidate>
          <div style={{ display: 'grid', gap: 14 }}>
            <div>
              <label className="field-label" htmlFor="standalone-login-email">
                Email Address
              </label>
              <input
                id="standalone-login-email"
                name="email"
                type="email"
                autoComplete="email"
                maxLength={255}
                className="text-input"
                placeholder="you@example.com"
                value={email}
                onChange={(e) => {
                  setEmail(e.target.value);
                  if (localError) setLocalError(null);
                }}
                disabled={authLoading}
                required
              />
            </div>

            <div>
              <label className="field-label" htmlFor="standalone-login-password">
                Password
              </label>
              <div className="password-field-wrap">
                <input
                  id="standalone-login-password"
                  name="password"
                  type={showPassword ? 'text' : 'password'}
                  autoComplete="current-password"
                  maxLength={128}
                  className="text-input"
                  placeholder="Enter your password"
                  value={password}
                  onChange={(e) => {
                    setPassword(e.target.value);
                    if (localError) setLocalError(null);
                  }}
                  disabled={authLoading}
                  required
                />
                <button
                  type="button"
                  className="password-toggle-btn"
                  aria-label={showPassword ? 'Hide password' : 'Show password'}
                  onClick={() => setShowPassword((prev) => !prev)}
                  disabled={authLoading}
                >
                  {showPassword ? <EyeOffIcon size={17} /> : <EyeIcon size={17} />}
                </button>
              </div>
            </div>

            <button
              type="submit"
              className="btn-primary"
              disabled={authLoading}
              style={{ width: '100%', padding: '11px 16px', marginTop: 4 }}
            >
              {authLoading ? 'Signing In...' : 'Sign In'}
            </button>
          </div>
        </form>

        <div className="auth-footer-links">
          <div>
            New to Twiggy Genie?{' '}
            <Link
              to="/account?mode=register"
              state={{ from: location.state?.from }}
              className="auth-link"
            >
              Create an account
            </Link>
          </div>
          <Link to="/restaurants" className="auth-link" style={{ fontWeight: 500, fontSize: '0.82rem' }}>
            ← Browse restaurants without signing in
          </Link>
        </div>
      </section>
    </main>
  );
}
