import React, { useState } from 'react';
import { formatINR } from '../utils/formatters';
import { FoodImage } from './FoodImage';
import { ClockIcon, DietaryDot, StarIcon } from './Icons';

export function FoodResultCard({
  item,
  onDirectAdd,
  onOpenRestaurantMenu,
  disabled = false,
}) {
  const [adding, setAdding] = useState(false);
  const [feedback, setFeedback] = useState(null);

  const restaurantOpen = item.restaurant_is_open !== false;
  const restaurantAvailable = item.restaurant_is_available !== false && restaurantOpen;
  const itemAvailable = Boolean(item.is_available);
  const canOrder = restaurantAvailable && itemAvailable && !disabled;

  const vegTypeLabel =
    item.veg_type === 'egg'
      ? 'Egg'
      : item.veg_type === 'nonveg'
        ? 'Non-Veg'
        : item.is_vegetarian
          ? 'Veg'
          : null;

  const handleAddClick = async () => {
    if (!canOrder || !onDirectAdd) return;
    setAdding(true);
    setFeedback(null);
    const res = await onDirectAdd(item.menu_item_id, 1);
    setAdding(false);
    if (res?.ok) {
      setFeedback({ type: 'success', text: 'Added to cart' });
    } else if (res?.requiresAllergyAcknowledgement) {
      setFeedback({ type: 'warning', text: 'Allergy warning — please confirm or cancel.' });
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
        <div className="menu-card-media-row">
          <div className="menu-card-thumb-wrap">
            <FoodImage
              src={item.image_url}
              alt={item.name}
              variant="dish"
              className="menu-card-thumb"
            />
          </div>
          <div className="menu-card-top" style={{ flex: 1, minWidth: 0 }}>
            <div className="menu-card-title-row">
              <DietaryDot
                vegType={item.veg_type}
                isVegetarian={item.veg_type ? item.veg_type === 'veg' : Boolean(item.is_vegetarian)}
              />
              <div style={{ minWidth: 0 }}>
                <h3 className="card-title food-item-title">{item.name}</h3>
                <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap', alignItems: 'center' }}>
                  {item.category && (
                    <span className="food-item-category">{item.category}</span>
                  )}
                  {vegTypeLabel && (
                    <span style={{ fontSize: '0.72rem', color: 'var(--text-muted)' }}>
                      {vegTypeLabel}
                    </span>
                  )}
                </div>
              </div>
            </div>
            <span className="price-tag">{formatINR(item.price)}</span>
          </div>
        </div>

        {item.description && (
          <p className="card-desc food-item-desc">{item.description}</p>
        )}

        {feedback && (
          <div
            className={`food-card-feedback ${feedback.type}`}
            role="status"
          >
            {feedback.text}
          </div>
        )}

        <div className="food-card-footer" style={{ flexWrap: 'wrap', gap: 8 }}>
          <span className={`avail-badge ${itemAvailable ? 'open' : 'closed'}`}>
            {itemAvailable ? 'In Stock' : 'Out of Stock'}
          </span>

          <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
            {onOpenRestaurantMenu && (
              <button
                type="button"
                className="btn-secondary"
                style={{ padding: '6px 10px', fontSize: '0.78rem' }}
                onClick={() => onOpenRestaurantMenu(item.restaurant_id)}
              >
                View Menu
              </button>
            )}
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
      </div>
    </article>
  );
}
