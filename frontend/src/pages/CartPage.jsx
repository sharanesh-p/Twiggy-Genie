import React, { useEffect, useState } from 'react';
import { Link, useLocation, useNavigate } from 'react-router-dom';
import { CartPanel } from '../components/CartPanel';
import { useApp } from '../context/AppContext';
import { formatINR } from '../utils/formatters';

function formatEtaSource(source) {
  if (!source) return 'estimated';
  const labels = {
    city_center_estimate: 'city-centre estimate',
    customer_coordinates: 'your coordinates',
  };
  return labels[source] || String(source).replace(/_/g, ' ');
}

export function CartPage() {
  const navigate = useNavigate();
  const location = useLocation();
  const {
    authUser,
    authInitialized,
    cart,
    cartLoading,
    cartError,
    allergyNotice,
    setAllergyNotice,
    refreshCart,
    updateCartQuantity,
    removeCartItem,
    removeRestaurantGroup,
    clearCart,
    previewOrder,
    confirmHighValuePreview,
    placeOrderFromPreview,
    sendMessage,
  } = useApp();

  const [busyItemId, setBusyItemId] = useState(null);
  const [busyRestaurantId, setBusyRestaurantId] = useState(null);
  const [clearingCart, setClearingCart] = useState(false);
  const [address, setAddress] = useState(authUser?.delivery_address || '');
  const [preview, setPreview] = useState(null);
  const [checkoutBusy, setCheckoutBusy] = useState(false);
  const [checkoutMsg, setCheckoutMsg] = useState(null);

  useEffect(() => {
    setAddress(authUser?.delivery_address || '');
    setPreview(null);
    setCheckoutMsg(null);
  }, [authUser?.user_id, authUser?.delivery_address]);

  useEffect(() => {
    if (allergyNotice && (allergyNotice.action === 'checkout' || allergyNotice.action === 'update')) {
      setCheckoutMsg({
        type: allergyNotice.type === 'success' ? 'success' : 'warning',
        text: allergyNotice.text,
      });
      setAllergyNotice(null);
    }
  }, [allergyNotice, setAllergyNotice]);

  const handleUpdateQty = async (cartItemId, quantity) => {
    if (busyItemId !== null || clearingCart || checkoutBusy) return;
    setBusyItemId(cartItemId);
    setPreview(null);
    await updateCartQuantity(cartItemId, quantity);
    setBusyItemId(null);
  };

  const handleRemove = async (cartItemId) => {
    if (busyItemId !== null || busyRestaurantId !== null || clearingCart || checkoutBusy) return;
    setBusyItemId(cartItemId);
    setPreview(null);
    await removeCartItem(cartItemId);
    setBusyItemId(null);
  };

  const handleRemoveRestaurant = async (restaurantId) => {
    if (busyItemId !== null || busyRestaurantId !== null || clearingCart || checkoutBusy) return;
    setBusyRestaurantId(restaurantId);
    setPreview(null);
    setCheckoutMsg(null);
    const res = await removeRestaurantGroup(restaurantId);
    setBusyRestaurantId(null);
    if (!res.ok) {
      setCheckoutMsg({ type: 'error', text: res.error });
    }
  };

  const handleClearCart = async () => {
    if (clearingCart || busyItemId !== null || checkoutBusy) return;
    setClearingCart(true);
    setPreview(null);
    setCheckoutMsg(null);
    const res = await clearCart();
    setClearingCart(false);
    if (!res.ok) {
      setCheckoutMsg({ type: 'error', text: res.error });
    }
  };

  const handlePreviewOrder = async (e) => {
    e.preventDefault();
    if (checkoutBusy || clearingCart) return;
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
    } else if (res.requiresAllergyAcknowledgement) {
      setPreview(null);
      setCheckoutMsg({
        type: 'warning',
        text: 'Please review and respond to the allergy warning before continuing checkout.',
      });
    } else {
      setPreview(null);
      setCheckoutMsg({ type: 'error', text: res.error });
    }
  };

  const handleHighValueConfirm = async () => {
    if (!preview?.confirmation_id || checkoutBusy) return;
    setCheckoutBusy(true);
    setCheckoutMsg(null);
    const res = await confirmHighValuePreview(preview.confirmation_id);
    setCheckoutBusy(false);
    if (res.ok) {
      setPreview(res.preview);
      setCheckoutMsg({
        type: 'success',
        text: 'High-value confirmation recorded. Please confirm once more to place your order.',
      });
    } else {
      setCheckoutMsg({ type: 'error', text: res.error });
    }
  };

  const handleConfirmPlacement = async () => {
    if (!preview?.confirmation_id || checkoutBusy) return;
    setCheckoutBusy(true);
    setCheckoutMsg(null);
    const res = await placeOrderFromPreview({
      confirmationId: preview.confirmation_id,
      deliveryAddress: preview.delivery_address,
      highValueConfirmationToken: preview.high_value_confirmation_token || null,
    });
    setCheckoutBusy(false);
    if (res.ok) {
      setPreview(null);
      const created = Array.isArray(res.order.created_orders) && res.order.created_orders.length > 1
        ? res.order.created_orders
        : [res.order];
      const summaryText =
        created.length > 1
          ? `Placed ${created.length} restaurant orders atomically (${created.map((o) => `#${o.id} ${o.restaurant_name}`).join(', ')}).`
          : `Order #${res.order.id} placed (${res.order.order_status}).`;
      setCheckoutMsg({
        type: 'success',
        text: summaryText,
      });
    } else {
      setCheckoutMsg({ type: 'error', text: res.error });
    }
  };

  const handleCheckoutWithGenie = async () => {
    navigate('/chat');
    await sendMessage('Please review my cart and place my order');
  };

  if (authInitialized && !authUser && (!cart.items || cart.items.length === 0)) {
    return (
      <div className="page-scroll">
        <div className="page-container">
          <div className="page-header">
            <div>
              <h1 className="page-title">Your Cart</h1>
              <p className="page-subtitle">Sign in to manage your cart and place orders</p>
            </div>
          </div>
          <div className="empty-state">
            <h2>Sign in to view your cart</h2>
            <p style={{ margin: '6px 0 16px' }}>
              Your cart is securely tied to your Twiggy Genie account.
            </p>
            <div style={{ display: 'flex', gap: 10, justifyContent: 'center', flexWrap: 'wrap' }}>
              <Link
                to="/login"
                state={{ from: location }}
                className="btn-primary"
                style={{ textDecoration: 'none' }}
              >
                Sign In
              </Link>
              <Link
                to="/signup"
                state={{ from: location }}
                className="btn-secondary"
                style={{ textDecoration: 'none' }}
              >
                Create Account
              </Link>
            </div>
          </div>
        </div>
      </div>
    );
  }

  return (
    <div className="page-scroll">
      <div className="page-container">
        <div className="page-header">
          <div>
            <h1 className="page-title">Your Cart</h1>
            <p className="page-subtitle">
              Unified multi-restaurant cart with backend-verified pricing and atomic checkout
            </p>
          </div>
          <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
            {cart.item_count > 0 && (
              <button
                type="button"
                className="btn-secondary"
                disabled={clearingCart || busyItemId !== null || checkoutBusy}
                onClick={handleClearCart}
              >
                {clearingCart ? 'Clearing...' : 'Clear Cart'}
              </button>
            )}
            <button
              type="button"
              className="btn-secondary"
              disabled={cartLoading || clearingCart}
              onClick={refreshCart}
            >
              Refresh Cart
            </button>
          </div>
        </div>

        <CartPanel
          cart={cart}
          loading={cartLoading}
          error={cartError}
          busyItemId={busyItemId}
          busyRestaurantId={busyRestaurantId}
          onUpdateQty={handleUpdateQty}
          onRemoveItem={handleRemove}
          onRemoveRestaurant={handleRemoveRestaurant}
          onCheckoutWithGenie={handleCheckoutWithGenie}
        />

        {checkoutMsg && (
          <div className={`alert ${checkoutMsg.type}`} role="alert" style={{ marginTop: 16 }}>
            {checkoutMsg.text}
          </div>
        )}

        {cart.item_count > 0 && (
          <section className="card card-body" style={{ marginTop: 16 }}>
            <h2 style={{ margin: '0 0 10px', fontSize: '1.05rem' }}>Preview &amp; Place Order</h2>
            {!preview ? (
              <form onSubmit={handlePreviewOrder} style={{ display: 'flex', gap: 10, flexWrap: 'wrap' }}>
                <input
                  type="text"
                  maxLength={300}
                  className="text-input"
                  style={{ flex: 1, minWidth: 200 }}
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
                <div style={{ overflowWrap: 'anywhere' }}>
                  <strong>Confirmation ID:</strong> <code>{preview.confirmation_id}</code>
                </div>
                {Array.isArray(preview.restaurant_groups) && preview.restaurant_groups.length > 1 ? (
                  <div style={{ display: 'flex', flexDirection: 'column', gap: 8, margin: '4px 0' }}>
                    {preview.restaurant_groups.map((grp) => (
                      <div key={grp.restaurant_id} className="confirm-items" style={{ margin: 0 }}>
                        <div style={{ fontWeight: 700, fontSize: '0.88rem', marginBottom: 4 }}>
                          {grp.restaurant_name} · Subtotal: {formatINR(grp.subtotal_amount)}
                          {grp.estimated_eta_minutes != null
                            ? ` · ~${grp.estimated_eta_minutes} mins`
                            : ''}
                        </div>
                        {grp.items.map((item) => (
                          <div key={item.menu_item_id} className="confirm-item-row">
                            <span>
                              {item.quantity} × {item.item_name} ({formatINR(item.unit_price)})
                            </span>
                            <strong>{formatINR(item.subtotal)}</strong>
                          </div>
                        ))}
                      </div>
                    ))}
                  </div>
                ) : Array.isArray(preview.items) && preview.items.length > 0 ? (
                  <div className="confirm-items" style={{ margin: '4px 0' }}>
                    {preview.items.map((item) => (
                      <div key={item.menu_item_id} className="confirm-item-row">
                        <span>
                          {item.quantity} × {item.item_name} ({formatINR(item.unit_price)})
                        </span>
                        <strong>{formatINR(item.subtotal)}</strong>
                      </div>
                    ))}
                  </div>
                ) : null}
                <div>
                  <strong>Total:</strong> {formatINR(preview.total_amount)} ·{' '}
                  <strong>Address:</strong> {preview.delivery_address}
                </div>
                {preview.estimated_eta_minutes != null && (
                  <div style={{ fontSize: '0.84rem', color: 'var(--text-secondary)' }}>
                    Estimated ETA: ~{preview.estimated_eta_minutes} mins (approximate, {formatEtaSource(preview.eta_source)})
                  </div>
                )}
                {preview.high_value_confirmation_required && !preview.high_value_confirmed && (
                  <div className="alert warning" role="alert" style={{ marginTop: 4 }}>
                    High-value order above ₹2,000 ({formatINR(preview.total_amount)}). Two separate explicit confirmations are required before placing this order.
                  </div>
                )}
                <div style={{ display: 'flex', gap: 10, marginTop: 6, flexWrap: 'wrap' }}>
                  {preview.high_value_confirmation_required && !preview.high_value_confirmed ? (
                    <button
                      type="button"
                      className="btn-primary"
                      disabled={checkoutBusy}
                      onClick={handleHighValueConfirm}
                    >
                      {checkoutBusy ? 'Confirming...' : 'Confirm High-Value Order (1/2)'}
                    </button>
                  ) : (
                    <button
                      type="button"
                      className="btn-primary"
                      disabled={checkoutBusy}
                      onClick={handleConfirmPlacement}
                    >
                      {checkoutBusy
                        ? 'Placing Order...'
                        : preview.high_value_confirmation_required
                          ? 'Confirm & Place Order (2/2)'
                          : 'Confirm & Place Order'}
                    </button>
                  )}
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
