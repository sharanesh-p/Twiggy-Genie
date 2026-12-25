import React, { useEffect, useMemo, useState } from 'react';
import { formatINR } from '../utils/formatters';
import { extractVariantSuffix, normalizeBaseDishName } from '../utils/menuGrouping';
import { FoodImage } from './FoodImage';
import { ClockIcon, DietaryDot, StarIcon } from './Icons';

export function MenuItemCard({
  item: singleItem,
  familyGroup = null,
  restaurantName,
  onAskGenieAdd,
  onDirectAdd,
  disabled = false,
  adding = false,
  addingItemId = null,
}) {
  const variants = useMemo(() => {
    if (familyGroup?.variants?.length) {
      return familyGroup.variants;
    }
    return singleItem ? [singleItem] : [];
  }, [familyGroup, singleItem]);

  const [selectedVariantId, setSelectedVariantId] = useState(() => {
    const firstAvail = variants.find((v) => v.is_available);
    return (firstAvail ?? variants[0])?.id ?? (firstAvail ?? variants[0])?.menu_item_id ?? null;
  });

  useEffect(() => {
    const exists = variants.some((v) => (v.id ?? v.menu_item_id) === selectedVariantId);
    if (!exists && variants.length > 0) {
      const firstAvail = variants.find((v) => v.is_available);
      const next = firstAvail ?? variants[0];
      setSelectedVariantId(next.id ?? next.menu_item_id);
    }
  }, [variants, selectedVariantId]);

  const item =
    variants.find((v) => (v.id ?? v.menu_item_id) === selectedVariantId) ||
    variants[0];

  if (!item) return null;

  const menuItemId = item.menu_item_id ?? item.id;
  const isAddingThis = adding || (addingItemId !== null && addingItemId === menuItemId);
  const displayTitle = familyGroup?.baseName || normalizeBaseDishName(item.name) || item.name;
  const singleVariantSuffix = variants.length === 1 ? extractVariantSuffix(item.name) : null;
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
              <h3 className="card-title" style={{ fontSize: '0.94rem', overflowWrap: 'anywhere' }}>
                {displayTitle}
              </h3>
              <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap', alignItems: 'center' }}>
                {singleVariantSuffix && (
                  <span className="menu-variant-single-pill">{singleVariantSuffix}</span>
                )}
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

      {variants.length > 1 && (
        <div className="menu-variant-section">
          <div className="menu-variant-label">Select option ({variants.length}):</div>
          <div
            className="menu-variant-group"
            role="radiogroup"
            aria-label={`Options for ${displayTitle}`}
          >
            {variants.map((variant, idx) => {
              const vId = variant.menu_item_id ?? variant.id;
              const selected = vId === menuItemId;
              const optionText =
                variant.optionLabel ||
                (variant.variantSuffix
                  ? `${variant.variantSuffix} · ${formatINR(variant.price)}`
                  : formatINR(variant.price));
              return (
                <button
                  key={vId}
                  type="button"
                  role="radio"
                  aria-checked={selected}
                  tabIndex={selected ? 0 : -1}
                  className={`menu-variant-pill ${selected ? 'selected' : ''} ${!variant.is_available ? 'out-of-stock' : ''}`.trim()}
                  onClick={() => setSelectedVariantId(vId)}
                  onKeyDown={(e) => {
                    if (e.key === 'ArrowRight' || e.key === 'ArrowDown' || e.key === 'ArrowLeft' || e.key === 'ArrowUp') {
                      e.preventDefault();
                      const delta = e.key === 'ArrowRight' || e.key === 'ArrowDown' ? 1 : -1;
                      const nextIdx = (idx + delta + variants.length) % variants.length;
                      const nextVariant = variants[nextIdx];
                      const nextId = nextVariant.menu_item_id ?? nextVariant.id;
                      setSelectedVariantId(nextId);
                      const groupEl = e.currentTarget.parentElement;
                      const nextBtn = groupEl?.querySelectorAll('[role="radio"]')[nextIdx];
                      nextBtn?.focus();
                    }
                  }}
                >
                  <span>{optionText}</span>
                  {!variant.is_available && (
                    <span className="menu-variant-oos">Unavailable</span>
                  )}
                </button>
              );
            })}
          </div>
        </div>
      )}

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

      {Array.isArray(item.allergens) && item.allergens.length > 0 ? (
        <div style={{ fontSize: '0.72rem', color: 'var(--warning)' }}>
          Allergens: {item.allergens.join(', ')}
        </div>
      ) : item.allergens_verified === false ? (
        <div style={{ fontSize: '0.72rem', color: 'var(--text-muted)' }}>
          Allergen info: unverified / unavailable
        </div>
      ) : null}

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
              disabled={disabled || isAddingThis || !item.is_available}
              onClick={() => onDirectAdd(menuItemId)}
            >
              {isAddingThis ? 'Adding...' : '+ Add'}
            </button>
          )}
        </div>
      </div>
    </article>
  );
}
