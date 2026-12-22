import React, { useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { CartPanel } from '../components/CartPanel';
import { useApp } from '../context/AppContext';

export function CartPage() {
  const navigate = useNavigate();
  const {
    cart,
    cartLoading,
    cartError,
    refreshCart,
    updateCartQuantity,
    removeCartItem,
    sendMessage,
  } = useApp();

  const [busyItemId, setBusyItemId] = useState(null);

  const handleUpdateQty = async (cartItemId, quantity) => {
    setBusyItemId(cartItemId);
    await updateCartQuantity(cartItemId, quantity);
    setBusyItemId(null);
  };

  const handleRemove = async (cartItemId) => {
    setBusyItemId(cartItemId);
    await removeCartItem(cartItemId);
    setBusyItemId(null);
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
              Single-restaurant cart with backend-verified pricing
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
      </div>
    </div>
  );
}
