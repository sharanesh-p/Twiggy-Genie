import React from 'react';
import { getCuisineTheme } from '../utils/formatters';
import { FoodImage } from './FoodImage';
import { ClockIcon, StarIcon } from './Icons';

export function RestaurantCard({
  restaurant,
  onAskForMenu,
  onViewMenu,
  disabled = false,
  badge = null,
}) {
  const restaurantId = restaurant.restaurant_id ?? restaurant.id;
  const theme = getCuisineTheme(restaurant.cuisine_type);
  const isAvailable = restaurant.is_open !== false && restaurant.is_available !== false;

  return (
    <article className="card restaurant-card-visual">
      <div className="restaurant-photo-wrap" style={{ background: theme.bg }}>
        <FoodImage
          src={restaurant.image_url}
          alt={restaurant.name}
          variant="restaurant"
          className="restaurant-photo-img"
        />
        <div className="restaurant-photo-overlay">
          <span className="cuisine-pill">{restaurant.cuisine_type || restaurant.cuisine}</span>
          <span className={`avail-badge ${isAvailable ? 'open' : 'closed'}`}>
            {isAvailable ? 'Open' : 'Unavailable'}
          </span>
        </div>
        {badge && <span className="restaurant-rec-badge">{badge}</span>}
      </div>

      <div className="card-body">
        <h3 className="card-title" style={{ margin: 0 }}>
          {restaurant.name}
        </h3>
        <p className="card-desc">{restaurant.description}</p>
        <div className="meta-row">
          <span className="rating-badge">
            <StarIcon size={12} />
            {Number(restaurant.rating).toFixed(1)}
          </span>
          {restaurant.estimated_eta_minutes != null ? (
            <span style={{ display: 'inline-flex', alignItems: 'center', gap: 4 }}>
              <ClockIcon size={13} />
              ~{restaurant.estimated_eta_minutes} mins
            </span>
          ) : restaurant.delivery_time != null ? (
            <span style={{ display: 'inline-flex', alignItems: 'center', gap: 4 }}>
              <ClockIcon size={13} />
              {restaurant.delivery_time} mins
            </span>
          ) : restaurant.opening_hours ? (
            <span style={{ display: 'inline-flex', alignItems: 'center', gap: 4 }}>
              <ClockIcon size={13} />
              {restaurant.opening_hours}
            </span>
          ) : null}
          <span>{restaurant.location || restaurant.city}</span>
        </div>

        <div className="card-actions">
          {onAskForMenu && (
            <button
              type="button"
              className="btn-primary"
              style={{ padding: '7px 12px', fontSize: '0.82rem' }}
              disabled={disabled}
              onClick={() => onAskForMenu(restaurant, restaurantId)}
            >
              Ask Genie for Menu
            </button>
          )}
          {onViewMenu && (
            <button
              type="button"
              className="btn-secondary"
              disabled={disabled}
              onClick={() => onViewMenu(restaurant, restaurantId)}
            >
              Browse Menu
            </button>
          )}
        </div>
      </div>
    </article>
  );
}
