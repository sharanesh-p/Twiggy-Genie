/**
 * Central HTTP client for Twiggy Commerce Backend & AI Chat APIs.
 * Reads base URL from VITE_API_BASE_URL (falling back to localhost only in dev mode).
 */

const RAW_BASE_URL =
  import.meta.env.VITE_API_BASE_URL || (import.meta.env.DEV ? 'http://localhost:8000' : '');
export const API_BASE_URL = RAW_BASE_URL.replace(/\/+$/, '');

export class ApiError extends Error {
  constructor(message, status = 0, kind = 'api') {
    super(message);
    this.name = 'ApiError';
    this.status = status;
    this.kind = kind; // 'network' | 'config' | 'session' | 'validation' | 'api'
  }
}

async function request(path, options = {}) {
  if (!API_BASE_URL) {
    throw new ApiError(
      'Frontend VITE_API_BASE_URL is not configured for production.',
      0,
      'config'
    );
  }
  const url = `${API_BASE_URL}${path}`;
  const config = {
    headers: {
      'Content-Type': 'application/json',
      ...(options.headers || {}),
    },
    ...options,
  };

  let response;
  try {
    response = await fetch(url, config);
  } catch {
    throw new ApiError(
      'Unable to reach the Twiggy Commerce Backend. Please verify the backend server is running.',
      0,
      'network'
    );
  }

  let payload = null;
  try {
    payload = await response.json();
  } catch {
    payload = null;
  }

  if (response.ok) {
    return payload;
  }

  let detail = `Request failed (HTTP ${response.status}).`;
  if (payload && typeof payload.detail === 'string') {
    detail = payload.detail;
  } else if (payload && Array.isArray(payload.detail) && payload.detail.length > 0) {
    const first = payload.detail[0];
    detail = first?.msg ? `${first.loc?.slice(-1)[0] || 'Input'}: ${first.msg}` : detail;
  }

  let kind = 'api';
  if (response.status === 503) {
    kind = 'config';
  } else if (response.status === 403 || response.status === 404) {
    kind = 'session';
  } else if (response.status === 400 || response.status === 422) {
    kind = 'validation';
  }

  throw new ApiError(detail, response.status, kind);
}

export const api = {
  // Health & AI Chat
  getChatHealth() {
    return request('/api/chat/health');
  },

  sendChatMessage({ userId, message, sessionId = null, deliveryAddress = null, confirmOrder = false }) {
    const body = {
      user_id: userId,
      message,
      confirm_order: confirmOrder,
    };
    if (sessionId) body.session_id = sessionId;
    if (deliveryAddress) body.delivery_address = deliveryAddress;
    return request('/api/chat', {
      method: 'POST',
      body: JSON.stringify(body),
    });
  },

  confirmPendingOrder({ sessionId, userId, confirm, deliveryAddress = null }) {
    const body = {
      session_id: sessionId,
      user_id: userId,
      confirm,
    };
    if (deliveryAddress) body.delivery_address = deliveryAddress;
    return request('/api/chat/confirm', {
      method: 'POST',
      body: JSON.stringify(body),
    });
  },

  getChatSessionHistory(sessionId, userId) {
    const qs = new URLSearchParams({ user_id: userId });
    return request(`/api/chat/sessions/${encodeURIComponent(sessionId)}?${qs.toString()}`);
  },

  // Restaurants & Menus
  listRestaurants({ cuisine = '', location = '', search = '', isAvailable = null } = {}) {
    const params = new URLSearchParams();
    if (cuisine) params.set('cuisine', cuisine);
    if (location) params.set('location', location);
    if (search) params.set('search', search);
    if (isAvailable !== null) params.set('is_available', String(isAvailable));
    const query = params.toString();
    return request(`/api/restaurants${query ? `?${query}` : ''}`);
  },

  getRestaurantDetails(restaurantId) {
    return request(`/api/restaurants/${restaurantId}`);
  },

  getRestaurantMenu(restaurantId, { isVegetarian = null } = {}) {
    const params = new URLSearchParams();
    if (isVegetarian !== null) params.set('is_vegetarian', String(isVegetarian));
    const query = params.toString();
    return request(`/api/restaurants/${restaurantId}/menu${query ? `?${query}` : ''}`);
  },

  // Cart
  getCart(userId) {
    return request(`/api/cart/${encodeURIComponent(userId)}`);
  },

  addToCart({ userId, menuItemId, quantity }) {
    return request('/api/cart/items', {
      method: 'POST',
      body: JSON.stringify({
        user_id: userId,
        menu_item_id: menuItemId,
        quantity,
      }),
    });
  },

  updateCartItem({ cartItemId, userId, quantity }) {
    return request(`/api/cart/items/${cartItemId}`, {
      method: 'PATCH',
      body: JSON.stringify({
        user_id: userId,
        quantity,
      }),
    });
  },

  removeCartItem({ cartItemId, userId }) {
    const qs = new URLSearchParams({ user_id: userId });
    return request(`/api/cart/items/${cartItemId}?${qs.toString()}`, {
      method: 'DELETE',
    });
  },

  // Orders
  getUserOrders(userId) {
    return request(`/api/orders/user/${encodeURIComponent(userId)}`);
  },

  getOrderDetails(orderId, userId) {
    const qs = new URLSearchParams({ user_id: userId });
    return request(`/api/orders/${orderId}?${qs.toString()}`);
  },
};
