import React from 'react';
import { formatINR, formatOrderStatus } from '../utils/formatters';
import { MenuItemCard } from './MenuItemCard';
import { OrderConfirmationCard } from './OrderConfirmationCard';
import { RestaurantCard } from './RestaurantCard';

export function ChatMessage({
  message,
  activePendingToken,
  onAskForMenu,
  onAskGenieAdd,
  onConfirmOrder,
  onCancelOrder,
  confirmBusy,
  chatBusy,
}) {
  const isUser = message.role === 'user';
  const toolCalls = message.toolCalls || [];

  // Extract structured tool results returned by MCP tools
  const restaurants = [];
  const menuGroups = [];

  for (const tc of toolCalls) {
    if (tc.is_error || !tc.result) continue;
    if (tc.tool_name === 'search_restaurants' && Array.isArray(tc.result.restaurants)) {
      restaurants.push(...tc.result.restaurants);
    }
    if (tc.tool_name === 'get_restaurant_menu' && Array.isArray(tc.result.menu_items)) {
      menuGroups.push({
        restaurant: tc.result.restaurant,
        items: tc.result.menu_items,
      });
    }
  }

  const orderStatusInfo = message.order ? formatOrderStatus(message.order.order_status) : null;

  return (
    <div className={`message-row ${isUser ? 'user' : 'assistant'}`}>
      <span className="message-meta">{isUser ? 'You' : 'Twiggy Genie'}</span>

      <div className="message-bubble">{message.content}</div>

      {!isUser && toolCalls.length > 0 && (
        <div className="tool-pills" aria-label="MCP tools executed">
          {toolCalls.map((tc, idx) => (
            <span
              key={`${tc.tool_name}-${idx}`}
              className={`tool-pill ${
                tc.blocked_for_confirmation ? 'blocked' : tc.is_error ? 'error' : ''
              }`}
            >
              MCP: {tc.tool_name}
              {tc.blocked_for_confirmation ? ' (awaiting confirmation)' : tc.is_error ? ' (error)' : ''}
            </span>
          ))}
        </div>
      )}

      {!isUser && restaurants.length > 0 && (
        <div className="inline-results-grid" aria-label="Restaurant results">
          {restaurants.map((rest) => (
            <RestaurantCard
              key={rest.restaurant_id ?? rest.id}
              restaurant={rest}
              disabled={chatBusy}
              onAskForMenu={onAskForMenu}
            />
          ))}
        </div>
      )}

      {!isUser &&
        menuGroups.map((group, gIdx) => (
          <div key={`menu-${gIdx}`} style={{ width: '100%', display: 'flex', flexDirection: 'column', gap: 10 }}>
            {group.restaurant && (
              <div style={{ fontSize: '0.84rem', fontWeight: 700, color: 'var(--text-secondary)' }}>
                Menu — {group.restaurant.name} ({group.items.length} items)
              </div>
            )}
            <div className="inline-results-grid" aria-label="Menu results">
              {group.items.map((item) => (
                <MenuItemCard
                  key={item.menu_item_id ?? item.id}
                  item={item}
                  restaurantName={group.restaurant?.name || ''}
                  disabled={chatBusy}
                  onAskGenieAdd={onAskGenieAdd}
                />
              ))}
            </div>
          </div>
        ))}

      {!isUser && message.requiresConfirmation && message.pendingOrder && (
        <OrderConfirmationCard
          pendingOrder={message.pendingOrder}
          isActivePending={activePendingToken === message.pendingOrder.confirmation_token}
          busy={confirmBusy}
          onConfirm={onConfirmOrder}
          onCancel={onCancelOrder}
        />
      )}

      {!isUser && message.order && (
        <div className="alert success" style={{ width: '100%' }}>
          <div>
            <strong>Order #{message.order.id} Confirmed</strong> — {message.order.restaurant_name} ·{' '}
            {formatINR(message.order.total_amount)}
            <div style={{ fontSize: '0.82rem', marginTop: 2 }}>
              Delivery to: {message.order.delivery_address}
            </div>
          </div>
          <span className={`order-status-pill ${orderStatusInfo.tone}`}>
            {orderStatusInfo.label}
          </span>
        </div>
      )}
    </div>
  );
}
