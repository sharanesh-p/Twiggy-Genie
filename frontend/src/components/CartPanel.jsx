import React from 'react';
import { formatINR } from '../utils/formatters';
import { FoodImage } from './FoodImage';
import { DietaryDot, TrashIcon } from './Icons';

function getCartRestaurantGroups(cart) {
  if (Array.isArray(cart.restaurant_groups) && cart.restaurant_groups.length > 0) {
    return cart.restaurant_groups;
  }
  const byRestaurant = new Map();
  for (const item of cart.items || []) {
    const rid = item.restaurant_id ?? cart.restaurant_id ?? 'default';
    const rname = item.restaurant_name || cart.restaurant_name || 'Restaurant';
    if (!byRestaurant.has(rid)) {
      byRestaurant.set(rid, {
        restaurant_id: rid,
        restaurant_name: rname,
        is_open: true,
        is_available: true,
        image_url: null,
        items: [],
        item_count: 0,
        subtotal_amount: 0,
        delivery_fee: 0,
        tax_amount: 0,
        total_amount: 0,
      });
    }
    const g = byRestaurant.get(rid);
    g.items.push(item);
    g.item_count += Number(item.quantity || 0);
    g.subtotal_amount = Number((g.subtotal_amount + Number(item.subtotal || 0)).toFixed(2));
    g.total_amount = g.subtotal_amount;
  }
  return Array.from(byRestaurant.values());
}

export function CartPanel({
  cart,
  loading,
  error,
  onUpdateQty,
  onRemoveItem,
  onRemoveRestaurant,
  onCheckoutWithGenie,
  busyItemId = null,
  busyRestaurantId = null,
}) {
  const hasItems =
    (Array.isArray(cart.items) && cart.items.length > 0) ||
    (Array.isArray(cart.restaurant_groups) && cart.restaurant_groups.some((g) => g.items?.length > 0));

  if (loading && !hasItems) {
    return <div className="card card-body">Loading your cart...</div>;
  }

  if (!hasItems) {
    return (
      <div className="empty-state">
        <h2>Your cart is empty</h2>
        <p style={{ margin: '6px 0 0' }}>
          Ask Twiggy Genie to discover restaurants or browse menus to add dishes from one or more restaurants.
        </p>
      </div>
    );
  }

  const groups = getCartRestaurantGroups(cart);
  const deliveryFee = Number(cart.delivery_fee || 0);
  const taxAmount = Number(cart.tax_amount || 0);
  const subtotalAmount = Number(cart.subtotal_amount ?? cart.total_amount ?? 0);

  return (
    <div className="cart-grid">
      <div style={{ display: 'flex', flexDirection: 'column', gap: 14 }}>
        {error && <div className="alert error" role="alert">{error}</div>}

        {groups.map((group) => {
          const isOpen = group.is_open !== false && group.is_available !== false;
          const isRemovingGroup = busyRestaurantId === group.restaurant_id;
          const canRemoveGroup =
            typeof onRemoveRestaurant === 'function' &&
            typeof group.restaurant_id === 'number';
          return (
            <section
              key={group.restaurant_id}
              className="card"
              aria-label={`Cart group for ${group.restaurant_name}`}
            >
              <div className="restaurant-banner" style={{ background: 'var(--bg-muted)', gap: 12 }}>
                <div style={{ display: 'flex', alignItems: 'center', gap: 10, minWidth: 0 }}>
                  <div className="order-item-thumb-wrap" style={{ width: 44, height: 44 }}>
                    <FoodImage
                      src={group.image_url}
                      alt={group.restaurant_name}
                      variant="restaurant"
                    />
                  </div>
                  <div style={{ minWidth: 0 }}>
                    <span className="cuisine-tag" style={{ color: 'var(--accent-text)' }}>
                      {group.cuisine_type || (groups.length > 1 ? 'Restaurant Order' : 'Active Cart')}
                    </span>
                    <h2 className="card-title" style={{ marginTop: 2 }}>
                      {group.restaurant_name || 'Restaurant'}
                    </h2>
                  </div>
                </div>

                <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
                  <span className={`avail-badge ${isOpen ? 'open' : 'closed'}`}>
                    {isOpen
                      ? `${group.item_count} ${group.item_count === 1 ? 'item' : 'items'}`
                      : 'Unavailable'}
                  </span>
                  {canRemoveGroup && (
                    <button
                      type="button"
                      className="btn-danger-ghost"
                      disabled={isRemovingGroup}
                      aria-label={`Remove all items from ${group.restaurant_name}`}
                      onClick={() => onRemoveRestaurant(group.restaurant_id)}
                      style={{ fontSize: '0.76rem', display: 'inline-flex', alignItems: 'center', gap: 4 }}
                    >
                      <TrashIcon size={14} />
                      {isRemovingGroup ? 'Removing...' : 'Remove restaurant'}
                    </button>
                  )}
                </div>
              </div>

              <div className="card-body" style={{ gap: 14 }}>
                {!isOpen && (
                  <div className="alert warning" role="alert" style={{ padding: '8px 10px' }}>
                    {group.restaurant_name} is currently closed or unavailable. Remove this restaurant group to check out your other items.
                  </div>
                )}

                {group.items.map((item) => {
                  const isBusy = busyItemId === item.id || isRemovingGroup;
                  return (
                    <div
                      key={item.id}
                      style={{
                        display: 'flex',
                        alignItems: 'center',
                        justifyContent: 'space-between',
                        gap: 12,
                        paddingBottom: 12,
                        borderBottom: '1px solid var(--border-subtle)',
                        flexWrap: 'wrap',
                      }}
                    >
                      <div style={{ display: 'flex', alignItems: 'center', gap: 10 }}>
                        <div className="order-item-thumb-wrap">
                          <FoodImage
                            src={item.image_url}
                            alt={item.item_name}
                            variant="dish"
                            className="order-item-thumb"
                          />
                        </div>
                        <DietaryDot isVegetarian={Boolean(item.is_vegetarian)} vegType={item.veg_type} />
                        <div>
                          <div style={{ fontWeight: 700, fontSize: '0.94rem' }}>{item.item_name}</div>
                          <div style={{ fontSize: '0.8rem', color: 'var(--text-muted)' }}>
                            Unit price: {formatINR(item.unit_price)}
                          </div>
                          {Array.isArray(item.allergens) && item.allergens.length > 0 ? (
                            <div style={{ fontSize: '0.72rem', color: 'var(--warning)' }}>
                              Allergens: {item.allergens.join(', ')}
                            </div>
                          ) : item.allergens_verified === false ? (
                            <div style={{ fontSize: '0.72rem', color: 'var(--text-muted)' }}>
                              Allergen info: unverified / unavailable
                            </div>
                          ) : null}
                        </div>
                      </div>

                      <div style={{ display: 'flex', alignItems: 'center', gap: 12 }}>
                        <div className="qty-stepper" aria-label={`Quantity for ${item.item_name}`}>
                          <button
                            type="button"
                            disabled={isBusy}
                            aria-label={`Decrease quantity of ${item.item_name}`}
                            onClick={() =>
                              item.quantity <= 1
                                ? onRemoveItem(item.id)
                                : onUpdateQty(item.id, item.quantity - 1)
                            }
                          >
                            −
                          </button>
                          <span>{item.quantity}</span>
                          <button
                            type="button"
                            disabled={isBusy || item.quantity >= 50}
                            aria-label={`Increase quantity of ${item.item_name}`}
                            onClick={() => onUpdateQty(item.id, item.quantity + 1)}
                          >
                            +
                          </button>
                        </div>

                        <strong style={{ minWidth: 64, textAlign: 'right' }}>
                          {formatINR(item.subtotal)}
                        </strong>

                        <button
                          type="button"
                          className="btn-danger-ghost"
                          disabled={isBusy}
                          aria-label={`Remove ${item.item_name}`}
                          onClick={() => onRemoveItem(item.id)}
                        >
                          <TrashIcon size={15} />
                        </button>
                      </div>
                    </div>
                  );
                })}

                <div className="confirm-item-row" style={{ paddingTop: 2 }}>
                  <span style={{ color: 'var(--text-secondary)', fontWeight: 600 }}>
                    {group.restaurant_name} subtotal
                  </span>
                  <strong>{formatINR(group.subtotal_amount)}</strong>
                </div>
              </div>
            </section>
          );
        })}
      </div>

      <aside className="card card-body" aria-label="Order summary" style={{ gap: 12 }}>
        <h2 className="card-title">Order Summary</h2>
        {groups.map((group) => (
          <div key={`sum-${group.restaurant_id}`} className="confirm-item-row">
            <span>
              {group.restaurant_name} ({group.item_count})
            </span>
            <span>{formatINR(group.subtotal_amount)}</span>
          </div>
        ))}
        <div className="confirm-item-row" style={{ borderTop: '1px solid var(--border-subtle)', paddingTop: 8 }}>
          <span>Subtotal ({cart.item_count} {cart.item_count === 1 ? 'item' : 'items'})</span>
          <span>{formatINR(subtotalAmount)}</span>
        </div>
        <div className="confirm-item-row">
          <span>Delivery fees</span>
          <span>{formatINR(deliveryFee)}</span>
        </div>
        <div className="confirm-item-row">
          <span>Taxes</span>
          <span>{formatINR(taxAmount)}</span>
        </div>
        <div className="confirm-total-row">
          <span>Total Payable</span>
          <span>{formatINR(cart.total_amount)}</span>
        </div>
        <p style={{ margin: 0, fontSize: '0.78rem', color: 'var(--text-muted)' }}>
          {groups.length > 1
            ? `Checkout atomically places ${groups.length} separate restaurant orders under one combined confirmation.`
            : "Totals are calculated on the backend. Ordering goes through Genie's explicit confirmation step."}
        </p>
        {onCheckoutWithGenie && (
          <button type="button" className="btn-primary" onClick={onCheckoutWithGenie}>
            Review &amp; Place Order with Genie
          </button>
        )}
      </aside>
    </div>
  );
}
