import React, { useEffect, useState } from 'react';
import { Link, useLocation, useNavigate, useSearchParams } from 'react-router-dom';
import { useApp } from '../context/AppContext';
import { formatDateTime, formatINR } from '../utils/formatters';

const EMAIL_PATTERN = /^[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}$/;

function parseAllergensInput(raw) {
  return String(raw || '')
    .split(',')
    .map((item) => item.trim().toLowerCase())
    .filter(Boolean);
}

function resolvePostRegisterTarget(locationState) {
  const from = locationState?.from;
  if (!from) return null;
  if (typeof from === 'string') {
    return from.startsWith('/') && !from.startsWith('//') && from !== '/login' ? from : null;
  }
  const pathname = from.pathname || null;
  const search = from.search || '';
  return pathname && pathname.startsWith('/') && !pathname.startsWith('//') && pathname !== '/login'
    ? `${pathname}${search}`
    : null;
}

export function AccountPage() {
  const location = useLocation();
  const navigate = useNavigate();
  const [searchParams] = useSearchParams();
  const {
    authUser,
    authLoading,
    authError,
    setAuthError,
    register,
    logout,
    updateProfile,
  } = useApp();

  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [city, setCity] = useState('');
  const [diet, setDiet] = useState('veg');
  const [allergensText, setAllergensText] = useState('');
  const [defaultBudget, setDefaultBudget] = useState('');
  const [deliveryAddress, setDeliveryAddress] = useState('');
  const [localError, setLocalError] = useState(null);
  const [saveSuccess, setSaveSuccess] = useState(null);

  const requestedRegister = searchParams.get('mode') === 'register';

  useEffect(() => {
    setLocalError(null);
    setAuthError(null);
  }, [requestedRegister, setAuthError]);

  useEffect(() => {
    if (authUser) {
      setCity(authUser.city || '');
      setDiet(authUser.diet || 'veg');
      setAllergensText((authUser.allergens || []).join(', '));
      setDefaultBudget(
        authUser.default_budget != null ? String(authUser.default_budget) : ''
      );
      setDeliveryAddress(authUser.delivery_address || '');
    } else {
      setCity('');
      setDiet('veg');
      setAllergensText('');
      setDefaultBudget('');
      setDeliveryAddress('');
    }
  }, [authUser]);

  const handleRegisterSubmit = async (e) => {
    e.preventDefault();
    if (authLoading) return;
    setLocalError(null);
    setSaveSuccess(null);

    const trimmedEmail = email.trim();
    if (!trimmedEmail || trimmedEmail.length > 255 || !EMAIL_PATTERN.test(trimmedEmail)) {
      setLocalError('Please enter a valid email address.');
      return;
    }
    if (password.length < 8) {
      setLocalError('Password must be at least 8 characters.');
      return;
    }
    if (!password.trim()) {
      setLocalError('Password must not be whitespace only.');
      return;
    }
    if (deliveryAddress.trim() && deliveryAddress.trim().length < 5) {
      setLocalError('Delivery address must be at least 5 characters if provided.');
      return;
    }
    if (defaultBudget !== '' && Number(defaultBudget) <= 0) {
      setLocalError('Default budget must be greater than 0.');
      return;
    }

    const res = await register({
      email: trimmedEmail,
      password,
      city: city.trim(),
      deliveryAddress: deliveryAddress.trim() || null,
      diet,
      allergens: parseAllergensInput(allergensText),
      defaultBudget: defaultBudget === '' ? null : Number(defaultBudget),
    });
    if (res?.ok) {
      setPassword('');
      const target = resolvePostRegisterTarget(location.state);
      navigate(target || '/account', { replace: true });
    }
  };

  const handleProfileSave = async (e) => {
    e.preventDefault();
    if (authLoading) return;
    setLocalError(null);
    setSaveSuccess(null);
    if (deliveryAddress.trim() && deliveryAddress.trim().length < 5) {
      setLocalError('Delivery address must be at least 5 characters if provided.');
      return;
    }
    if (defaultBudget !== '' && Number(defaultBudget) <= 0) {
      setLocalError('Default budget must be greater than 0.');
      return;
    }

    const res = await updateProfile({
      city: city.trim(),
      deliveryAddress: deliveryAddress.trim() || null,
      diet,
      allergens: parseAllergensInput(allergensText),
      defaultBudget: defaultBudget === '' ? null : Number(defaultBudget),
    });
    if (res?.ok) {
      setSaveSuccess('Profile updated successfully.');
    }
  };

  const displayedError = localError || authError;

  return (
    <div className="page-scroll">
      <div className="page-container">
        <div className="page-header">
          <div>
            <h1 className="page-title">
              {authUser ? 'My Account & Profile' : 'Create Account'}
            </h1>
            <p className="page-subtitle">
              {authUser
                ? 'Manage your saved dining preferences, allergens, budget, and delivery address.'
                : 'Register for Twiggy Genie to save dietary preferences, allergens, and delivery details.'}
            </p>
          </div>
          {authUser ? (
            <button
              type="button"
              className="btn-secondary"
              onClick={() => {
                setSaveSuccess(null);
                setLocalError(null);
                logout();
              }}
            >
              Sign Out
            </button>
          ) : (
            <Link
              to="/login"
              state={{ from: location.state?.from }}
              className="btn-secondary"
              style={{ textDecoration: 'none' }}
            >
              Sign In
            </Link>
          )}
        </div>

        {displayedError && (
          <div className="alert error" role="alert" style={{ marginBottom: 16 }}>
            {displayedError}
          </div>
        )}

        {saveSuccess && (
          <div className="alert success" role="status" style={{ marginBottom: 16 }}>
            {saveSuccess}
          </div>
        )}

        {!authUser ? (
          <div className="card" style={{ maxWidth: 560 }}>
            <div className="card-body">
              <div style={{ fontSize: '0.86rem', color: 'var(--text-secondary)', marginBottom: 10 }}>
                Already have an account?{' '}
                <Link
                  to="/login"
                  state={{ from: location.state?.from }}
                  className="auth-link"
                >
                  Go to the Sign In page
                </Link>
              </div>

              <form onSubmit={handleRegisterSubmit} noValidate>
                <div style={{ display: 'grid', gap: 12 }}>
                  <div>
                    <label className="field-label" htmlFor="reg-email">
                      Email
                    </label>
                    <input
                      id="reg-email"
                      type="email"
                      maxLength={255}
                      className="text-input"
                      placeholder="you@example.com"
                      value={email}
                      onChange={(e) => setEmail(e.target.value)}
                      disabled={authLoading}
                    />
                  </div>
                  <div>
                    <label className="field-label" htmlFor="reg-password">
                      Password (min 8 characters)
                    </label>
                    <input
                      id="reg-password"
                      type="password"
                      maxLength={128}
                      className="text-input"
                      placeholder="At least 8 characters"
                      value={password}
                      onChange={(e) => setPassword(e.target.value)}
                      disabled={authLoading}
                    />
                  </div>
                  <div className="form-row-2col">
                    <div>
                      <label className="field-label" htmlFor="reg-city">
                        City
                      </label>
                      <input
                        id="reg-city"
                        type="text"
                        maxLength={100}
                        className="text-input"
                        placeholder="e.g., Bengaluru"
                        value={city}
                        onChange={(e) => setCity(e.target.value)}
                        disabled={authLoading}
                      />
                    </div>
                    <div>
                      <label className="field-label" htmlFor="reg-diet">
                        Dietary Preference
                      </label>
                      <select
                        id="reg-diet"
                        className="text-input"
                        value={diet}
                        onChange={(e) => setDiet(e.target.value)}
                        disabled={authLoading}
                      >
                        <option value="veg">Veg</option>
                        <option value="nonveg">Non-Veg</option>
                        <option value="jain">Jain</option>
                        <option value="eggetarian">Eggetarian</option>
                      </select>
                    </div>
                  </div>
                  <div className="form-row-2col">
                    <div>
                      <label className="field-label" htmlFor="reg-allergens">
                        Allergens (comma-separated)
                      </label>
                      <input
                        id="reg-allergens"
                        type="text"
                        className="text-input"
                        placeholder="e.g., peanut, dairy"
                        value={allergensText}
                        onChange={(e) => setAllergensText(e.target.value)}
                        disabled={authLoading}
                      />
                    </div>
                    <div>
                      <label className="field-label" htmlFor="reg-budget">
                        Default Budget (INR)
                      </label>
                      <input
                        id="reg-budget"
                        type="number"
                        min="1"
                        className="text-input"
                        placeholder="e.g., 500"
                        value={defaultBudget}
                        onChange={(e) => setDefaultBudget(e.target.value)}
                        disabled={authLoading}
                      />
                    </div>
                  </div>
                  <div>
                    <label className="field-label" htmlFor="reg-address">
                      Delivery Address (optional)
                    </label>
                    <input
                      id="reg-address"
                      type="text"
                      maxLength={300}
                      className="text-input"
                      placeholder="e.g., 42 MG Road, Indiranagar, Bengaluru"
                      value={deliveryAddress}
                      onChange={(e) => setDeliveryAddress(e.target.value)}
                      disabled={authLoading}
                    />
                  </div>
                  <button
                    type="submit"
                    className="btn-primary"
                    disabled={authLoading}
                    style={{ marginTop: 4 }}
                  >
                    {authLoading ? 'Creating Account...' : 'Create Account'}
                  </button>
                </div>
              </form>
            </div>
          </div>
        ) : (
          <div style={{ display: 'grid', gap: 18, maxWidth: 720 }}>
            <section className="card" aria-label="Account summary">
              <div className="card-body">
                <div
                  style={{
                    display: 'flex',
                    justifyContent: 'space-between',
                    alignItems: 'center',
                    flexWrap: 'wrap',
                    gap: 8,
                  }}
                >
                  <div>
                    <h2 style={{ margin: 0, fontSize: '1.08rem', overflowWrap: 'anywhere' }}>
                      {authUser.email || 'Evaluation User'}
                    </h2>
                    <div style={{ fontSize: '0.82rem', color: 'var(--text-muted)', marginTop: 2 }}>
                      User ID: <code>{authUser.user_id}</code>
                    </div>
                  </div>
                  <span className="avail-badge open" style={{ textTransform: 'uppercase' }}>
                    {authUser.diet}
                  </span>
                </div>
                <div className="meta-row" style={{ marginTop: 12 }}>
                  <span>City: {authUser.city || 'Not set'}</span>
                  <span>
                    Budget:{' '}
                    {authUser.default_budget != null
                      ? formatINR(authUser.default_budget)
                      : 'Not set'}
                  </span>
                  <span>
                    Allergens: {authUser.allergens?.length ? authUser.allergens.join(', ') : 'None'}
                  </span>
                </div>
                <div style={{ fontSize: '0.84rem', color: 'var(--text-secondary)', marginTop: 8 }}>
                  Delivery Address: {authUser.delivery_address || 'Not set'}
                </div>
                <div style={{ fontSize: '0.76rem', color: 'var(--text-muted)', marginTop: 8 }}>
                  Member since {formatDateTime(authUser.created_at)} · Last updated{' '}
                  {formatDateTime(authUser.updated_at)}
                </div>
              </div>
            </section>

            <section className="card" aria-label="Edit profile">
              <div className="card-body">
                <h2 style={{ marginTop: 0, marginBottom: 14, fontSize: '1.05rem' }}>
                  Edit Profile
                </h2>
                <form onSubmit={handleProfileSave} noValidate>
                  <div style={{ display: 'grid', gap: 12 }}>
                    <div className="form-row-2col">
                      <div>
                        <label className="field-label" htmlFor="prof-city">
                          City
                        </label>
                        <input
                          id="prof-city"
                          type="text"
                          maxLength={100}
                          className="text-input"
                          value={city}
                          onChange={(e) => setCity(e.target.value)}
                          disabled={authLoading}
                        />
                      </div>
                      <div>
                        <label className="field-label" htmlFor="prof-diet">
                          Dietary Preference
                        </label>
                        <select
                          id="prof-diet"
                          className="text-input"
                          value={diet}
                          onChange={(e) => setDiet(e.target.value)}
                          disabled={authLoading}
                        >
                          <option value="veg">Veg</option>
                          <option value="nonveg">Non-Veg</option>
                          <option value="jain">Jain</option>
                          <option value="eggetarian">Eggetarian</option>
                        </select>
                      </div>
                    </div>
                    <div className="form-row-2col">
                      <div>
                        <label className="field-label" htmlFor="prof-allergens">
                          Allergens (comma-separated)
                        </label>
                        <input
                          id="prof-allergens"
                          type="text"
                          className="text-input"
                          placeholder="e.g., peanut, gluten"
                          value={allergensText}
                          onChange={(e) => setAllergensText(e.target.value)}
                          disabled={authLoading}
                        />
                      </div>
                      <div>
                        <label className="field-label" htmlFor="prof-budget">
                          Default Budget (INR)
                        </label>
                        <input
                          id="prof-budget"
                          type="number"
                          min="1"
                          className="text-input"
                          value={defaultBudget}
                          onChange={(e) => setDefaultBudget(e.target.value)}
                          disabled={authLoading}
                        />
                      </div>
                    </div>
                    <div>
                      <label className="field-label" htmlFor="prof-address">
                        Delivery Address
                      </label>
                      <input
                        id="prof-address"
                        type="text"
                        maxLength={300}
                        className="text-input"
                        placeholder="e.g., 42 MG Road, Indiranagar, Bengaluru"
                        value={deliveryAddress}
                        onChange={(e) => setDeliveryAddress(e.target.value)}
                        disabled={authLoading}
                      />
                    </div>
                    <div>
                      <button type="submit" className="btn-primary" disabled={authLoading}>
                        {authLoading ? 'Saving...' : 'Save Profile'}
                      </button>
                    </div>
                  </div>
                </form>
              </div>
            </section>
          </div>
        )}
      </div>
    </div>
  );
}
