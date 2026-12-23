import React from 'react';
import { getCuisineTheme } from '../utils/formatters';
import { ClockIcon, StarIcon } from './Icons';

export function RestaurantCard({ restaurant, onAskForMenu, onViewMenu, disabled = false }) {
  const restaurantId = restaurant.restaurant_id ?? restaurant.id;
  const theme = getCuisineTheme(restaurant.cuisine_type);

  return (
    <article className="card">
      <div className="restaurant-banner" style={{ background: theme.bg }}>
        <div>
          <span className="cuisine-tag" style={{ color: theme.accent }}>
            {restaurant.cuisine_type}
          </span>
          <h3 className="card-title" style={{ marginTop: 2 }}>
            {restaurant.name}
          </h3>
        </div>
        <span className={`avail-badge ${restaurant.is_available ? 'open' : 'closed'}`}>
          {restaurant.is_available ? 'Open' : 'Unavailable'}
        </span>
      </div>

      <div className="card-body">
        <p className="card-desc">{restaurant.description}</p>
        <div className="meta-row">
          <span className="rating-badge">
            <StarIcon size={12} />
            {Number(restaurant.rating).toFixed(1)}
          </span>
          {restaurant.delivery_time != null ? (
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
          <span>{restaurant.location}</span>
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
