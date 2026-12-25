import React, { useEffect, useRef, useState } from 'react';
import { formatINR } from '../utils/formatters';

export function OrderConfirmationCard({
  pendingOrder,
  onConfirm,
  onCancel,
  busy = false,
  isActivePending = true,
}) {
  const [address, setAddress] = useState(pendingOrder?.delivery_address || '');
  const [localError, setLocalError] = useState(null);
  const pendingKey = `${pendingOrder?.confirmation_token || ''}:${pendingOrder?.delivery_address || ''}`;
  const prevKeyRef = useRef(pendingKey);

  useEffect(() => {
    if (prevKeyRef.current !== pendingKey) {
      prevKeyRef.current = pendingKey;
      setAddress(pendingOrder?.delivery_address || '');
      setLocalError(null);
    }
  }, [pendingKey, pendingOrder?.delivery_address]);

  if (!pendingOrder) return null;

  const handleConfirmClick = () => {
    const trimmed = address.trim();
    if (trimmed.length < 5) {
      setLocalError('Please enter a valid delivery address (at least 5 characters).');
      return;
    }
    setLocalError(null);
    onConfirm(trimmed);
  };

  return (
    <section className="confirm-card" aria-label="Order confirmation required">
      <h3>Confirm Your Order</h3>
      <div style={{ fontSize: '0.86rem', color: 'var(--text-secondary)' }}>
        {Array.isArray(pendingOrder.restaurant_groups) && pendingOrder.restaurant_groups.length > 1 ? (
          <>Restaurants: <strong>{pendingOrder.restaurant_groups.length} restaurants (atomic checkout)</strong></>
        ) : (
          <>Restaurant: <strong>{pendingOrder.restaurant_name || 'Selected Restaurant'}</strong></>
        )}
      </div>

      <div className="confirm-items">
        {Array.isArray(pendingOrder.restaurant_groups) && pendingOrder.restaurant_groups.length > 1 ? (
          pendingOrder.restaurant_groups.map((grp) => (
            <div key={grp.restaurant_id} style={{ marginBottom: 8 }}>
              <div style={{ fontWeight: 700, fontSize: '0.82rem', color: 'var(--text-secondary)', marginBottom: 2 }}>
                {grp.restaurant_name} — {formatINR(grp.subtotal_amount)}
              </div>
              {(grp.items || []).map((item) => (
                <div key={item.menu_item_id} className="confirm-item-row">
                  <span>
                    {item.quantity} × {item.item_name} ({formatINR(item.unit_price)})
                  </span>
                  <strong>{formatINR(item.subtotal)}</strong>
                </div>
              ))}
            </div>
          ))
        ) : (
          (pendingOrder.items || []).map((item) => (
            <div key={item.menu_item_id} className="confirm-item-row">
              <span>
                {item.quantity} × {item.item_name} ({formatINR(item.unit_price)})
              </span>
              <strong>{formatINR(item.subtotal)}</strong>
            </div>
          ))
        )}
        <div className="confirm-total-row">
          <span>Total ({pendingOrder.item_count} items)</span>
          <span>{formatINR(pendingOrder.total_amount)}</span>
        </div>
      </div>

      {isActivePending ? (
        <>
          <label className="field-label" htmlFor={`addr-${pendingOrder.confirmation_token}`}>
            Delivery Address
          </label>
          <input
            id={`addr-${pendingOrder.confirmation_token}`}
            type="text"
            className="text-input"
            placeholder="e.g., 42 MG Road, Indiranagar, Bengaluru"
            value={address}
            onChange={(e) => {
              setAddress(e.target.value);
              if (localError) setLocalError(null);
            }}
            disabled={busy}
          />
          {localError && (
            <div className="alert error" role="alert" style={{ marginTop: 8, padding: '8px 10px' }}>
              {localError}
            </div>
          )}

          <div style={{ display: 'flex', gap: 10, marginTop: 12, flexWrap: 'wrap' }}>
            <button
              type="button"
              className="btn-primary"
              disabled={busy}
              onClick={handleConfirmClick}
            >
              {busy ? 'Placing Order...' : 'Confirm Order'}
            </button>
            <button
              type="button"
              className="btn-secondary"
              disabled={busy}
              onClick={onCancel}
            >
              Cancel
            </button>
          </div>
        </>
      ) : (
        <div style={{ fontSize: '0.8rem', color: 'var(--text-muted)' }}>
          This confirmation prompt has been resolved or superseded.
        </div>
      )}
    </section>
  );
}
