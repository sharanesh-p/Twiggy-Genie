import React, { useCallback, useEffect, useRef, useState } from 'react';
import { Link, useLocation, useNavigate } from 'react-router-dom';
import { FoodImage } from '../components/FoodImage';
import { FoodResultCard } from '../components/FoodResultCard';
import { MenuItemCard } from '../components/MenuItemCard';
import { RestaurantCard } from '../components/RestaurantCard';
import { useApp } from '../context/AppContext';
import { api } from '../services/api';
import { getOnboardingPathForUser } from '../utils/authRedirect';
import { groupMenuItemsByFamily } from '../utils/menuGrouping';

function mapFoodMatchToCardItem(match) {
  const rest = match.restaurant || {};
  const item = match.item || {};
  return {
    restaurant_id: rest.id,
    restaurant_name: rest.name,
    restaurant_is_open: rest.is_open,
    restaurant_is_available: rest.is_available,
    restaurant_rating: rest.rating,
    restaurant_delivery_time: rest.delivery_time ?? rest.estimated_eta_minutes ?? null,
    restaurant_location: rest.location || rest.city || '',
    menu_item_id: item.id,
    name: item.name,
    description: item.description,
    category: item.category,
    price: item.price,
    is_vegetarian: item.is_vegetarian,
    veg_type: item.veg_type,
    is_available: item.is_available,
    image_url: item.image_url || null,
  };
}

export function RestaurantsPage() {
  const navigate = useNavigate();
  const location = useLocation();
  const { authUser, addItemDirectly, sendMessage, cartError, setCartError } = useApp();

  const [recommendations, setRecommendations] = useState(null);
  const [recLoading, setRecLoading] = useState(false);

  const [restaurants, setRestaurants] = useState([]);
  const [dishResults, setDishResults] = useState([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(null);
  const [dishError, setDishError] = useState(null);
  const [hasActiveDishQuery, setHasActiveDishQuery] = useState(false);

  const [search, setSearch] = useState('');
  const [cuisine, setCuisine] = useState('');
  const [city, setCity] = useState('');
  const [vegOnly, setVegOnly] = useState(false);
  const [openOnly, setOpenOnly] = useState(false);
  const [minPrice, setMinPrice] = useState('');
  const [maxPrice, setMaxPrice] = useState('');
  const [minRating, setMinRating] = useState('');
  const [maxEta, setMaxEta] = useState('');

  // Dedicated restaurant menu view state
  const [selectedRestaurant, setSelectedRestaurant] = useState(null);
  const [menuItems, setMenuItems] = useState([]);
  const [menuLoading, setMenuLoading] = useState(false);
  const [menuError, setMenuError] = useState(null);
  const [menuVegType, setMenuVegType] = useState('');
  const [menuJainOnly, setMenuJainOnly] = useState(false);
  const [menuMaxPrice, setMenuMaxPrice] = useState('');
  const [menuMaxSpice, setMenuMaxSpice] = useState('');
  const [menuAvailableOnly, setMenuAvailableOnly] = useState(false);
  const [addingItemId, setAddingItemId] = useState(null);
  const [addFeedback, setAddFeedback] = useState(null);

  const searchRequestIdRef = useRef(0);
  const menuRequestIdRef = useRef(0);

  const runSearch = useCallback(async (filters = {}) => {
    const reqId = ++searchRequestIdRef.current;
    const trimmedQuery = (filters.search || '').trim();

    // Clear stale results, menus, and errors immediately on new search
    setSelectedRestaurant(null);
    setMenuItems([]);
    setMenuError(null);
    setAddFeedback(null);
    setCartError(null);
    setRestaurants([]);
    setDishResults([]);
    setError(null);
    setDishError(null);
    setLoading(true);
    setHasActiveDishQuery(Boolean(trimmedQuery));

    const hasUserCoords = authUser?.latitude != null && authUser?.longitude != null;
    const commonParams = {
      cuisine: (filters.cuisine || '').trim(),
      city: (filters.city || '').trim(),
      isVegetarian: filters.isVegetarian ?? null,
      isOpen: filters.isOpen ? true : null,
      minPrice:
        filters.minPrice !== '' && filters.minPrice != null ? Number(filters.minPrice) : null,
      maxPrice:
        filters.maxPrice !== '' && filters.maxPrice != null ? Number(filters.maxPrice) : null,
      minRating:
        filters.minRating !== '' && filters.minRating != null ? Number(filters.minRating) : null,
      maxEta: filters.maxEta !== '' && filters.maxEta != null ? Number(filters.maxEta) : null,
      originLat: hasUserCoords ? authUser.latitude : null,
      originLng: hasUserCoords ? authUser.longitude : null,
    };

    try {
      if (!trimmedQuery) {
        const restData = await api.listRestaurants(commonParams);
        if (searchRequestIdRef.current !== reqId) return;
        setRestaurants(Array.isArray(restData) ? restData : []);
      } else {
        const [restOutcome, dishOutcome] = await Promise.allSettled([
          api.listRestaurants({ ...commonParams, search: trimmedQuery }),
          api.searchFoodItems({ ...commonParams, query: trimmedQuery }),
        ]);
        if (searchRequestIdRef.current !== reqId) return;

        if (restOutcome.status === 'fulfilled') {
          setRestaurants(Array.isArray(restOutcome.value) ? restOutcome.value : []);
        } else {
          setError(
            restOutcome.reason instanceof Error
              ? restOutcome.reason.message
              : 'Unable to load restaurants.'
          );
        }

        if (dishOutcome.status === 'fulfilled') {
          const rawMatches = dishOutcome.value?.results;
          setDishResults(Array.isArray(rawMatches) ? rawMatches : []);
        } else {
          setDishError(
            dishOutcome.reason instanceof Error
              ? dishOutcome.reason.message
              : 'Unable to search dishes.'
          );
        }
      }
    } catch (err) {
      if (searchRequestIdRef.current !== reqId) return;
      setError(err instanceof Error ? err.message : 'Unable to load restaurants.');
    } finally {
      if (searchRequestIdRef.current === reqId) {
        setLoading(false);
      }
    }
  }, [authUser?.latitude, authUser?.longitude, setCartError]);

  useEffect(() => {
    runSearch({});
  }, [runSearch]);

  useEffect(() => {
    if (!authUser) {
      setRecommendations(null);
      setRecLoading(false);
      return;
    }
    let cancelled = false;
    setRecLoading(true);
    api
      .getRecommendations({ limitDishes: 8, limitRestaurants: 6 })
      .then((data) => {
        if (!cancelled) setRecommendations(data);
      })
      .catch(() => {
        if (!cancelled) setRecommendations(null);
      })
      .finally(() => {
        if (!cancelled) setRecLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [
    authUser,
    authUser?.user_id,
    authUser?.diet,
    authUser?.city,
    authUser?.onboarding_completed,
    (authUser?.allergens || []).join(','), // eslint-disable-line react-hooks/exhaustive-deps
    (authUser?.food_preferences || []).join(','), // eslint-disable-line react-hooks/exhaustive-deps
  ]);

  const loadSelectedMenu = useCallback(async (restaurantId, overrides = {}) => {
    const reqId = ++menuRequestIdRef.current;
    setMenuLoading(true);
    setMenuError(null);
    setAddFeedback(null);
    setCartError(null);

    const effVegType = overrides.vegType !== undefined ? overrides.vegType : menuVegType;
    const effJain = overrides.jainOnly !== undefined ? overrides.jainOnly : menuJainOnly;
    const effMaxPrice = overrides.maxPrice !== undefined ? overrides.maxPrice : menuMaxPrice;
    const effMaxSpice = overrides.maxSpice !== undefined ? overrides.maxSpice : menuMaxSpice;
    const effAvail = overrides.availableOnly !== undefined ? overrides.availableOnly : menuAvailableOnly;

    try {
      const items = await api.getRestaurantMenu(restaurantId, {
        vegType: effVegType || '',
        jainFriendly: effJain ? true : null,
        maxPrice: effMaxPrice !== '' ? Number(effMaxPrice) : null,
        maxSpiceLevel: effMaxSpice !== '' ? Number(effMaxSpice) : null,
        isAvailable: effAvail ? true : null,
      });
      if (menuRequestIdRef.current !== reqId) return;
      setMenuItems(Array.isArray(items) ? items : []);
    } catch (err) {
      if (menuRequestIdRef.current !== reqId) return;
      setMenuError(err instanceof Error ? err.message : 'Failed to load restaurant menu.');
      setMenuItems([]);
    } finally {
      if (menuRequestIdRef.current === reqId) {
        setMenuLoading(false);
      }
    }
  }, [menuAvailableOnly, menuJainOnly, menuMaxPrice, menuMaxSpice, menuVegType, setCartError]);

  const openDedicatedMenu = useCallback(
    async (restaurant) => {
      const restId = restaurant.id ?? restaurant.restaurant_id;
      if (!restId) return;
      setSelectedRestaurant(restaurant);
      setMenuVegType('');
      setMenuJainOnly(false);
      setMenuMaxPrice('');
      setMenuMaxSpice('');
      setMenuAvailableOnly(false);
      await loadSelectedMenu(restId, {
        vegType: '',
        jainOnly: false,
        maxPrice: '',
        maxSpice: '',
        availableOnly: false,
      });
    },
    [loadSelectedMenu]
  );

  const handleOpenMenuById = useCallback(
    async (restaurantId) => {
      const known =
        restaurants.find((r) => (r.id ?? r.restaurant_id) === restaurantId) ||
        dishResults.find((m) => m.restaurant?.id === restaurantId)?.restaurant;
      if (known) {
        await openDedicatedMenu(known);
        return;
      }
      try {
        const detail = await api.getRestaurantDetails(restaurantId);
        await openDedicatedMenu(detail);
      } catch (err) {
        setError(err instanceof Error ? err.message : 'Unable to open restaurant menu.');
      }
    },
    [dishResults, openDedicatedMenu, restaurants]
  );

  const handleFilterSubmit = (e) => {
    e.preventDefault();
    runSearch({
      search,
      cuisine,
      city,
      isVegetarian: vegOnly ? true : null,
      isOpen: openOnly,
      minPrice,
      maxPrice,
      minRating,
      maxEta,
    });
  };

  const handleReset = () => {
    setSearch('');
    setCuisine('');
    setCity('');
    setVegOnly(false);
    setOpenOnly(false);
    setMinPrice('');
    setMaxPrice('');
    setMinRating('');
    setMaxEta('');
    setSelectedRestaurant(null);
    setMenuItems([]);
    setMenuError(null);
    setAddFeedback(null);
    setCartError(null);
    runSearch({});
  };

  const handleAskForMenu = async (restaurant) => {
    navigate('/chat');
    await sendMessage(`Show me the menu of ${restaurant.name}`);
  };

  const handleDirectAdd = async (menuItemId, quantity = 1) => {
    setAddingItemId(menuItemId);
    setAddFeedback(null);
    const res = await addItemDirectly(menuItemId, quantity);
    setAddingItemId(null);
    if (res?.ok) {
      setAddFeedback({ type: 'success', text: 'Added item to cart.' });
    } else if (res?.error) {
      setAddFeedback({
        type: 'error',
        text: res.error,
        needsAuth: res.status === 401,
      });
    }
    return res;
  };

  const handleAskGenieAdd = async (item, restaurantName) => {
    navigate('/chat');
    await sendMessage(`Add 1 ${item.name} from ${restaurantName} to my cart`);
  };

  const hasAnyFilter = Boolean(
    search || cuisine || city || minPrice || maxPrice || minRating || maxEta || vegOnly || openOnly
  );
  const selectedRestOpen =
    selectedRestaurant &&
    selectedRestaurant.is_open !== false &&
    selectedRestaurant.is_available !== false;
  const bothEmpty =
    !loading && !error && !dishError && restaurants.length === 0 && dishResults.length === 0;

  // Dedicated Restaurant Menu View (replaces discovery grid at top of page)
  if (selectedRestaurant) {
    const selectedId = selectedRestaurant.id ?? selectedRestaurant.restaurant_id;
    return (
      <div className="page-scroll">
        <div className="page-container">
          <div style={{ marginBottom: 14 }}>
            <button
              type="button"
              className="btn-secondary"
              onClick={() => {
                menuRequestIdRef.current += 1;
                setSelectedRestaurant(null);
                setMenuItems([]);
                setMenuError(null);
                setAddFeedback(null);
              }}
            >
              ← Back to Restaurants
            </button>
          </div>

          <section aria-label="Selected restaurant menu">
            <div className="card restaurant-detail-hero" style={{ marginBottom: 16 }}>
              <div className="restaurant-detail-photo-wrap">
                <FoodImage
                  src={selectedRestaurant.image_url}
                  alt={selectedRestaurant.name}
                  variant="restaurant"
                  className="restaurant-detail-photo"
                />
              </div>
              <div className="card-body">
                <div
                  style={{
                    display: 'flex',
                    justifyContent: 'space-between',
                    alignItems: 'flex-start',
                    flexWrap: 'wrap',
                    gap: 10,
                  }}
                >
                  <div>
                    <h1 className="page-title" style={{ marginBottom: 4 }}>
                      {selectedRestaurant.name}
                    </h1>
                    <p className="page-subtitle" style={{ margin: 0 }}>
                      {selectedRestaurant.cuisine_type || selectedRestaurant.cuisine} ·{' '}
                      {selectedRestaurant.city || selectedRestaurant.location}
                      {selectedRestaurant.rating != null
                        ? ` · ★ ${Number(selectedRestaurant.rating).toFixed(1)}`
                        : ''}
                    </p>
                  </div>
                  <span className={`avail-badge ${selectedRestOpen ? 'open' : 'closed'}`}>
                    {selectedRestOpen ? 'Open' : 'Unavailable'}
                  </span>
                </div>
                {selectedRestaurant.description && (
                  <p style={{ margin: '8px 0 0', color: 'var(--text-secondary)', fontSize: '0.88rem' }}>
                    {selectedRestaurant.description}
                  </p>
                )}
              </div>
            </div>

            <form
              className="filter-bar"
              onSubmit={(e) => {
                e.preventDefault();
                loadSelectedMenu(selectedId);
              }}
            >
              <select
                id="menu-veg-type"
                name="menuVegType"
                aria-label="Filter menu by dietary type"
                className="text-input"
                style={{ maxWidth: 160 }}
                value={menuVegType}
                onChange={(e) => {
                  const val = e.target.value;
                  setMenuVegType(val);
                  loadSelectedMenu(selectedId, { vegType: val });
                }}
              >
                <option value="">All Dietary Types</option>
                <option value="veg">Veg Only</option>
                <option value="egg">Eggetarian</option>
                <option value="nonveg">Non-Veg</option>
              </select>
              <label htmlFor="menu-jain-only" style={{ display: 'inline-flex', alignItems: 'center', gap: 6, fontSize: '0.84rem' }}>
                <input
                  id="menu-jain-only"
                  name="menuJainOnly"
                  type="checkbox"
                  checked={menuJainOnly}
                  onChange={(e) => {
                    const checked = e.target.checked;
                    setMenuJainOnly(checked);
                    loadSelectedMenu(selectedId, { jainOnly: checked });
                  }}
                />
                Jain-friendly
              </label>
              <label htmlFor="menu-available-only" style={{ display: 'inline-flex', alignItems: 'center', gap: 6, fontSize: '0.84rem' }}>
                <input
                  id="menu-available-only"
                  name="menuAvailableOnly"
                  type="checkbox"
                  checked={menuAvailableOnly}
                  onChange={(e) => {
                    const checked = e.target.checked;
                    setMenuAvailableOnly(checked);
                    loadSelectedMenu(selectedId, { availableOnly: checked });
                  }}
                />
                Available only
              </label>
              <input
                id="menu-max-price"
                name="menuMaxPrice"
                type="number"
                min="0"
                className="text-input"
                style={{ maxWidth: 120 }}
                placeholder="Max ₹"
                aria-label="Menu maximum price"
                value={menuMaxPrice}
                onChange={(e) => setMenuMaxPrice(e.target.value)}
              />
              <input
                id="menu-max-spice"
                name="menuMaxSpice"
                type="number"
                min="0"
                max="5"
                className="text-input"
                style={{ maxWidth: 125 }}
                placeholder="Spice 0–5"
                aria-label="Menu maximum spice level"
                value={menuMaxSpice}
                onChange={(e) => setMenuMaxSpice(e.target.value)}
              />
              <button type="submit" className="btn-primary">
                Apply
              </button>
              {(menuVegType || menuJainOnly || menuAvailableOnly || menuMaxPrice || menuMaxSpice) && (
                <button
                  type="button"
                  className="btn-secondary"
                  onClick={() => {
                    setMenuVegType('');
                    setMenuJainOnly(false);
                    setMenuMaxPrice('');
                    setMenuMaxSpice('');
                    setMenuAvailableOnly(false);
                    loadSelectedMenu(selectedId, {
                      vegType: '',
                      jainOnly: false,
                      maxPrice: '',
                      maxSpice: '',
                      availableOnly: false,
                    });
                  }}
                >
                  Reset Filters
                </button>
              )}
            </form>

            {(menuError || addFeedback || cartError) && (
              <div
                className={`alert ${addFeedback?.type === 'success' ? 'success' : 'error'}`}
                role="alert"
                style={{ marginBottom: 14, alignItems: 'center', flexWrap: 'wrap' }}
              >
                <span>{menuError || addFeedback?.text || cartError}</span>
                {addFeedback?.needsAuth && (
                  <Link
                    to="/login"
                    state={{ from: location }}
                    className="btn-primary"
                    style={{ textDecoration: 'none', padding: '6px 12px', fontSize: '0.8rem' }}
                  >
                    Sign In
                  </Link>
                )}
              </div>
            )}

            {menuLoading ? (
              <div className="card card-body">Loading menu items...</div>
            ) : menuItems.length === 0 ? (
              <div className="empty-state">
                <h2>No matching menu items</h2>
                <p style={{ margin: '6px 0 0' }}>Try adjusting your menu filters.</p>
              </div>
            ) : (
              <>
                <h2 className="sr-only">Menu Items</h2>
                <div className="grid-cards">
                  {groupMenuItemsByFamily(menuItems).map((group) => (
                    <MenuItemCard
                      key={group.key}
                      familyGroup={group}
                      restaurantName={selectedRestaurant.name}
                      disabled={!selectedRestOpen}
                      addingItemId={addingItemId}
                      onDirectAdd={(id) => handleDirectAdd(id, 1)}
                      onAskGenieAdd={handleAskGenieAdd}
                    />
                  ))}
                </div>
              </>
            )}
          </section>
        </div>
      </div>
    );
  }

  return (
    <div className="page-scroll">
      <div className="page-container">
        <div className="page-header">
          <div>
            <h1 className="page-title">
              {authUser?.full_name ? `For You, ${authUser.full_name.split(' ')[0]}` : 'Discover Restaurants'}
            </h1>
            <p className="page-subtitle">
              {authUser
                ? 'Personalized discovery respecting your saved dietary and allergen preferences'
                : 'Search restaurants and individual dishes from the Twiggy catalog'}
            </p>
          </div>
          {authUser && !authUser.onboarding_completed && (
            <Link
              to={getOnboardingPathForUser(authUser)}
              className="btn-primary"
              style={{ textDecoration: 'none' }}
            >
              Finish Personalization
            </Link>
          )}
        </div>

        {authUser && !hasAnyFilter && recommendations && (
          <section className="personalized-section" aria-label="Personalized recommendations">
            <div className="personalized-header">
              <div>
                <h2 className="page-title" style={{ fontSize: '1.15rem', margin: 0 }}>
                  Picked For Your Taste
                </h2>
                <div className="personalized-constraints">
                  <span className="avail-badge open" style={{ textTransform: 'uppercase' }}>
                    {recommendations.diet}
                  </span>
                  {recommendations.excluded_allergens?.length > 0 && (
                    <span className="constraint-pill">
                      Avoiding: {recommendations.excluded_allergens.join(', ')}
                    </span>
                  )}
                  {recommendations.city && (
                    <span className="constraint-pill">Near {recommendations.city}</span>
                  )}
                  {recommendations.has_coordinates && (
                    <span className="constraint-pill">Distance-ranked</span>
                  )}
                </div>
              </div>
              <Link to="/account" className="auth-link" style={{ fontSize: '0.84rem' }}>
                Edit Preferences
              </Link>
            </div>

            {recLoading ? (
              <div className="card card-body">Loading personalized picks...</div>
            ) : (
              <>
                {recommendations.recommended_dishes?.length > 0 && (
                  <div className="grid-cards" style={{ marginBottom: 16 }}>
                    {recommendations.recommended_dishes.slice(0, 3).map((rec) => {
                      const cardItem = mapFoodMatchToCardItem(rec);
                      return (
                        <FoodResultCard
                          key={`rec-dish-${cardItem.restaurant_id}-${cardItem.menu_item_id}`}
                          item={cardItem}
                          onDirectAdd={handleDirectAdd}
                          onOpenRestaurantMenu={handleOpenMenuById}
                        />
                      );
                    })}
                  </div>
                )}

                {recommendations.recommended_restaurants?.length > 0 && (
                  <div className="grid-cards">
                    {recommendations.recommended_restaurants.slice(0, 3).map((rec) => (
                      <RestaurantCard
                        key={`rec-rest-${rec.restaurant.id}`}
                        restaurant={rec.restaurant}
                        badge={
                          rec.preference_match_count > 0
                            ? `${rec.preference_match_count} taste match${rec.preference_match_count === 1 ? '' : 'es'}`
                            : rec.matches_city
                              ? 'Near you'
                              : null
                        }
                        onViewMenu={(r) => openDedicatedMenu(r)}
                        onAskForMenu={(r) => handleAskForMenu(r)}
                      />
                    ))}
                  </div>
                )}
              </>
            )}
          </section>
        )}

        <form className="filter-bar" onSubmit={handleFilterSubmit}>
          <input
            id="restaurant-search-input"
            name="search"
            type="text"
            maxLength={150}
            className="text-input"
            style={{ maxWidth: 250 }}
            placeholder="Search restaurants or dishes..."
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            aria-label="Search restaurants or dishes"
          />
          <input
            id="restaurant-cuisine-input"
            name="cuisine"
            type="text"
            className="text-input"
            style={{ maxWidth: 185 }}
            placeholder="Cuisine (e.g. Indian)"
            value={cuisine}
            onChange={(e) => setCuisine(e.target.value)}
            aria-label="Filter by cuisine"
          />
          <input
            id="restaurant-city-input"
            name="city"
            type="text"
            className="text-input"
            style={{ maxWidth: 165 }}
            placeholder="City (e.g. Bengaluru)"
            value={city}
            onChange={(e) => setCity(e.target.value)}
            aria-label="Filter by city"
          />
          <label htmlFor="restaurant-veg-only" style={{ display: 'inline-flex', alignItems: 'center', gap: 6, fontSize: '0.84rem' }}>
            <input
              id="restaurant-veg-only"
              name="vegOnly"
              type="checkbox"
              checked={vegOnly}
              onChange={(e) => setVegOnly(e.target.checked)}
              aria-label="Vegetarian only"
            />
            Veg only
          </label>
          <label htmlFor="restaurant-open-only" style={{ display: 'inline-flex', alignItems: 'center', gap: 6, fontSize: '0.84rem' }}>
            <input
              id="restaurant-open-only"
              name="openOnly"
              type="checkbox"
              checked={openOnly}
              onChange={(e) => setOpenOnly(e.target.checked)}
              aria-label="Open only"
            />
            Open only
          </label>
          <input
            id="restaurant-min-price-input"
            name="minPrice"
            type="number"
            min="0"
            className="text-input"
            style={{ maxWidth: 105 }}
            placeholder="Min ₹"
            value={minPrice}
            onChange={(e) => setMinPrice(e.target.value)}
            aria-label="Minimum dish price"
          />
          <input
            id="restaurant-max-price-input"
            name="maxPrice"
            type="number"
            min="0"
            className="text-input"
            style={{ maxWidth: 110 }}
            placeholder="Max ₹"
            value={maxPrice}
            onChange={(e) => setMaxPrice(e.target.value)}
            aria-label="Maximum dish price"
          />
          <input
            id="restaurant-min-rating-input"
            name="minRating"
            type="number"
            min="0"
            max="5"
            step="0.1"
            className="text-input"
            style={{ maxWidth: 110 }}
            placeholder="Min ★"
            value={minRating}
            onChange={(e) => setMinRating(e.target.value)}
            aria-label="Minimum rating"
          />
          <input
            id="restaurant-max-eta-input"
            name="maxEta"
            type="number"
            min="1"
            className="text-input"
            style={{ maxWidth: 120 }}
            placeholder="Max ETA (m)"
            value={maxEta}
            onChange={(e) => setMaxEta(e.target.value)}
            aria-label="Maximum delivery ETA"
          />
          <button type="submit" className="btn-primary">
            Search
          </button>
          {hasAnyFilter && (
            <button type="button" className="btn-secondary" onClick={handleReset}>
              Reset
            </button>
          )}
        </form>

        {error && (
          <div className="alert error" role="alert" style={{ marginBottom: 14 }}>
            Restaurant search error: {error}
          </div>
        )}
        {dishError && (
          <div className="alert error" role="alert" style={{ marginBottom: 14 }}>
            Dish search error: {dishError}
          </div>
        )}
        {addFeedback && (
          <div
            className={`alert ${addFeedback.type === 'success' ? 'success' : 'error'}`}
            role="status"
            style={{ marginBottom: 14, alignItems: 'center', flexWrap: 'wrap' }}
          >
            <span>{addFeedback.text}</span>
            {addFeedback.needsAuth && (
              <Link
                to="/login"
                state={{ from: location }}
                className="btn-primary"
                style={{ textDecoration: 'none', padding: '6px 12px', fontSize: '0.8rem' }}
              >
                Sign In
              </Link>
            )}
          </div>
        )}

        {loading ? (
          <div className="card card-body">Searching restaurants and dishes...</div>
        ) : bothEmpty ? (
          <div className="empty-state">
            <h2>
              {hasActiveDishQuery
                ? 'No matching restaurants or dishes found'
                : 'No restaurants found'}
            </h2>
            <p style={{ margin: '6px 0 0' }}>Try clearing or broadening your search filters.</p>
          </div>
        ) : (
          <div style={{ display: 'flex', flexDirection: 'column', gap: 26 }}>
            {dishResults.length > 0 && (
              <section aria-label="Matching dishes">
                <h2 className="page-title" style={{ fontSize: '1.15rem', marginBottom: 12 }}>
                  Matching Dishes ({dishResults.length})
                </h2>
                <div className="grid-cards">
                  {dishResults.map((match) => {
                    const cardItem = mapFoodMatchToCardItem(match);
                    return (
                      <FoodResultCard
                        key={`${cardItem.restaurant_id}-${cardItem.menu_item_id}`}
                        item={cardItem}
                        onDirectAdd={handleDirectAdd}
                        onOpenRestaurantMenu={handleOpenMenuById}
                      />
                    );
                  })}
                </div>
              </section>
            )}

            {restaurants.length > 0 && (
              <section aria-label="Matching restaurants">
                {hasActiveDishQuery ? (
                  <h2 className="page-title" style={{ fontSize: '1.15rem', marginBottom: 12 }}>
                    Restaurants ({restaurants.length})
                  </h2>
                ) : (
                  <h2 className="sr-only">Restaurants</h2>
                )}
                <div className="grid-cards">
                  {restaurants.map((rest) => (
                    <RestaurantCard
                      key={rest.id}
                      restaurant={rest}
                      onViewMenu={(r) => openDedicatedMenu(r)}
                      onAskForMenu={(r) => handleAskForMenu(r)}
                    />
                  ))}
                </div>
              </section>
            )}
          </div>
        )}
      </div>
    </div>
  );
}
