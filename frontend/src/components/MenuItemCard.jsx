import React from 'react';
import { formatINR } from '../utils/formatters';
import { DietaryDot } from './Icons';

export function MenuItemCard({
  item,
  restaurantName,
  onAskGenieAdd,
  onDirectAdd,
  disabled = false,
  adding = false,
}) {
  const menuItemId = item.menu_item_id ?? item.id;

  return (
    <article className="menu-card">
      <div className="menu-card-top">
        <div className="menu-card-title-row">
          <DietaryDot isVegetarian={Boolean(item.is_vegetarian)} />
          <div>
            <h4 className="card-title" style={{ fontSize: '0.94rem' }}>
              {item.name}
            </h4>
            <span style={{ fontSize: '0.75rem', color: 'var(--text-muted)' }}>
              {item.category}
            </span>
          </div>
        </div>
        <span className="price-tag">{formatINR(item.price)}</span>
      </div>

      <p className="card-desc">{item.description}</p>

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
