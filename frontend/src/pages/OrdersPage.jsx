import React, { useEffect } from 'react';
import { useApp } from '../context/AppContext';
import { formatDateTime, formatINR, formatOrderStatus } from '../utils/formatters';

export function OrdersPage() {
  const { orders, ordersLoading, ordersError, refreshOrders } = useApp();

  useEffect(() => {
    refreshOrders();
  }, [refreshOrders]);

  return (
    <div className="page-scroll">
      <div className="page-container">
        <div className="page-header">
          <div>
            <h1 className="page-title">My Orders</h1>
            <p className="page-subtitle">
              Real order records and statuses from Twiggy Commerce Backend
            </p>
          </div>
          <button type="button" className="btn-secondary" onClick={refreshOrders}>
            Refresh Orders
          </button>
        </div>

        {ordersError && (
          <div className="alert error" style={{ marginBottom: 16 }}>
            {ordersError}
          </div>
        )}

        {ordersLoading && orders.length === 0 ? (
          <div className="card card-body">Loading order history...</div>
        ) : orders.length === 0 ? (
          <div className="empty-state">
            <h3>No orders placed yet</h3>
            <p style={{ margin: '6px 0 0' }}>
              Start a conversation with Twiggy Genie to discover food and place your first order.
            </p>
          </div>
        ) : (
          <div style={{ display: 'flex', flexDirection: 'column', gap: 14 }}>
            {orders.map((order) => {
              const statusInfo = formatOrderStatus(order.order_status);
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
                      <h3 className="card-title">
                        Order #{order.id} — {order.restaurant_name}
                      </h3>
                      <div style={{ fontSize: '0.8rem', color: 'var(--text-muted)', marginTop: 2 }}>
                        Placed on {formatDateTime(order.created_at)}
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
                      <div key={item.id} className="confirm-item-row">
                        <span>
                          {item.quantity} × {item.item_name} ({formatINR(item.unit_price)})
                        </span>
                        <span>{formatINR(item.subtotal)}</span>
                      </div>
                    ))}
                  </div>

                  <div style={{ fontSize: '0.84rem', color: 'var(--text-secondary)' }}>
                    <strong>Delivery Address:</strong> {order.delivery_address}
                  </div>
                </article>
              );
            })}
          </div>
        )}
      </div>
    </div>
  );
}
