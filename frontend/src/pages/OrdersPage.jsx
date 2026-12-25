import React, { useEffect, useState } from 'react';
import { Link, useLocation } from 'react-router-dom';
import { FoodImage } from '../components/FoodImage';
import { useApp } from '../context/AppContext';
import { formatDateTime, formatINR, formatOrderStatus } from '../utils/formatters';

export function OrdersPage() {
  const location = useLocation();
  const {
    authUser,
    authInitialized,
    orders,
    ordersLoading,
    ordersError,
    refreshOrders,
    cancelOrder,
  } = useApp();
  const [busyOrderId, setBusyOrderId] = useState(null);

  useEffect(() => {
    refreshOrders();
  }, [refreshOrders]);

  const handleCancel = async (orderId) => {
    setBusyOrderId(orderId);
    await cancelOrder(orderId);
    setBusyOrderId(null);
  };

  if (authInitialized && !authUser && orders.length === 0 && !ordersLoading) {
    return (
      <div className="page-scroll">
        <div className="page-container">
          <div className="page-header">
            <div>
              <h1 className="page-title">My Orders</h1>
              <p className="page-subtitle">Sign in to view and track your order history</p>
            </div>
          </div>
          <div className="empty-state">
            <h2>Sign in to view your orders</h2>
            <p style={{ margin: '6px 0 16px' }}>
              Orders and tracking statuses are protected by your Twiggy Genie account.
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
            <h1 className="page-title">My Orders</h1>
            <p className="page-subtitle">
              Real order records and deterministic local lifecycle tracking
            </p>
          </div>
          <button type="button" className="btn-secondary" onClick={refreshOrders}>
            Refresh Orders
          </button>
        </div>

        {ordersError && (
          <div className="alert error" role="alert" style={{ marginBottom: 16 }}>
            {ordersError}
          </div>
        )}

        {ordersLoading && orders.length === 0 ? (
          <div className="card card-body">Loading order history...</div>
        ) : orders.length === 0 ? (
          <div className="empty-state">
            <h2>No orders placed yet</h2>
            <p style={{ margin: '6px 0 0' }}>
              Start a conversation with Twiggy Genie or browse menus to place your first order.
            </p>
          </div>
        ) : (
          <div style={{ display: 'flex', flexDirection: 'column', gap: 14 }}>
            {orders.map((order) => {
              const statusInfo = formatOrderStatus(order.order_status);
              const canCancel =
                order.order_status === 'PLACED' || order.order_status === 'ACCEPTED';
              const isBusy = busyOrderId === order.id;

              return (
                <article key={order.id} className="card card-body" style={{ gap: 12 }}>
                  <div
                    style={{
                      display: 'flex',
                      justifyContent: 'space-between',
                      alignItems: 'flex-start',
                      gap: 12,
                      flexWrap: 'wrap',
                    }}
                  >
                    <div>
                      <h2 className="card-title">
                        Order #{order.id} — {order.restaurant_name}
                      </h2>
                      <div style={{ fontSize: '0.8rem', color: 'var(--text-muted)', marginTop: 2 }}>
                        Placed on {formatDateTime(order.created_at)}
                        {order.checkout_ref ? ` · Checkout ${order.checkout_ref}` : ''}
                      </div>
                    </div>

                    <div style={{ display: 'flex', alignItems: 'center', gap: 10 }}>
                      <span className={`order-status-pill ${statusInfo.tone}`}>
                        {statusInfo.label}
                      </span>
                      <strong>{formatINR(order.total_amount)}</strong>
                    </div>
                  </div>

                  <div className="confirm-items" style={{ margin: 0 }}>
                    {(order.items || []).map((item) => (
                      <div key={item.id} className="confirm-item-row" style={{ alignItems: 'center' }}>
                        <span style={{ display: 'inline-flex', alignItems: 'center', gap: 8 }}>
                          <span className="order-item-thumb-wrap sm">
                            <FoodImage
                              src={item.image_url}
                              alt={item.item_name}
                              variant="dish"
                              className="order-item-thumb"
                            />
                          </span>
                          <span>
                            {item.quantity} × {item.item_name} ({formatINR(item.unit_price)})
                          </span>
                        </span>
                        <span>{formatINR(item.subtotal)}</span>
                      </div>
                    ))}
                  </div>

                  <div style={{ fontSize: '0.84rem', color: 'var(--text-secondary)' }}>
                    <strong>Delivery Address:</strong> {order.delivery_address}
                  </div>

                  {order.status_history?.length > 0 && (
                    <div style={{ fontSize: '0.78rem', color: 'var(--text-muted)' }}>
                      Lifecycle:{' '}
                      {order.status_history
                        .map((ev) => `${formatOrderStatus(ev.status).label}`)
                        .join(' → ')}
                    </div>
                  )}

                  {canCancel && (
                    <div style={{ display: 'flex', gap: 10, flexWrap: 'wrap' }}>
                      <button
                        type="button"
                        className="btn-secondary"
                        disabled={isBusy}
                        onClick={() => handleCancel(order.id)}
                      >
                        {isBusy ? 'Cancelling...' : 'Cancel Order'}
                      </button>
                    </div>
                  )}
                </article>
              );
            })}
          </div>
        )}
      </div>
    </div>
  );
}
