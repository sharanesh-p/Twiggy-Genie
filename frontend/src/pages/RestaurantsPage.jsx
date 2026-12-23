import React, { useCallback, useEffect, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { MenuItemCard } from '../components/MenuItemCard';
import { RestaurantCard } from '../components/RestaurantCard';
import { useApp } from '../context/AppContext';
import { api } from '../services/api';

export function RestaurantsPage() {
  const navigate = useNavigate();
  const { addItemDirectly, sendMessage, cartError, setCartError } = useApp();

  const [restaurants, setRestaurants] = useState([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(null);

  const [search, setSearch] = useState('');
  const [cuisine, setCuisine] = useState('');
  const [city, setCity] = useState('');
  const [vegOnly, setVegOnly] = useState(false);
  const [maxPrice, setMaxPrice] = useState('');
  const [minRating, setMinRating] = useState('');
  const [maxEta, setMaxEta] = useState('');

  const [selectedRestaurant, setSelectedRestaurant] = useState(null);
  const [menuItems, setMenuItems] = useState([]);
  const [menuLoading, setMenuLoading] = useState(false);
  const [addingItemId, setAddingItemId] = useState(null);
  const [addFeedback, setAddFeedback] = useState(null);

  const loadRestaurants = useCallback(async (filters = {}) => {
    setLoading(true);
    setError(null);
    try {
      const data = await api.listRestaurants(filters);
      setRestaurants(Array.isArray(data) ? data : []);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Unable to load restaurants.');
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    loadRestaurants();
  }, [loadRestaurants]);

  const handleFilterSubmit = (e) => {
    e.preventDefault();
    loadRestaurants({
      search: search.trim(),
      cuisine: cuisine.trim(),
      city: city.trim(),
      isVegetarian: vegOnly ? true : null,
      maxPrice: maxPrice !== '' ? Number(maxPrice) : null,
      minRating: minRating !== '' ? Number(minRating) : null,
      maxEta: maxEta !== '' ? Number(maxEta) : null,
    });
  };

  const handleViewMenu = async (restaurant, restaurantId, vegFilter = vegOnly) => {
    setSelectedRestaurant(restaurant);
    setMenuLoading(true);
    setAddFeedback(null);
    setCartError(null);
    try {
      const items = await api.getRestaurantMenu(restaurantId, {
        isVegetarian: vegFilter ? true : null,
      });
      setMenuItems(Array.isArray(items) ? items : []);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to load restaurant menu.');
    } finally {
      setMenuLoading(false);
    }
  };

  const handleVegToggle = () => {
    const nextVeg = !vegOnly;
    setVegOnly(nextVeg);
    if (selectedRestaurant) {
      handleViewMenu(
        selectedRestaurant,
        selectedRestaurant.id ?? selectedRestaurant.restaurant_id,
        nextVeg
      );
    }
  };

  const handleAskForMenu = async (restaurant) => {
    navigate('/');
    await sendMessage(`Show me the menu of ${restaurant.name}`);
  };

  const handleDirectAdd = async (menuItemId) => {
    setAddingItemId(menuItemId);
    setAddFeedback(null);
    const res = await addItemDirectly(menuItemId, 1);
    setAddingItemId(null);
    if (res.ok) {
      setAddFeedback({ type: 'success', text: 'Added item to cart.' });
    } else {
      setAddFeedback({ type: 'error', text: res.error });
    }
  };

  const handleAskGenieAdd = async (item, restaurantName) => {
    navigate('/');
    await sendMessage(`Add 1 ${item.name} from ${restaurantName} to my cart`);
  };

  return (
    <div className="page-scroll">
      <div className="page-container">
        <div className="page-header">
          <div>
            <h1 className="page-title">Discover Restaurants</h1>
            <p className="page-subtitle">
              Live restaurant catalog from Twiggy Commerce Backend
            </p>
          </div>
        </div>

        <form className="filter-bar" onSubmit={handleFilterSubmit}>
          <input
            id="restaurant-search-input"
            name="search"
            type="text"
            className="text-input"
            style={{ maxWidth: 260 }}
            placeholder="Search name or dishes..."
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            aria-label="Search restaurants"
          />
          <input
            id="restaurant-cuisine-input"
            name="cuisine"
            type="text"
            className="text-input"
            style={{ maxWidth: 180 }}
            placeholder="Cuisine (e.g. South Indian)"
            value={cuisine}
            onChange={(e) => setCuisine(e.target.value)}
            aria-label="Filter by cuisine"
          />
          <input
            id="restaurant-city-input"
            name="city"
            type="text"
            className="text-input"
            style={{ maxWidth: 145 }}
            placeholder="City (e.g. Bengaluru)"
            value={city}
            onChange={(e) => setCity(e.target.value)}
            aria-label="Filter by city"
          />
          <input
            id="restaurant-max-price-input"
            name="maxPrice"
            type="number"
            min="0"
            className="text-input"
            style={{ maxWidth: 120 }}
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
            style={{ maxWidth: 120 }}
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
          {(search || cuisine || city || maxPrice || minRating || maxEta || vegOnly) && (
            <button
              type="button"
              className="btn-secondary"
              onClick={() => {
                setSearch('');
                setCuisine('');
                setCity('');
                setMaxPrice('');
                setMinRating('');
                setMaxEta('');
                setVegOnly(false);
                loadRestaurants({});
              }}
            >
              Reset
            </button>
          )}
        </form>

        {error && (
          <div className="alert error" style={{ marginBottom: 16 }}>
            {error}
          </div>
        )}

        {loading ? (
          <div className="card card-body">Loading restaurants...</div>
        ) : restaurants.length === 0 ? (
          <div className="empty-state">
            <h3>No restaurants found</h3>
            <p style={{ margin: '6px 0 0' }}>Try clearing or broadening your search filters.</p>
          </div>
        ) : (
          <div className="grid-cards">
            {restaurants.map((rest) => (
              <RestaurantCard
                key={rest.id}
                restaurant={rest}
                onViewMenu={(r, id) => handleViewMenu(r, id)}
                onAskForMenu={(r) => handleAskForMenu(r)}
              />
            ))}
          </div>
        )}

        {selectedRestaurant && (
          <section style={{ marginTop: 28 }} aria-label="Selected restaurant menu">
            <div className="page-header" style={{ marginBottom: 12 }}>
              <div>
                <h2 className="page-title" style={{ fontSize: '1.25rem' }}>
                  {selectedRestaurant.name} — Menu
                </h2>
                <p className="page-subtitle">
                  {selectedRestaurant.cuisine_type} · {selectedRestaurant.location}
                </p>
              </div>
              <div style={{ display: 'flex', gap: 10 }}>
                <button
                  type="button"
                  className={vegOnly ? 'btn-primary' : 'btn-secondary'}
                  onClick={handleVegToggle}
                >
                  {vegOnly ? 'Showing Veg Only' : 'Filter Vegetarian'}
                </button>
                <button
                  type="button"
                  className="btn-secondary"
                  onClick={() => setSelectedRestaurant(null)}
                >
                  Close Menu
                </button>
              </div>
            </div>

            {(addFeedback || cartError) && (
              <div
                className={`alert ${addFeedback?.type === 'success' ? 'success' : 'error'}`}
                style={{ marginBottom: 14 }}
              >
                {addFeedback?.text || cartError}
              </div>
            )}

            {menuLoading ? (
              <div className="card card-body">Loading menu items...</div>
            ) : menuItems.length === 0 ? (
              <div className="empty-state">
                <h3>No matching menu items</h3>
              </div>
            ) : (
              <div className="grid-cards">
                {menuItems.map((item) => (
                  <MenuItemCard
                    key={item.id}
                    item={item}
                    restaurantName={selectedRestaurant.name}
                    adding={addingItemId === item.id}
                    onDirectAdd={handleDirectAdd}
                    onAskGenieAdd={handleAskGenieAdd}
                  />
                ))}
              </div>
            )}
          </section>
        )}
      </div>
    </div>
  );
}
