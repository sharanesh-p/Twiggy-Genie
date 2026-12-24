import React, { useEffect, useState } from 'react';
import { Link, useLocation } from 'react-router-dom';
import { FoodPreferencePicker } from '../components/FoodPreferencePicker';
import { useApp } from '../context/AppContext';
import {
  getOnboardingPathForUser,
  OFFICIAL_ALLERGEN_OPTIONS,
} from '../utils/authRedirect';
import { formatDateTime, formatINR } from '../utils/formatters';

export function AccountPage() {
  const location = useLocation();
  const {
    authUser,
    authInitialized,
    authLoading,
    authError,
    setAuthError,
    logout,
    updateProfile,
  } = useApp();

  const [fullName, setFullName] = useState('');
  const [city, setCity] = useState('');
  const [diet, setDiet] = useState('veg');
  const [allergens, setAllergens] = useState([]);
  const [foodPreferences, setFoodPreferences] = useState([]);
  const [defaultBudget, setDefaultBudget] = useState('');
  const [deliveryAddress, setDeliveryAddress] = useState('');
  const [coords, setCoords] = useState(null);
  const [geoMsg, setGeoMsg] = useState(null);
  const [localError, setLocalError] = useState(null);
  const [saveSuccess, setSaveSuccess] = useState(null);

  useEffect(() => {
    setLocalError(null);
    setAuthError(null);
  }, [setAuthError]);

  useEffect(() => {
    if (authUser) {
      setFullName(authUser.full_name || '');
      setCity(authUser.city || '');
      setDiet(authUser.diet || 'veg');
      setAllergens(Array.isArray(authUser.allergens) ? authUser.allergens : []);
      setFoodPreferences(Array.isArray(authUser.food_preferences) ? authUser.food_preferences : []);
      setDefaultBudget(
        authUser.default_budget != null ? String(authUser.default_budget) : ''
      );
      setDeliveryAddress(authUser.delivery_address || '');
      setCoords(
        authUser.latitude != null && authUser.longitude != null
          ? { latitude: authUser.latitude, longitude: authUser.longitude }
          : null
      );
    } else {
      setFullName('');
      setCity('');
      setDiet('veg');
      setAllergens([]);
      setFoodPreferences([]);
      setDefaultBudget('');
      setDeliveryAddress('');
      setCoords(null);
    }
  }, [authUser]);

  const toggleAllergen = (id) => {
    setAllergens((prev) =>
      prev.includes(id) ? prev.filter((item) => item !== id) : [...prev, id]
    );
  };

  const handleUpdateDeviceLocation = () => {
    setGeoMsg(null);
    if (typeof navigator === 'undefined' || !navigator.geolocation) {
      setGeoMsg({ type: 'warning', text: 'Device location is unavailable in this browser.' });
      return;
    }
    setGeoMsg({ type: 'info', text: 'Requesting device location...' });
    navigator.geolocation.getCurrentPosition(
      (pos) => {
        const next = {
          latitude: Number(pos.coords.latitude.toFixed(6)),
          longitude: Number(pos.coords.longitude.toFixed(6)),
        };
        setCoords(next);
        setGeoMsg({
          type: 'success',
          text: `Captured (${next.latitude}, ${next.longitude}). Click Save Profile to apply.`,
        });
      },
      () => {
        setGeoMsg({
          type: 'warning',
          text: 'Location permission denied or timed out. Manual city/address editing remains available.',
        });
      },
      { enableHighAccuracy: false, timeout: 10000 }
    );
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
    if (defaultBudget !== '' && Number(defaultBudget) > 100000) {
      setLocalError('Default budget must be ₹1,00,000 or less.');
      return;
    }

    const res = await updateProfile({
      fullName: fullName.trim() || null,
      city: city.trim(),
      deliveryAddress: deliveryAddress.trim() || null,
      ...(coords ? { latitude: coords.latitude, longitude: coords.longitude } : {}),
      diet,
      allergens,
      foodPreferences,
      defaultBudget: defaultBudget === '' ? null : Number(defaultBudget),
    });
    if (res?.ok) {
      setSaveSuccess('Profile updated successfully.');
      setGeoMsg(null);
    }
  };

  const displayedError = localError || authError;

  if (!authInitialized && !authUser) {
    return (
      <div className="page-scroll">
        <div className="page-container">
          <div className="card card-body">Loading account...</div>
        </div>
      </div>
    );
  }

  if (!authUser) {
    return (
      <div className="page-scroll">
        <div className="page-container">
          <div className="page-header">
            <div>
              <h1 className="page-title">My Account &amp; Profile</h1>
              <p className="page-subtitle">
                Manage your saved dining preferences, allergens, budget, and delivery address.
              </p>
            </div>
          </div>

          <div className="empty-state">
            <h3>Sign in to manage your account</h3>
            <p style={{ margin: '6px 0 18px' }}>
              Log in to your existing Twiggy Genie account or create a new one to save dietary
              preferences and delivery details.
            </p>
            <div style={{ display: 'flex', gap: 10, justifyContent: 'center', flexWrap: 'wrap' }}>
              <Link
                to="/login"
                state={{ from: location }}
                className="btn-primary"
                style={{ textDecoration: 'none' }}
              >
                Sign In
              </Link>
              <Link
                to="/signup"
                state={{ from: location }}
                className="btn-secondary"
                style={{ textDecoration: 'none' }}
              >
                Create Account
              </Link>
              <Link
                to="/restaurants"
                className="btn-secondary"
                style={{ textDecoration: 'none' }}
              >
                Browse Restaurants
              </Link>
            </div>
          </div>
        </div>
      </div>
    );
  }

  return (
    <div className="page-scroll">
      <div className="page-container">
        <div className="page-header">
          <div>
            <h1 className="page-title">My Account &amp; Profile</h1>
            <p className="page-subtitle">
              Manage your saved dining preferences, allergens, favorite dishes, and delivery details.
            </p>
          </div>
          <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
            {!authUser.onboarding_completed && (
              <Link
                to={getOnboardingPathForUser(authUser)}
                className="btn-primary"
                style={{ textDecoration: 'none' }}
              >
                Resume Onboarding
              </Link>
            )}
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
          </div>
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

        <div style={{ display: 'grid', gap: 18 }}>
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
                    {authUser.full_name || authUser.email || 'Evaluation User'}
                  </h2>
                  <div style={{ fontSize: '0.82rem', color: 'var(--text-muted)', marginTop: 2 }}>
                    {authUser.email && <span>{authUser.email} · </span>}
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
                <span>
                  Coordinates:{' '}
                  {authUser.latitude != null && authUser.longitude != null
                    ? `${authUser.latitude}, ${authUser.longitude}`
                    : 'Not shared'}
                </span>
              </div>
              <div style={{ fontSize: '0.84rem', color: 'var(--text-secondary)', marginTop: 8 }}>
                Delivery Address: {authUser.delivery_address || 'Not set'}
              </div>
              {authUser.food_preferences?.length > 0 && (
                <div style={{ fontSize: '0.84rem', color: 'var(--text-secondary)', marginTop: 6 }}>
                  Favorite Dishes: {authUser.food_preferences.join(', ')}
                </div>
              )}
              <div style={{ fontSize: '0.76rem', color: 'var(--text-muted)', marginTop: 8 }}>
                Member since {formatDateTime(authUser.created_at)} · Last updated{' '}
                {formatDateTime(authUser.updated_at)}
              </div>
            </div>
          </section>

          <section className="card" aria-label="Edit profile">
            <div className="card-body">
              <h2 style={{ marginTop: 0, marginBottom: 14, fontSize: '1.05rem' }}>
                Edit Profile &amp; Food Preferences
              </h2>
              <form onSubmit={handleProfileSave} noValidate>
                <div style={{ display: 'grid', gap: 14 }}>
                  <div className="form-row-2col">
                    <div>
                      <label className="field-label" htmlFor="prof-name">
                        Name
                      </label>
                      <input
                        id="prof-name"
                        type="text"
                        maxLength={120}
                        className="text-input"
                        placeholder="Your full name"
                        value={fullName}
                        onChange={(e) => setFullName(e.target.value)}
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

                  <div>
                    <div className="field-label">Allergens to Avoid</div>
                    <div className="allergen-chip-row">
                      {OFFICIAL_ALLERGEN_OPTIONS.map((alg) => {
                        const active = allergens.includes(alg.id);
                        return (
                          <button
                            key={alg.id}
                            type="button"
                            className={`allergen-chip ${active ? 'selected' : ''}`}
                            aria-pressed={active}
                            onClick={() => toggleAllergen(alg.id)}
                          >
                            {active ? `✕ ${alg.label}` : alg.label}
                          </button>
                        );
                      })}
                    </div>
                  </div>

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
                      <label className="field-label" htmlFor="prof-budget">
                        Default Budget (INR)
                      </label>
                      <input
                        id="prof-budget"
                        type="number"
                        min="1"
                        max="100000"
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

                  <div style={{ display: 'flex', alignItems: 'center', gap: 10, flexWrap: 'wrap' }}>
                    <button
                      type="button"
                      className="btn-secondary"
                      onClick={handleUpdateDeviceLocation}
                      disabled={authLoading}
                    >
                      Use Device Location
                    </button>
                    {coords && (
                      <span style={{ fontSize: '0.8rem', color: 'var(--text-muted)' }}>
                        Saved coords: {coords.latitude}, {coords.longitude}
                      </span>
                    )}
                    {geoMsg && (
                      <span style={{ fontSize: '0.8rem', color: geoMsg.type === 'success' ? 'var(--success)' : 'var(--warning)' }}>
                        {geoMsg.text}
                      </span>
                    )}
                  </div>

                  <div>
                    <div className="field-label">Favorite Dishes (Official Dataset Catalog)</div>
                    <FoodPreferencePicker
                      selected={foodPreferences}
                      onChange={setFoodPreferences}
                      diet={diet}
                      excludeAllergens={allergens}
                      compact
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
      </div>
    </div>
  );
}
