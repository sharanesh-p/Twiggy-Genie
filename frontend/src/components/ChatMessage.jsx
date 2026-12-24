import React from 'react';
import { formatINR, formatOrderStatus } from '../utils/formatters';
import { FoodResultCard } from './FoodResultCard';
import { MarkdownContent } from './MarkdownContent';
import { MenuItemCard } from './MenuItemCard';
import { OrderConfirmationCard } from './OrderConfirmationCard';
import { RestaurantCard } from './RestaurantCard';

function sortFoodItemsByAvailability(items) {
  return [...items].sort((a, b) => {
    const restA = a.restaurant_is_available !== false ? 0 : 1;
    const restB = b.restaurant_is_available !== false ? 0 : 1;
    if (restA !== restB) return restA - restB;
    const itemA = a.is_available ? 0 : 1;
    const itemB = b.is_available ? 0 : 1;
    return itemA - itemB;
  });
}

function sortRestaurantsByAvailability(restaurants) {
  return [...restaurants].sort((a, b) => {
    const availA = a.is_available && a.is_open !== false ? 0 : 1;
    const availB = b.is_available && b.is_open !== false ? 0 : 1;
    return availA - availB;
  });
}

const CONTRADICTORY_EMPTY_REGEX =
  /\b(no\s+restaurants?\s+(were\s+)?found|couldn['’]?t\s+find\s+any\s+restaurants?|no\s+matching\s+restaurants?|0\s+restaurants?\s+found|no\s+dishes?\s+(were\s+)?found|couldn['’]?t\s+find\s+any\s+dishes?)\b/i;

function sanitizeContradictoryEmptyMessage(content, { hasMatchingItems, hasRestaurants }) {
  if (!content || (!hasMatchingItems && !hasRestaurants)) {
    return content;
  }
  const lines = String(content).split(/\n+/);
  const kept = [];
  for (const line of lines) {
    // Split line into sentences so useful non-contradictory explanations are kept
    const sentences = line.match(/[^.!?]+[.!?]*/g) || [line];
    const filteredSentences = sentences.filter((s) => !CONTRADICTORY_EMPTY_REGEX.test(s.trim()));
    const joined = filteredSentences.join(' ').trim();
    if (joined) kept.push(joined);
  }
  if (kept.length > 0) {
    return kept.join('\n\n');
  }
  return hasMatchingItems
    ? 'Here are the matching dishes I found:'
    : 'Here are the matching restaurants I found:';
}

export function ChatMessage({
  message,
  activePendingToken,
  onAskForMenu,
  onAskGenieAdd,
  onDirectAdd,
  onConfirmOrder,
  onCancelOrder,
  confirmBusy,
  chatBusy,
  showToolDebug = false,
}) {
  const isUser = message.role === 'user';
  const toolCalls = message.toolCalls || [];

  // Extract structured tool results returned by MCP tools
  const matchingItems = [];
  const restaurants = [];
  const menuGroups = [];
  const trackedOrders = [];

  for (const tc of toolCalls) {
    if (tc.is_error || !tc.result) continue;
    if (tc.tool_name === 'search_restaurants') {
      if (Array.isArray(tc.result.matching_items) && tc.result.matching_items.length > 0) {
        matchingItems.push(...tc.result.matching_items);
      } else if (Array.isArray(tc.result.restaurants)) {
        restaurants.push(...tc.result.restaurants);
      }
    }
    if (
      (tc.tool_name === 'get_menu' || tc.tool_name === 'get_restaurant_menu') &&
      Array.isArray(tc.result.menu_items)
    ) {
      menuGroups.push({
        restaurant: tc.result.restaurant,
        items: tc.result.menu_items,
      });
    }
    if (
      (tc.tool_name === 'track_order' || tc.tool_name === 'cancel_order') &&
      tc.result.order &&
      !message.order
    ) {
      trackedOrders.push(tc.result.order);
    }
  }

  const sortedMatchingItems = sortFoodItemsByAvailability(matchingItems);
  const availableFoodItems = sortedMatchingItems.filter(
    (item) => item.restaurant_is_available !== false
  );
  const unavailableFoodItems = sortedMatchingItems.filter(
    (item) => item.restaurant_is_available === false
  );
  const sortedRestaurants = sortRestaurantsByAvailability(restaurants);
  const displayContent = isUser
    ? message.content
    : sanitizeContradictoryEmptyMessage(message.content, {
        hasMatchingItems: sortedMatchingItems.length > 0,
        hasRestaurants: sortedRestaurants.length > 0,
      });

  const orderStatusInfo = message.order ? formatOrderStatus(message.order.order_status) : null;

  return (
    <div className={`message-row ${isUser ? 'user' : 'assistant'}`}>
      <span className="message-meta">{isUser ? 'You' : 'Twiggy Genie'}</span>

      <div className="message-bubble">
        {isUser ? displayContent : <MarkdownContent content={displayContent} />}
      </div>

      {!isUser && showToolDebug && toolCalls.length > 0 && (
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

      {!isUser && availableFoodItems.length > 0 && (
        <div className="food-results-section" aria-label="Matching available food results">
          <div className="food-section-heading">Available Now</div>
          <div className="inline-results-grid">
            {availableFoodItems.map((item) => (
              <FoodResultCard
                key={`${item.restaurant_id}-${item.menu_item_id}`}
                item={item}
                disabled={chatBusy}
                onDirectAdd={onDirectAdd}
              />
            ))}
          </div>
        </div>
      )}

      {!isUser && unavailableFoodItems.length > 0 && (
        <div className="food-results-section" aria-label="Matching unavailable restaurant results">
          <div className="food-section-heading muted">Currently Unavailable Restaurants</div>
          <div className="inline-results-grid">
            {unavailableFoodItems.map((item) => (
              <FoodResultCard
                key={`${item.restaurant_id}-${item.menu_item_id}`}
                item={item}
                disabled={chatBusy}
                onDirectAdd={onDirectAdd}
              />
            ))}
          </div>
        </div>
      )}

      {!isUser && sortedRestaurants.length > 0 && (
        <div className="inline-results-grid" aria-label="Restaurant results">
          {sortedRestaurants.map((rest) => (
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
        menuGroups.map((group, gIdx) => {
          const restaurantOpen = group.restaurant?.is_available !== false;
          const sortedMenuItems = [...group.items].sort(
            (a, b) => (a.is_available ? 0 : 1) - (b.is_available ? 0 : 1)
          );
          return (
            <div key={`menu-${gIdx}`} style={{ width: '100%', display: 'flex', flexDirection: 'column', gap: 10 }}>
              {group.restaurant && (
                <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
                  <span style={{ fontSize: '0.84rem', fontWeight: 700, color: 'var(--text-secondary)' }}>
                    Menu — {group.restaurant.name} ({group.items.length} items)
                  </span>
                  <span className={`avail-badge ${restaurantOpen ? 'open' : 'closed'}`}>
                    {restaurantOpen ? 'Open' : 'Unavailable'}
                  </span>
                </div>
              )}
              <div className="inline-results-grid" aria-label="Menu results">
                {sortedMenuItems.map((item) => (
                  <MenuItemCard
                    key={item.menu_item_id ?? item.id}
                    item={item}
                    restaurantName={group.restaurant?.name || ''}
                    disabled={chatBusy || !restaurantOpen}
                    onDirectAdd={onDirectAdd ? (id) => onDirectAdd(id, 1) : undefined}
                    onAskGenieAdd={onAskGenieAdd}
                  />
                ))}
              </div>
            </div>
          );
        })}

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

      {!isUser &&
        trackedOrders.map((ord) => {
          const info = formatOrderStatus(ord.order_status);
          return (
            <div key={`tracked-${ord.id}`} className="card card-body" style={{ width: '100%' }}>
              <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 10, flexWrap: 'wrap' }}>
                <div>
                  <strong>Order #{ord.id}</strong> — {ord.restaurant_name} ·{' '}
                  {formatINR(ord.total_amount)}
                  <div style={{ fontSize: '0.82rem', color: 'var(--text-secondary)', marginTop: 2 }}>
                    Delivery to: {ord.delivery_address}
                  </div>
                </div>
                <span className={`order-status-pill ${info.tone}`}>{info.label}</span>
              </div>
            </div>
          );
        })}
    </div>
  );
}
