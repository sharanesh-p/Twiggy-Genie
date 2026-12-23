import React, { useState } from 'react';
import { formatINR } from '../utils/formatters';
import { ClockIcon, DietaryDot, StarIcon } from './Icons';

export function FoodResultCard({ item, onDirectAdd, disabled = false }) {
  const [adding, setAdding] = useState(false);
  const [feedback, setFeedback] = useState(null);

  const restaurantAvailable = item.restaurant_is_available !== false;
  const itemAvailable = Boolean(item.is_available);
  const canOrder = restaurantAvailable && itemAvailable && !disabled;

  const handleAddClick = async () => {
    if (!canOrder || !onDirectAdd) return;
    setAdding(true);
    setFeedback(null);
    const res = await onDirectAdd(item.menu_item_id, 1);
    setAdding(false);
    if (res?.ok) {
      setFeedback({ type: 'success', text: 'Added to cart' });
    } else {
      setFeedback({ type: 'error', text: res?.error || 'Could not add item' });
    }
  };

  let buttonLabel = 'Add to Cart';
  if (adding) buttonLabel = 'Adding...';
  else if (!restaurantAvailable) buttonLabel = 'Restaurant Unavailable';
  else if (!itemAvailable) buttonLabel = 'Out of Stock';

  return (
    <article
      className={`food-result-card ${!restaurantAvailable ? 'restaurant-closed' : ''}`}
    >
      <div className="food-card-restaurant-bar">
        <div className="food-card-restaurant-info">
          <span className="food-card-restaurant-name">{item.restaurant_name}</span>
          {(item.restaurant_rating || item.restaurant_delivery_time) && (
            <span className="food-card-restaurant-meta">
              {item.restaurant_rating && (
                <span className="rating-badge" style={{ padding: '1px 5px', fontSize: '0.7rem' }}>
                  <StarIcon size={10} />
                  {Number(item.restaurant_rating).toFixed(1)}
                </span>
              )}
              {item.restaurant_delivery_time && (
                <span style={{ display: 'inline-flex', alignItems: 'center', gap: 3 }}>
                  <ClockIcon size={11} />
                  {item.restaurant_delivery_time}m
                </span>
              )}
            </span>
          )}
        </div>
        <span className={`avail-badge ${restaurantAvailable ? 'open' : 'closed'}`}>
          {restaurantAvailable ? 'Open' : 'Unavailable'}
        </span>
      </div>

      <div className="food-card-body">
        <div className="menu-card-top">
          <div className="menu-card-title-row">
            <DietaryDot isVegetarian={Boolean(item.is_vegetarian)} />
            <div>
              <h4 className="card-title food-item-title">{item.name}</h4>
              {item.category && (
                <span className="food-item-category">{item.category}</span>
              )}
            </div>
          </div>
          <span className="price-tag">{formatINR(item.price)}</span>
        </div>

        <p className="card-desc food-item-desc">{item.description}</p>

        {feedback && (
          <div
            className={`food-card-feedback ${feedback.type}`}
            role="status"
          >
            {feedback.text}
          </div>
        )}

        <div className="food-card-footer">
          <span className={`avail-badge ${itemAvailable ? 'open' : 'closed'}`}>
            {itemAvailable ? 'In Stock' : 'Out of Stock'}
          </span>

          <button
            type="button"
            className="btn-primary food-add-btn"
            disabled={!canOrder || adding}
            onClick={handleAddClick}
          >
            {buttonLabel}
          </button>
        </div>
      </div>
    </article>
  );
}
