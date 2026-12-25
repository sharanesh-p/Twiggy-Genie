import React from 'react';
import { formatINR } from '../utils/formatters';
import { FoodImage } from './FoodImage';
import { DietaryDot, TrashIcon } from './Icons';

export function CartPanel({
  cart,
  loading,
  error,
  onUpdateQty,
  onRemoveItem,
  onCheckoutWithGenie,
  busyItemId = null,
}) {
  if (loading && (!cart.items || cart.items.length === 0)) {
    return <div className="card card-body">Loading your cart...</div>;
  }

  if (!cart.items || cart.items.length === 0) {
    return (
      <div className="empty-state">
        <h2>Your cart is empty</h2>
        <p style={{ margin: '6px 0 0' }}>
          Ask Twiggy Genie to discover restaurants or browse menus to add dishes.
        </p>
      </div>
    );
  }

  return (
    <div className="cart-grid">
      <div className="card">
        <div className="restaurant-banner" style={{ background: 'var(--bg-muted)' }}>
          <div>
            <span className="cuisine-tag" style={{ color: 'var(--accent-text)' }}>
              Active Cart
            </span>
            <h2 className="card-title" style={{ marginTop: 2 }}>
              {cart.restaurant_name || 'Restaurant'}
            </h2>
          </div>
          <span className="avail-badge open">
            {cart.item_count} {cart.item_count === 1 ? 'item' : 'items'}
          </span>
        </div>

        <div className="card-body" style={{ gap: 14 }}>
          {error && <div className="alert error">{error}</div>}

          {cart.items.map((item) => {
            const isBusy = busyItemId === item.id;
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
        </div>
      </div>

      <aside className="card card-body" aria-label="Bill summary" style={{ gap: 12 }}>
        <h2 className="card-title">Bill Summary</h2>
        <div className="confirm-item-row">
          <span>Items ({cart.item_count})</span>
          <span>{formatINR(cart.total_amount)}</span>
        </div>
        <div className="confirm-total-row">
          <span>Cart Total</span>
          <span>{formatINR(cart.total_amount)}</span>
        </div>
        <p style={{ margin: 0, fontSize: '0.78rem', color: 'var(--text-muted)' }}>
          Totals are calculated on the backend. Ordering goes through Genie&apos;s explicit confirmation step.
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
