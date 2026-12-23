import React, { useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { CartPanel } from '../components/CartPanel';
import { useApp } from '../context/AppContext';
import { formatINR } from '../utils/formatters';

export function CartPage() {
  const navigate = useNavigate();
  const {
    authUser,
    cart,
    cartLoading,
    cartError,
    refreshCart,
    updateCartQuantity,
    removeCartItem,
    previewOrder,
    placeOrderFromPreview,
    sendMessage,
  } = useApp();

  const [busyItemId, setBusyItemId] = useState(null);
  const [address, setAddress] = useState(authUser?.delivery_address || '');
  const [preview, setPreview] = useState(null);
  const [checkoutBusy, setCheckoutBusy] = useState(false);
  const [checkoutMsg, setCheckoutMsg] = useState(null);

  const handleUpdateQty = async (cartItemId, quantity) => {
    setBusyItemId(cartItemId);
    setPreview(null);
    await updateCartQuantity(cartItemId, quantity);
    setBusyItemId(null);
  };

  const handleRemove = async (cartItemId) => {
    setBusyItemId(cartItemId);
    setPreview(null);
    await removeCartItem(cartItemId);
    setBusyItemId(null);
  };

  const handlePreviewOrder = async (e) => {
    e.preventDefault();
    setCheckoutMsg(null);
    if (address.trim().length < 5) {
      setCheckoutMsg({ type: 'error', text: 'Please enter a delivery address (at least 5 characters).' });
      return;
    }
    setCheckoutBusy(true);
    const res = await previewOrder({ deliveryAddress: address.trim() });
    setCheckoutBusy(false);
    if (res.ok) {
      setPreview(res.preview);
    } else {
      setPreview(null);
      setCheckoutMsg({ type: 'error', text: res.error });
    }
  };

  const handleConfirmPlacement = async () => {
    if (!preview?.confirmation_id) return;
    setCheckoutBusy(true);
    setCheckoutMsg(null);
    const res = await placeOrderFromPreview({
      confirmationId: preview.confirmation_id,
      deliveryAddress: preview.delivery_address,
    });
    setCheckoutBusy(false);
    if (res.ok) {
      setPreview(null);
      setCheckoutMsg({
        type: 'success',
        text: `Order #${res.order.id} placed (${res.order.order_status}).`,
      });
    } else {
      setCheckoutMsg({ type: 'error', text: res.error });
    }
  };

  const handleCheckoutWithGenie = async () => {
    navigate('/');
    await sendMessage('Please review my cart and place my order');
  };

  return (
    <div className="page-scroll">
      <div className="page-container">
        <div className="page-header">
          <div>
            <h1 className="page-title">Your Cart</h1>
            <p className="page-subtitle">
              Authenticated single-restaurant cart with backend-verified pricing
            </p>
          </div>
          <button type="button" className="btn-secondary" onClick={refreshCart}>
            Refresh Cart
          </button>
        </div>

        <CartPanel
          cart={cart}
          loading={cartLoading}
          error={cartError}
          busyItemId={busyItemId}
          onUpdateQty={handleUpdateQty}
          onRemoveItem={handleRemove}
          onCheckoutWithGenie={handleCheckoutWithGenie}
        />

        {checkoutMsg && (
          <div className={`alert ${checkoutMsg.type}`} role="alert" style={{ marginTop: 16 }}>
            {checkoutMsg.text}
          </div>
        )}

        {cart.item_count > 0 && (
          <section className="card card-body" style={{ marginTop: 16 }}>
            <h2 style={{ margin: '0 0 10px', fontSize: '1.05rem' }}>Preview & Place Order</h2>
            {!preview ? (
              <form onSubmit={handlePreviewOrder} style={{ display: 'flex', gap: 10, flexWrap: 'wrap' }}>
                <input
                  type="text"
                  className="text-input"
                  style={{ flex: 1, minWidth: 220 }}
                  placeholder="Delivery address (min 5 characters)"
                  aria-label="Checkout delivery address"
                  value={address}
                  onChange={(e) => setAddress(e.target.value)}
                  disabled={checkoutBusy}
                />
                <button type="submit" className="btn-primary" disabled={checkoutBusy}>
                  {checkoutBusy ? 'Previewing...' : 'Preview Order'}
                </button>
              </form>
            ) : (
              <div style={{ display: 'grid', gap: 8 }}>
                <div>
                  <strong>Confirmation ID:</strong> <code>{preview.confirmation_id}</code>
                </div>
                <div>
                  <strong>Total:</strong> {formatINR(preview.total_amount)} ·{' '}
                  <strong>Address:</strong> {preview.delivery_address}
                </div>
                {preview.estimated_eta_minutes != null && (
                  <div style={{ fontSize: '0.84rem', color: 'var(--text-secondary)' }}>
                    Estimated ETA: ~{preview.estimated_eta_minutes} mins (approximate, {preview.eta_source})
                  </div>
                )}
                <div style={{ display: 'flex', gap: 10, marginTop: 6 }}>
                  <button
                    type="button"
                    className="btn-primary"
                    disabled={checkoutBusy}
                    onClick={handleConfirmPlacement}
                  >
                    {checkoutBusy ? 'Placing Order...' : 'Confirm & Place Order'}
                  </button>
                  <button
                    type="button"
                    className="btn-secondary"
                    disabled={checkoutBusy}
                    onClick={() => setPreview(null)}
                  >
                    Cancel Preview
                  </button>
                </div>
              </div>
            )}
          </section>
        )}
      </div>
    </div>
  );
}
