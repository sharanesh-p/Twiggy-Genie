import React, { useEffect, useState } from 'react';
import { Link, useLocation } from 'react-router-dom';
import { FoodPreferencePicker } from '../components/FoodPreferencePicker';
import { getUserInitials } from '../components/ProfileAvatarControl';
import { useApp } from '../context/AppContext';
import {
  EGG_ALLERGY_CHIP_BLOCKED_MSG,
  EGG_ALLERGY_DIET_DISABLED_MSG,
  EGG_ALLERGY_EXISTING_CONFLICT_MSG,
  getOnboardingPathForUser,
  hasEggAllergy,
  hasEggDietAllergyConflict,
  OFFICIAL_ALLERGEN_OPTIONS,
  validateCityAddressConsistency,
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
    orders,
    logout,
    updateProfile,
  } = useApp();

  const [isEditing, setIsEditing] = useState(false);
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
  const [dietConflictMsg, setDietConflictMsg] = useState(null);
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
      setIsEditing(false);
    }
  }, [authUser]);

  const eggAllergySelected = hasEggAllergy(allergens);
  const hasConflict = hasEggDietAllergyConflict(diet, allergens);

  const handleDietChange = (nextDiet) => {
    if (nextDiet === 'eggetarian' && eggAllergySelected) {
      setDietConflictMsg(EGG_ALLERGY_DIET_DISABLED_MSG);
      return;
    }
    setDiet(nextDiet);
    setDietConflictMsg(null);
    setLocalError(null);
  };

  const toggleAllergen = (id) => {
    const isRemoving = allergens.includes(id);
    if (!isRemoving && id === 'egg' && diet === 'eggetarian') {
      setDietConflictMsg(EGG_ALLERGY_CHIP_BLOCKED_MSG);
      return;
    }
    const next = isRemoving
      ? allergens.filter((item) => item !== id)
      : [...allergens, id];
    setAllergens(next);
    if (!hasEggDietAllergyConflict(diet, next)) {
      setDietConflictMsg(null);
    }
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
    if (hasConflict) {
      setLocalError(EGG_ALLERGY_EXISTING_CONFLICT_MSG);
      return;
    }
    if (deliveryAddress.trim() && deliveryAddress.trim().length < 5) {
      setLocalError('Delivery address must be at least 5 characters if provided.');
      return;
    }
    const cityAddrErr = validateCityAddressConsistency(city, deliveryAddress);
    if (cityAddrErr) {
      setLocalError(cityAddrErr);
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
      setIsEditing(false);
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

  const initials = getUserInitials(authUser);

  return (
    <div className="page-scroll">
      <div className="page-container profile-page-container">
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

        {/* A. User Information Card */}
        <section className="card profile-hero-card" aria-label="User information">
          <div className="profile-hero-row">
            <div className="profile-hero-identity">
              <div className="profile-hero-avatar" aria-hidden="true">
                {initials}
              </div>
              <div style={{ minWidth: 0 }}>
                <h1 className="profile-hero-name">
                  {authUser.full_name || authUser.email || 'Twiggy Genie Customer'}
                </h1>
                {authUser.email && (
                  <div className="profile-hero-email">{authUser.email}</div>
                )}
                <div className="profile-hero-meta">
                  <span>ID: <code>{authUser.user_id}</code></span>
                  <span className="avail-badge open" style={{ textTransform: 'uppercase' }}>
                    {authUser.diet}
                  </span>
                </div>
              </div>
            </div>

            <button
              type="button"
              className={isEditing ? 'btn-secondary' : 'btn-primary'}
              onClick={() => {
                setSaveSuccess(null);
                setLocalError(null);
                setIsEditing((prev) => !prev);
              }}
            >
              {isEditing ? 'Cancel Edit' : 'Edit Profile'}
            </button>
          </div>
        </section>

        {/* B. Your Preferences */}
        <section className="card profile-section-card" aria-label="Your Preferences">
          <div className="profile-section-header">
            <h2 className="profile-section-title">Your Preferences</h2>
            {!isEditing && (
              <button
                type="button"
                className="auth-link profile-inline-action"
                onClick={() => setIsEditing(true)}
              >
                Manage
              </button>
            )}
          </div>

          {!isEditing ? (
            <div className="profile-detail-list">
              <div className="profile-detail-row">
                <span className="profile-detail-label">Dietary Preference</span>
                <span className="profile-detail-value" style={{ textTransform: 'capitalize' }}>
                  {authUser.diet}
                </span>
              </div>
              <div className="profile-detail-row">
                <span className="profile-detail-label">Allergen Exclusions</span>
                <span className="profile-detail-value">
                  {authUser.allergens?.length ? authUser.allergens.join(', ') : 'None'}
                </span>
              </div>
              <div className="profile-detail-row">
                <span className="profile-detail-label">Favorite Dishes</span>
                <span className="profile-detail-value">
                  {authUser.food_preferences?.length
                    ? authUser.food_preferences.join(', ')
                    : 'Not selected yet'}
                </span>
              </div>
              <div className="profile-detail-row">
                <span className="profile-detail-label">Default Budget</span>
                <span className="profile-detail-value">
                  {authUser.default_budget != null
                    ? formatINR(authUser.default_budget)
                    : 'Not set'}
                </span>
              </div>
            </div>
          ) : (
            <form onSubmit={handleProfileSave} noValidate>
              <div style={{ display: 'grid', gap: 14 }}>
                <div className="form-row-2col">
                  <div>
                    <label className="field-label" htmlFor="prof-name">
                      Full Name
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
                      onChange={(e) => handleDietChange(e.target.value)}
                      disabled={authLoading}
                    >
                      <option value="veg">Veg</option>
                      <option value="nonveg">Non-Veg</option>
                      <option value="jain">Jain</option>
                      <option
                        value="eggetarian"
                        disabled={eggAllergySelected && diet !== 'eggetarian'}
                      >
                        Eggetarian{eggAllergySelected && diet !== 'eggetarian' ? ' (incompatible with Egg allergy)' : ''}
                      </option>
                    </select>
                    {eggAllergySelected && diet !== 'eggetarian' && (
                      <div className="field-help-warning" style={{ marginTop: 6 }}>
                        {EGG_ALLERGY_DIET_DISABLED_MSG}
                      </div>
                    )}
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
                  {hasConflict && (
                    <div className="alert error" role="alert" style={{ marginTop: 10 }}>
                      {EGG_ALLERGY_EXISTING_CONFLICT_MSG}
                    </div>
                  )}
                  {dietConflictMsg && !hasConflict && (
                    <div className="alert warning" role="alert" style={{ marginTop: 10 }}>
                      {dietConflictMsg}
                    </div>
                  )}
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
                    <span
                      style={{
                        fontSize: '0.8rem',
                        color: geoMsg.type === 'success' ? 'var(--success)' : 'var(--warning)',
                      }}
                    >
                      {geoMsg.text}
                    </span>
                  )}
                </div>

                <div>
                  <div className="field-label">Favorite Dishes (Official 46-Dish Catalog)</div>
                  <FoodPreferencePicker
                    selected={foodPreferences}
                    onChange={setFoodPreferences}
                    diet={diet}
                    excludeAllergens={allergens}
                    compact
                  />
                </div>

                <div style={{ display: 'flex', gap: 10, flexWrap: 'wrap' }}>
                  <button type="submit" className="btn-primary" disabled={authLoading}>
                    {authLoading ? 'Saving...' : 'Save Profile'}
                  </button>
                  <button
                    type="button"
                    className="btn-secondary"
                    disabled={authLoading}
                    onClick={() => setIsEditing(false)}
                  >
                    Cancel
                  </button>
                </div>
              </div>
            </form>
          )}
        </section>

        {/* C. Food Ordering */}
        <section className="card profile-section-card" aria-label="Food Ordering">
          <div className="profile-section-header">
            <h2 className="profile-section-title">Food Ordering</h2>
          </div>
          <div className="profile-link-list">
            <Link to="/orders" className="profile-link-row">
              <div>
                <div className="profile-link-title">My Orders</div>
                <div className="profile-link-sub">
                  {orders.length > 0
                    ? `${orders.length} order${orders.length === 1 ? '' : 's'} placed — track live status & history`
                    : 'View past orders and track delivery status'}
                </div>
              </div>
              <span className="profile-link-chevron" aria-hidden="true">→</span>
            </Link>

            <div className="profile-link-row static">
              <div>
                <div className="profile-link-title">Saved Delivery Address</div>
                <div className="profile-link-sub">
                  {authUser.delivery_address || 'No address saved'}
                  {authUser.city ? ` · ${authUser.city}` : ''}
                </div>
              </div>
              <button
                type="button"
                className="btn-secondary"
                onClick={() => setIsEditing(true)}
              >
                Edit Address
              </button>
            </div>
          </div>
        </section>

        {/* D. Account */}
        <section className="card profile-section-card" aria-label="Account">
          <div className="profile-section-header">
            <h2 className="profile-section-title">Account</h2>
          </div>
          <div className="profile-detail-list">
            <div className="profile-detail-row">
              <span className="profile-detail-label">Member Since</span>
              <span className="profile-detail-value">{formatDateTime(authUser.created_at)}</span>
            </div>
            <div className="profile-detail-row">
              <span className="profile-detail-label">Last Updated</span>
              <span className="profile-detail-value">{formatDateTime(authUser.updated_at)}</span>
            </div>
            {!authUser.onboarding_completed && (
              <div className="profile-detail-row">
                <span className="profile-detail-label">Onboarding</span>
                <Link
                  to={getOnboardingPathForUser(authUser)}
                  className="auth-link"
                >
                  Resume Onboarding →
                </Link>
              </div>
            )}
            <div className="profile-account-footer">
              <button
                type="button"
                className="btn-secondary profile-signout-btn"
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
        </section>
      </div>
    </div>
  );
}
