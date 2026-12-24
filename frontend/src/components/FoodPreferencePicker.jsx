import React, { useEffect, useState } from 'react';
import { api } from '../services/api';
import { FoodImage } from './FoodImage';
import { DietaryDot } from './Icons';

/**
 * Reusable visual selector backed strictly by GET /api/preferences/catalog
 * (the 46 canonical dishes present in dataset/dishes.json).
 */
export function FoodPreferencePicker({
  selected,
  onChange,
  diet = '',
  excludeAllergens = [],
  compact = false,
}) {
  const [search, setSearch] = useState('');
  const [items, setItems] = useState([]);
  const [totalCanonical, setTotalCanonical] = useState(0);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(null);

  const allergensKey = (excludeAllergens || []).slice().sort().join(',');

  useEffect(() => {
    let cancelled = false;
    setLoading(true);
    setError(null);

    const timer = setTimeout(async () => {
      try {
        const res = await api.getPreferenceCatalog({
          search: search.trim(),
          diet: diet || '',
          excludeAllergens: allergensKey ? allergensKey.split(',') : [],
        });
        if (cancelled) return;
        setItems(Array.isArray(res?.items) ? res.items : []);
        setTotalCanonical(Number(res?.total_canonical_dishes || 0));
      } catch (err) {
        if (cancelled) return;
        setError(err instanceof Error ? err.message : 'Unable to load food preference catalog.');
      } finally {
        if (!cancelled) setLoading(false);
      }
    }, 120);

    return () => {
      cancelled = true;
      clearTimeout(timer);
    };
  }, [search, diet, allergensKey]);

  const selectedSet = new Set(selected || []);

  const toggleDish = (dishName) => {
    const next = new Set(selectedSet);
    if (next.has(dishName)) next.delete(dishName);
    else next.add(dishName);
    onChange(Array.from(next));
  };

  return (
    <div className="pref-picker">
      <div className="pref-picker-toolbar">
        <input
          id="pref-search-input"
          name="preferenceSearch"
          type="search"
          className="text-input"
          placeholder="Search dishes (e.g. Dosa, Biryani)..."
          aria-label="Search food preferences"
          value={search}
          onChange={(e) => setSearch(e.target.value)}
        />
        <span className="pref-count-pill">
          {selectedSet.size} selected
          {totalCanonical > 0 ? ` · ${items.length} of ${totalCanonical} dishes shown` : ''}
        </span>
      </div>

      {error && (
        <div className="alert error" role="alert" style={{ marginBottom: 12 }}>
          {error}
        </div>
      )}

      {loading ? (
        <div className="pref-empty-box">Loading official dish catalog...</div>
      ) : items.length === 0 ? (
        <div className="pref-empty-box">
          No dishes match your search and current dietary/allergen filters.
        </div>
      ) : (
        <div className={`pref-grid ${compact ? 'compact' : ''}`}>
          {items.map((dish) => {
            const isSelected = selectedSet.has(dish.name);
            const primaryVegType =
              dish.veg_types?.includes('nonveg')
                ? 'nonveg'
                : dish.veg_types?.includes('egg')
                  ? 'egg'
                  : 'veg';

            return (
              <button
                key={dish.name}
                type="button"
                className={`pref-dish-card ${isSelected ? 'selected' : ''}`}
                aria-pressed={isSelected}
                onClick={() => toggleDish(dish.name)}
              >
                <div className="pref-dish-img-wrap">
                  <FoodImage
                    src={dish.image_url}
                    alt={dish.name}
                    variant="dish"
                    className="pref-dish-img"
                  />
                  {isSelected && (
                    <span className="pref-check-badge" aria-hidden="true">
                      ✓
                    </span>
                  )}
                </div>
                <div className="pref-dish-meta">
                  <div className="pref-dish-title-row">
                    <DietaryDot vegType={primaryVegType} isVegetarian={primaryVegType === 'veg'} />
                    <span className="pref-dish-name">{dish.name}</span>
                  </div>
                  <div className="pref-dish-sub">
                    {dish.restaurant_count} restaurants · {dish.variant_count} variants
                  </div>
                </div>
              </button>
            );
          })}
        </div>
      )}
    </div>
  );
}
