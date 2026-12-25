import React from 'react';

export function AllergyWarningModal({
  warning,
  busy = false,
  onConfirm,
  onDecline,
}) {
  if (!warning) return null;

  const allergens = Array.isArray(warning.matched_allergens)
    ? warning.matched_allergens
    : [];

  return (
    <div
      className="allergy-modal-backdrop"
      style={{
        position: 'fixed',
        inset: 0,
        background: 'rgba(15, 23, 42, 0.55)',
        display: 'flex',
        alignItems: 'center',
        justifyContent: 'center',
        padding: 16,
        zIndex: 1000,
      }}
    >
      <div
        role="alertdialog"
        aria-modal="true"
        aria-labelledby="allergy-warning-title"
        aria-describedby="allergy-warning-desc"
        className="card card-body"
        style={{
          maxWidth: 460,
          width: '100%',
          gap: 14,
          border: '2px solid var(--warning)',
          boxShadow: '0 20px 50px rgba(0,0,0,0.25)',
        }}
      >
        <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
          <h2 id="allergy-warning-title" style={{ margin: 0, fontSize: '1.1rem', color: 'var(--warning)' }}>
            Allergy Warning
          </h2>
          {warning.item_name && (
            <div style={{ fontSize: '0.88rem', fontWeight: 700, color: 'var(--text-primary)' }}>
              Dish: {warning.item_name}
              {allergens.length > 0 ? ` · Contains: ${allergens.join(', ')}` : ''}
            </div>
          )}
          <p id="allergy-warning-desc" style={{ margin: 0, fontSize: '0.92rem', lineHeight: 1.5 }}>
            {warning.message}
          </p>
          <p style={{ margin: 0, fontSize: '0.78rem', color: 'var(--text-muted)' }}>
            This does not mean the dish is safe for you. Continuing only confirms this order is intended for someone else without this allergy.
          </p>
        </div>

        <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
          <button
            type="button"
            className="btn-primary"
            disabled={busy}
            onClick={onConfirm}
          >
            {busy ? 'Confirming...' : "Yes, I'm ordering for someone else — Continue."}
          </button>
          <button
            type="button"
            className="btn-secondary"
            disabled={busy}
            onClick={onDecline}
          >
            No — Remove this item.
          </button>
        </div>
      </div>
    </div>
  );
}
