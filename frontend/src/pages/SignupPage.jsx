import React, { useEffect, useState } from 'react';
import { Link, Navigate, useLocation, useNavigate } from 'react-router-dom';
import { EyeIcon, EyeOffIcon, GenieLogoIcon } from '../components/Icons';
import { useApp } from '../context/AppContext';
import {
  buildSafeFromState,
  EMAIL_PATTERN,
  getOnboardingPathForUser,
  resolveAuthRedirectTarget,
} from '../utils/authRedirect';

export function SignupPage() {
  const navigate = useNavigate();
  const location = useLocation();
  const { authUser, authInitialized, authLoading, authError, setAuthError, register } = useApp();

  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [confirmPassword, setConfirmPassword] = useState('');
  const [showPassword, setShowPassword] = useState(false);
  const [showConfirmPassword, setShowConfirmPassword] = useState(false);
  const [fieldErrors, setFieldErrors] = useState({});
  const [localError, setLocalError] = useState(null);

  const redirectTarget = resolveAuthRedirectTarget(location.state);
  const safeFromState = buildSafeFromState(location.state);

  useEffect(() => {
    setAuthError(null);
  }, [setAuthError]);

  if (authInitialized && authUser) {
    const dest = authUser.onboarding_completed === false
      ? getOnboardingPathForUser(authUser)
      : redirectTarget;
    return <Navigate to={dest} replace />;
  }

  const clearFieldError = (field) => {
    if (fieldErrors[field]) {
      setFieldErrors((prev) => {
        const next = { ...prev };
        delete next[field];
        return next;
      });
    }
    if (localError) setLocalError(null);
    if (authError) setAuthError(null);
  };

  const handleSubmit = async (e) => {
    e.preventDefault();
    if (authLoading) return;

    setLocalError(null);
    setAuthError(null);

    const errors = {};
    const trimmedEmail = email.trim();

    if (!trimmedEmail) {
      errors.email = 'Please enter your email address.';
    } else if (trimmedEmail.length > 255 || !EMAIL_PATTERN.test(trimmedEmail)) {
      errors.email = 'Please enter a valid email address.';
    }

    if (!password) {
      errors.password = 'Please enter a password.';
    } else if (password.length < 8) {
      errors.password = 'Password must be at least 8 characters.';
    } else if (password.length > 128) {
      errors.password = 'Password must be 128 characters or fewer.';
    } else if (!password.trim()) {
      errors.password = 'Password must not be whitespace only.';
    }

    if (!confirmPassword) {
      errors.confirmPassword = 'Please confirm your password.';
    } else if (confirmPassword !== password) {
      errors.confirmPassword = 'Passwords do not match.';
    }

    if (Object.keys(errors).length > 0) {
      setFieldErrors(errors);
      setLocalError(Object.values(errors)[0]);
      return;
    }

    setFieldErrors({});
    const res = await register({
      email: trimmedEmail,
      password,
    });

    if (res?.ok) {
      setPassword('');
      setConfirmPassword('');
      navigate(getOnboardingPathForUser(res.user), { replace: true });
    }
  };

  const displayedError = localError || authError;

  return (
    <main className="auth-standalone-shell" aria-label="Create a Twiggy Genie account">
      <section className="auth-standalone-card">
        <div className="auth-header-brand">
          <Link to="/" aria-label="Twiggy Genie home" style={{ display: 'inline-flex' }}>
            <GenieLogoIcon size={44} />
          </Link>
          <h1>Create your Twiggy Genie account</h1>
          <p>Sign up with your email to get started — you&apos;ll personalize your profile next</p>
        </div>

        {displayedError && (
          <div className="alert error" role="alert" style={{ marginBottom: 16 }}>
            {displayedError}
          </div>
        )}

        <form onSubmit={handleSubmit} noValidate>
          <div style={{ display: 'grid', gap: 14 }}>
            <div>
              <label className="field-label" htmlFor="signup-email">
                Email Address
              </label>
              <input
                id="signup-email"
                name="email"
                type="email"
                autoComplete="email"
                maxLength={255}
                className="text-input"
                placeholder="you@example.com"
                value={email}
                aria-invalid={Boolean(fieldErrors.email)}
                aria-describedby={fieldErrors.email ? 'signup-email-err' : undefined}
                onChange={(e) => {
                  setEmail(e.target.value);
                  clearFieldError('email');
                }}
                disabled={authLoading}
                required
              />
              {fieldErrors.email && (
                <div id="signup-email-err" className="field-error-text">
                  {fieldErrors.email}
                </div>
              )}
            </div>

            <div>
              <label className="field-label" htmlFor="signup-password">
                Password (min 8 characters)
              </label>
              <div className="password-field-wrap">
                <input
                  id="signup-password"
                  name="password"
                  type={showPassword ? 'text' : 'password'}
                  autoComplete="new-password"
                  maxLength={128}
                  className="text-input"
                  placeholder="At least 8 characters"
                  value={password}
                  aria-invalid={Boolean(fieldErrors.password)}
                  aria-describedby={fieldErrors.password ? 'signup-password-err' : undefined}
                  onChange={(e) => {
                    setPassword(e.target.value);
                    clearFieldError('password');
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
              {fieldErrors.password && (
                <div id="signup-password-err" className="field-error-text">
                  {fieldErrors.password}
                </div>
              )}
            </div>

            <div>
              <label className="field-label" htmlFor="signup-confirm-password">
                Confirm Password
              </label>
              <div className="password-field-wrap">
                <input
                  id="signup-confirm-password"
                  name="confirmPassword"
                  type={showConfirmPassword ? 'text' : 'password'}
                  autoComplete="new-password"
                  maxLength={128}
                  className="text-input"
                  placeholder="Re-enter your password"
                  value={confirmPassword}
                  aria-invalid={Boolean(fieldErrors.confirmPassword)}
                  aria-describedby={
                    fieldErrors.confirmPassword ? 'signup-confirm-password-err' : undefined
                  }
                  onChange={(e) => {
                    setConfirmPassword(e.target.value);
                    clearFieldError('confirmPassword');
                  }}
                  disabled={authLoading}
                  required
                />
                <button
                  type="button"
                  className="password-toggle-btn"
                  aria-label={showConfirmPassword ? 'Hide confirm password' : 'Show confirm password'}
                  onClick={() => setShowConfirmPassword((prev) => !prev)}
                  disabled={authLoading}
                >
                  {showConfirmPassword ? <EyeOffIcon size={17} /> : <EyeIcon size={17} />}
                </button>
              </div>
              {fieldErrors.confirmPassword && (
                <div id="signup-confirm-password-err" className="field-error-text">
                  {fieldErrors.confirmPassword}
                </div>
              )}
            </div>

            <button
              type="submit"
              className="btn-primary"
              disabled={authLoading}
              style={{ width: '100%', padding: '11px 16px', marginTop: 4 }}
            >
              {authLoading ? 'Creating Account...' : 'Create Account'}
            </button>
          </div>
        </form>

        <div className="auth-footer-links">
          <div>
            Already have an account?{' '}
            <Link to="/login" state={safeFromState} className="auth-link">
              Sign in
            </Link>
          </div>
        </div>
      </section>
    </main>
  );
}
