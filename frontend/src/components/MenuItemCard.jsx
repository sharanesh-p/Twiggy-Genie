import React from 'react';
import { formatINR } from '../utils/formatters';
import { FoodImage } from './FoodImage';
import { ClockIcon, DietaryDot, StarIcon } from './Icons';

export function MenuItemCard({
  item,
  restaurantName,
  onAskGenieAdd,
  onDirectAdd,
  disabled = false,
  adding = false,
}) {
  const menuItemId = item.menu_item_id ?? item.id;
  const vegTypeLabel =
    item.veg_type === 'egg'
      ? 'Egg'
      : item.veg_type === 'nonveg'
        ? 'Non-Veg'
        : item.veg_type === 'veg' || item.is_vegetarian
          ? 'Veg'
          : null;

  return (
    <article className="menu-card">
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
            <DietaryDot isVegetarian={Boolean(item.is_vegetarian)} vegType={item.veg_type} />
            <div style={{ minWidth: 0 }}>
              <h4 className="card-title" style={{ fontSize: '0.94rem', overflowWrap: 'anywhere' }}>
                {item.name}
              </h4>
              <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap', alignItems: 'center' }}>
                {item.category && (
                  <span style={{ fontSize: '0.75rem', color: 'var(--text-muted)' }}>
                    {item.category}
                  </span>
                )}
                {vegTypeLabel && (
                  <span style={{ fontSize: '0.72rem', color: 'var(--text-muted)' }}>
                    {vegTypeLabel}
                  </span>
                )}
                {item.jain_friendly && (
                  <span style={{ fontSize: '0.7rem', color: 'var(--success)', fontWeight: 600 }}>
                    Jain
                  </span>
                )}
              </div>
            </div>
          </div>
          <span className="price-tag">{formatINR(item.price)}</span>
        </div>
      </div>

      {item.description && (
        <p className="card-desc" style={{ overflowWrap: 'anywhere' }}>{item.description}</p>
      )}

      {(item.rating != null || item.prep_minutes != null || item.spice_level != null) && (
        <div className="meta-row" style={{ fontSize: '0.74rem' }}>
          {item.rating != null && (
            <span className="rating-badge" style={{ padding: '1px 5px', fontSize: '0.7rem' }}>
              <StarIcon size={10} />
              {Number(item.rating).toFixed(1)}
            </span>
          )}
          {item.prep_minutes != null && (
            <span style={{ display: 'inline-flex', alignItems: 'center', gap: 3 }}>
              <ClockIcon size={11} />
              {item.prep_minutes}m prep
            </span>
          )}
          {item.spice_level != null && <span>Spice {item.spice_level}/5</span>}
        </div>
      )}

      {Array.isArray(item.allergens) && item.allergens.length > 0 && (
        <div style={{ fontSize: '0.72rem', color: 'var(--warning)' }}>
          Allergens: {item.allergens.join(', ')}
        </div>
      )}

      <div className="meta-row" style={{ justifyContent: 'space-between', marginTop: 'auto' }}>
        <span className={`avail-badge ${item.is_available ? 'open' : 'closed'}`}>
          {item.is_available ? 'Available' : 'Out of Stock'}
        </span>

        <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
          {onAskGenieAdd && (
            <button
              type="button"
              className="btn-secondary"
              style={{ padding: '6px 10px', fontSize: '0.78rem' }}
              disabled={disabled || !item.is_available}
              onClick={() => onAskGenieAdd(item, restaurantName)}
            >
              Ask Genie to Add
            </button>
          )}
          {onDirectAdd && (
            <button
              type="button"
              className="btn-primary"
              style={{ padding: '6px 11px', fontSize: '0.78rem' }}
              disabled={disabled || adding || !item.is_available}
              onClick={() => onDirectAdd(menuItemId)}
            >
              {adding ? 'Adding...' : '+ Add'}
            </button>
          )}
        </div>
      </div>
    </article>
  );
}
