import React, { useEffect, useState } from 'react';
import { Link, Navigate, useNavigate, useParams } from 'react-router-dom';
import { FoodPreferencePicker } from '../components/FoodPreferencePicker';
import { GenieLogoIcon } from '../components/Icons';
import { useApp } from '../context/AppContext';
import {
  DIET_OPTIONS,
  EGG_ALLERGY_CHIP_BLOCKED_MSG,
  EGG_ALLERGY_DIET_DISABLED_MSG,
  EGG_ALLERGY_EXISTING_CONFLICT_MSG,
  findOfficialCity,
  getOnboardingPathForUser,
  hasEggAllergy,
  hasEggDietAllergyConflict,
  OFFICIAL_ALLERGEN_OPTIONS,
  OFFICIAL_CITIES,
  validateCityAddressConsistency,
} from '../utils/authRedirect';

const STEPS = [
  { id: 1, key: 'personal', label: 'Personal Details', path: '/onboarding/personal' },
  { id: 2, key: 'preferences', label: 'Food Preferences', path: '/onboarding/preferences' },
  { id: 3, key: 'location', label: 'Location', path: '/onboarding/location' },
];

export function OnboardingPage() {
  const { step } = useParams();
  const navigate = useNavigate();
  const { authUser, authInitialized, authLoading, updateProfile } = useApp();

  const [fullName, setFullName] = useState('');
  const [diet, setDiet] = useState('veg');
  const [allergens, setAllergens] = useState([]);
  const [foodPreferences, setFoodPreferences] = useState([]);
  const [cityMode, setCityMode] = useState('official'); // 'official' | 'custom'
  const [selectedOfficialCity, setSelectedOfficialCity] = useState('');
  const [customCity, setCustomCity] = useState('');
  const [deliveryAddress, setDeliveryAddress] = useState('');
  const [coords, setCoords] = useState(null);
  const [geoStatus, setGeoStatus] = useState(null); // { type: 'loading'|'success'|'error', text }
  const [errorMsg, setErrorMsg] = useState(null);
  const [locationConsistencyError, setLocationConsistencyError] = useState(null);
  const [dietConflictMsg, setDietConflictMsg] = useState(null);

  useEffect(() => {
    if (authUser) {
      setFullName(authUser.full_name || '');
      setDiet(authUser.diet || 'veg');
      setAllergens(Array.isArray(authUser.allergens) ? authUser.allergens : []);
      setFoodPreferences(Array.isArray(authUser.food_preferences) ? authUser.food_preferences : []);
      const savedCity = (authUser.city || '').trim();
      const matchedOfficial = findOfficialCity(savedCity);
      if (matchedOfficial) {
        setCityMode('official');
        setSelectedOfficialCity(matchedOfficial);
        setCustomCity('');
      } else if (savedCity) {
        setCityMode('custom');
        setSelectedOfficialCity('');
        setCustomCity(savedCity);
      } else {
        setCityMode('official');
        setSelectedOfficialCity('');
        setCustomCity('');
      }
      setDeliveryAddress(authUser.delivery_address || '');
      if (authUser.latitude != null && authUser.longitude != null) {
        setCoords({ latitude: authUser.latitude, longitude: authUser.longitude });
      }
    }
  }, [authUser]);

  if (!authInitialized) {
    return (
      <main className="auth-standalone-shell">
        <section className="auth-standalone-card wide">Loading your profile...</section>
      </main>
    );
  }

  if (!authUser) {
    return <Navigate to="/login" replace state={{ from: `/onboarding/${step || 'personal'}` }} />;
  }

  if (authUser.onboarding_completed) {
    return <Navigate to="/restaurants" replace />;
  }

  const activeStepObj = STEPS.find((s) => s.key === step);
  if (!activeStepObj) {
    return <Navigate to={getOnboardingPathForUser(authUser)} replace />;
  }

  const eggAllergySelected = hasEggAllergy(allergens);
  const hasConflict = hasEggDietAllergyConflict(diet, allergens);

  const handleSelectDiet = (nextDiet) => {
    if (nextDiet === 'eggetarian' && eggAllergySelected) {
      setDietConflictMsg(EGG_ALLERGY_DIET_DISABLED_MSG);
      return;
    }
    setDiet(nextDiet);
    setDietConflictMsg(null);
    setErrorMsg(null);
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

  const handleSavePersonal = async (e) => {
    e.preventDefault();
    if (authLoading) return;
    setErrorMsg(null);

    const cleanedName = fullName.trim();
    if (!cleanedName) {
      setErrorMsg('Please enter your name to personalize Twiggy Genie.');
      return;
    }
    if (hasConflict) {
      setErrorMsg(EGG_ALLERGY_EXISTING_CONFLICT_MSG);
      return;
    }

    const res = await updateProfile({
      fullName: cleanedName,
      diet,
      allergens,
      onboardingStep: 2,
    });
    if (res?.ok) {
      navigate('/onboarding/preferences');
    } else {
      setErrorMsg(res?.error || 'Could not save personal details.');
    }
  };

  const handleSavePreferences = async (skip = false) => {
    if (authLoading) return;
    setErrorMsg(null);
    const res = await updateProfile({
      ...(skip ? {} : { foodPreferences }),
      onboardingStep: 3,
    });
    if (res?.ok) {
      navigate('/onboarding/location');
    } else {
      setErrorMsg(res?.error || 'Could not save food preferences.');
    }
  };

  const handleEnableLocation = () => {
    setErrorMsg(null);
    if (typeof navigator === 'undefined' || !navigator.geolocation) {
      setGeoStatus({
        type: 'error',
        text: 'Device location is unavailable in this browser. Please enter your city and address manually below.',
      });
      return;
    }

    setGeoStatus({ type: 'loading', text: 'Requesting device location permission...' });
    navigator.geolocation.getCurrentPosition(
      (pos) => {
        const nextCoords = {
          latitude: Number(pos.coords.latitude.toFixed(6)),
          longitude: Number(pos.coords.longitude.toFixed(6)),
        };
        setCoords(nextCoords);
        setGeoStatus({
          type: 'success',
          text: `Location captured (${nextCoords.latitude}, ${nextCoords.longitude}). You can also add your city or address below.`,
        });
      },
      (err) => {
        if (err.code === 1) {
          setGeoStatus({
            type: 'error',
            text: 'Location permission was denied. Please enter your city and delivery address manually below.',
          });
        } else if (err.code === 2) {
          setGeoStatus({
            type: 'error',
            text: 'Location information is currently unavailable. Please enter your location manually below.',
          });
        } else if (err.code === 3) {
          setGeoStatus({
            type: 'error',
            text: 'Location request timed out. Please try again or enter your location manually below.',
          });
        } else {
          setGeoStatus({
            type: 'error',
            text: 'Could not retrieve device location. Please enter your location manually below.',
          });
        }
      },
      { enableHighAccuracy: false, timeout: 10000, maximumAge: 60000 }
    );
  };

  const handleCompleteLocation = async (e) => {
    e.preventDefault();
    if (authLoading) return;
    setErrorMsg(null);
    setLocationConsistencyError(null);

    const cleanedCustom = customCity.trim();
    const effectiveCity = cityMode === 'custom' ? cleanedCustom : selectedOfficialCity;
    const cleanedAddress = deliveryAddress.trim();

    if (cityMode === 'custom' && !cleanedCustom) {
      setLocationConsistencyError('Please enter your custom city name.');
      return;
    }

    if (!effectiveCity && !coords) {
      setLocationConsistencyError('Please enable device location or select your city.');
      return;
    }
    if (cleanedAddress && cleanedAddress.length < 5) {
      setLocationConsistencyError('Delivery address must be at least 5 characters if provided.');
      return;
    }

    const consistencyErr = validateCityAddressConsistency(effectiveCity, cleanedAddress);
    if (consistencyErr) {
      setLocationConsistencyError(consistencyErr);
      return;
    }

    const res = await updateProfile({
      city: effectiveCity || authUser.city || '',
      deliveryAddress: cleanedAddress || null,
      ...(coords ? { latitude: coords.latitude, longitude: coords.longitude } : {}),
      onboardingCompleted: true,
      onboardingStep: 4,
    });
    if (res?.ok) {
      navigate('/restaurants', { replace: true });
    } else {
      setLocationConsistencyError(res?.error || 'Could not save location and complete onboarding.');
    }
  };

  return (
    <main className="onboarding-shell" aria-label="Twiggy Genie onboarding">
      <section className="onboarding-card">
        <div className="onboarding-header">
          <Link to="/onboarding/personal" className="onboarding-brand" aria-label="Twiggy Genie">
            <GenieLogoIcon size={34} />
            <span>Twiggy Genie</span>
          </Link>

          <div className="onboarding-progress" role="progressbar" aria-valuenow={activeStepObj.id} aria-valuemin={1} aria-valuemax={3}>
            {STEPS.map((s) => (
              <div
                key={s.key}
                className={`onboarding-step-pill ${s.id === activeStepObj.id ? 'active' : s.id < activeStepObj.id ? 'done' : ''}`}
              >
                <span className="onboarding-step-num">{s.id < activeStepObj.id ? '✓' : s.id}</span>
                <span className="onboarding-step-label">{s.label}</span>
              </div>
            ))}
          </div>
        </div>

        {errorMsg && (
          <div className="alert error" role="alert" style={{ marginBottom: 16 }}>
            {errorMsg}
          </div>
        )}

        {activeStepObj.key === 'personal' && (
          <form onSubmit={handleSavePersonal} className="onboarding-body" noValidate>
            <div>
              <h1 className="onboarding-title">Tell us about yourself</h1>
              <p className="onboarding-subtitle">
                Your dietary preference and allergens are enforced strictly on all recommendations.
              </p>
            </div>

            <div>
              <label className="field-label" htmlFor="onb-name">
                Your Name
              </label>
              <input
                id="onb-name"
                type="text"
                maxLength={120}
                className="text-input"
                placeholder="e.g., Meera Krishnan"
                value={fullName}
                onChange={(e) => setFullName(e.target.value)}
                disabled={authLoading}
                required
              />
            </div>

            <div>
              <div className="field-label">Dietary Preference</div>
              <div className="diet-choice-grid" role="radiogroup" aria-label="Dietary Preference">
                {DIET_OPTIONS.map((opt) => {
                  const isDisabled = opt.id === 'eggetarian' && eggAllergySelected && diet !== 'eggetarian';
                  return (
                    <button
                      key={opt.id}
                      type="button"
                      role="radio"
                      aria-checked={diet === opt.id}
                      aria-disabled={isDisabled}
                      disabled={isDisabled}
                      className={`diet-choice-card ${diet === opt.id ? 'selected' : ''} ${isDisabled ? 'disabled' : ''}`.trim()}
                      onClick={() => handleSelectDiet(opt.id)}
                    >
                      <span className={`diet-choice-dot ${opt.id}`} aria-hidden="true" />
                      <span className="diet-choice-title">{opt.label}</span>
                      <span className="diet-choice-sub">{opt.subtitle}</span>
                      {isDisabled && (
                        <span className="diet-conflict-inline">
                          Incompatible with declared Egg allergy
                        </span>
                      )}
                    </button>
                  );
                })}
              </div>
              {eggAllergySelected && diet !== 'eggetarian' && (
                <div className="field-help-warning" role="status" style={{ marginTop: 8 }}>
                  {EGG_ALLERGY_DIET_DISABLED_MSG}
                </div>
              )}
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

            <div>
              <div className="field-label">Allergens to Avoid (optional)</div>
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

            <div className="onboarding-actions">
              <button
                type="submit"
                className="btn-primary onboarding-primary-btn"
                disabled={authLoading || hasConflict}
              >
                {authLoading ? 'Saving...' : 'Continue to Food Preferences'}
              </button>
            </div>
          </form>
        )}

        {activeStepObj.key === 'preferences' && (
          <div className="onboarding-body">
            <div>
              <h1 className="onboarding-title">Tell us what you like?</h1>
              <p className="onboarding-subtitle">
                Pick dishes from our official catalog to personalize recommendations. Serving variants
                are grouped automatically.
              </p>
            </div>

            <FoodPreferencePicker
              selected={foodPreferences}
              onChange={setFoodPreferences}
              diet={diet}
              excludeAllergens={allergens}
            />

            <div className="onboarding-actions sticky-footer">
              <button
                type="button"
                className="btn-secondary"
                disabled={authLoading}
                onClick={() => navigate('/onboarding/personal')}
              >
                ← Back
              </button>
              <div style={{ display: 'flex', gap: 10, flexWrap: 'wrap' }}>
                <button
                  type="button"
                  className="btn-secondary"
                  disabled={authLoading}
                  onClick={() => handleSavePreferences(true)}
                >
                  Skip for now
                </button>
                <button
                  type="button"
                  className="btn-primary onboarding-primary-btn"
                  disabled={authLoading}
                  onClick={() => handleSavePreferences(false)}
                >
                  {authLoading ? 'Saving...' : 'Done'}
                </button>
              </div>
            </div>
          </div>
        )}

        {activeStepObj.key === 'location' && (
          <form onSubmit={handleCompleteLocation} className="onboarding-body" noValidate>
            <div className="location-hero">
              <div className="location-pin-badge" aria-hidden="true">
                📍
              </div>
              <h1 className="onboarding-title">
                Set your location to start exploring restaurants near you
              </h1>
              <p className="onboarding-subtitle">
                Enable device location for distance-based delivery estimates, or enter your city and
                delivery address manually.
              </p>
            </div>

            <div className="location-action-box">
              <button
                type="button"
                className="btn-primary onboarding-primary-btn"
                style={{ width: '100%' }}
                disabled={geoStatus?.type === 'loading' || authLoading}
                onClick={handleEnableLocation}
              >
                {geoStatus?.type === 'loading'
                  ? 'Requesting Location...'
                  : 'Enable Device Location'}
              </button>
              {geoStatus && (
                <div
                  className={`alert ${geoStatus.type === 'success' ? 'success' : geoStatus.type === 'error' ? 'warning' : ''}`}
                  role="status"
                  style={{ marginTop: 10 }}
                >
                  {geoStatus.text}
                </div>
              )}
            </div>

            <div className="location-divider">
              <span>or Enter Your Location Manually</span>
            </div>

            <div>
              <label className="field-label" htmlFor="onb-city">
                City
              </label>
              <select
                id="onb-city"
                name="citySelect"
                className="text-input"
                value={cityMode === 'custom' ? '__other__' : selectedOfficialCity}
                onChange={(e) => {
                  const val = e.target.value;
                  setLocationConsistencyError(null);
                  setErrorMsg(null);
                  if (val === '__other__') {
                    setCityMode('custom');
                    setSelectedOfficialCity('');
                  } else {
                    setCityMode('official');
                    setSelectedOfficialCity(val);
                    setCustomCity('');
                  }
                }}
                disabled={authLoading}
              >
                <option value="">Select city</option>
                {OFFICIAL_CITIES.map((c) => (
                  <option key={c} value={c}>
                    {c}
                  </option>
                ))}
                <option value="__other__">Other city</option>
              </select>
            </div>

            {cityMode === 'custom' && (
              <div>
                <label className="field-label" htmlFor="onb-city-custom">
                  Custom City
                </label>
                <input
                  id="onb-city-custom"
                  name="customCity"
                  type="text"
                  maxLength={100}
                  className="text-input"
                  placeholder="Enter your city name"
                  value={customCity}
                  onChange={(e) => {
                    setCustomCity(e.target.value);
                    if (locationConsistencyError) setLocationConsistencyError(null);
                    if (errorMsg) setErrorMsg(null);
                  }}
                  disabled={authLoading}
                />
              </div>
            )}

            <div>
              <label className="field-label" htmlFor="onb-address">
                Delivery Address / Locality (optional)
              </label>
              <input
                id="onb-address"
                name="deliveryAddress"
                type="text"
                maxLength={300}
                className="text-input"
                placeholder="e.g., 42 MG Road, Indiranagar, Bengaluru"
                value={deliveryAddress}
                onChange={(e) => {
                  setDeliveryAddress(e.target.value);
                  if (locationConsistencyError) setLocationConsistencyError(null);
                  if (errorMsg) setErrorMsg(null);
                }}
                disabled={authLoading}
              />
              {locationConsistencyError && (
                <div className="field-error-text" role="alert" style={{ marginTop: 6 }}>
                  {locationConsistencyError}
                </div>
              )}
            </div>

            <div className="onboarding-actions">
              <button
                type="button"
                className="btn-secondary"
                disabled={authLoading}
                onClick={() => navigate('/onboarding/preferences')}
              >
                ← Back
              </button>
              <button
                type="submit"
                className="btn-primary onboarding-primary-btn"
                disabled={authLoading}
              >
                {authLoading ? 'Finishing...' : 'Finish & Explore Food'}
              </button>
            </div>
          </form>
        )}
      </section>
    </main>
  );
}
