/**
 * Central HTTP client for Twiggy Commerce Backend & AI Chat APIs.
 * Reads base URL from VITE_API_BASE_URL (falling back to localhost only in dev mode).
 */

const RAW_BASE_URL =
  import.meta.env.VITE_API_BASE_URL || (import.meta.env.DEV ? 'http://localhost:8000' : '');
export const API_BASE_URL = RAW_BASE_URL.replace(/\/+$/, '');

const ACCESS_TOKEN_KEY = 'twiggy_genie_access_token';

export function getStoredAccessToken() {
  try {
    return window.localStorage.getItem(ACCESS_TOKEN_KEY) || null;
  } catch {
    return null;
  }
}

export function setStoredAccessToken(token) {
  try {
    if (token) {
      window.localStorage.setItem(ACCESS_TOKEN_KEY, token);
    } else {
      window.localStorage.removeItem(ACCESS_TOKEN_KEY);
    }
  } catch {
    // Ignore storage errors in restricted contexts
  }
}

export class ApiError extends Error {
  constructor(message, status = 0, kind = 'api', data = null) {
    super(message);
    this.name = 'ApiError';
    this.status = status;
    this.kind = kind; // 'network' | 'config' | 'session' | 'validation' | 'api'
    this.data = data;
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
  const DEFAULT_TIMEOUT_MS = 15000;
  const url = `${API_BASE_URL}${path}`;
  const { headers: customHeaders, signal: customSignal, timeoutMs: customTimeoutMs, token: customToken, ...fetchOptions } = options;
  const token = customToken ?? getStoredAccessToken();
  const timeoutMs = customTimeoutMs ?? DEFAULT_TIMEOUT_MS;
  const controller = !customSignal && typeof AbortController !== 'undefined' ? new AbortController() : null;
  const timeoutId =
    controller && timeoutMs > 0 ? setTimeout(() => controller.abort(), timeoutMs) : null;

  const config = {
    ...fetchOptions,
    headers: {
      'Content-Type': 'application/json',
      ...(token ? { Authorization: `Bearer ${token}` } : {}),
      ...(customHeaders || {}),
    },
    ...(customSignal ? { signal: customSignal } : controller ? { signal: controller.signal } : {}),
  };

  let response;
  try {
    response = await fetch(url, config);
  } catch (err) {
    if (err && err.name === 'AbortError') {
      throw new ApiError(
        'The request timed out. Please check your connection and try again.',
        0,
        'timeout'
      );
    }
    throw new ApiError(
      'Unable to reach the Twiggy Commerce Backend. Please verify the backend server is running.',
      0,
      'network'
    );
  } finally {
    if (timeoutId) clearTimeout(timeoutId);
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
  } else if (response.status === 401) {
    kind = 'auth';
  } else if (response.status === 403 || response.status === 404) {
    kind = 'session';
  } else if (response.status === 400 || response.status === 422) {
    kind = 'validation';
  }

  throw new ApiError(detail, response.status, kind, payload);
}

export const api = {
  // Health & AI Chat
  getChatHealth() {
    return request('/api/chat/health');
  },

  sendChatMessage({ userId = null, message, sessionId = null, deliveryAddress = null, confirmOrder = false }) {
    const body = {
      message,
      confirm_order: confirmOrder,
    };
    if (userId) body.user_id = userId;
    if (sessionId) body.session_id = sessionId;
    if (deliveryAddress) body.delivery_address = deliveryAddress;
    return request('/api/chat', {
      method: 'POST',
      body: JSON.stringify(body),
    });
  },

  confirmPendingOrder({ sessionId, userId = null, confirm, deliveryAddress = null }) {
    const body = {
      session_id: sessionId,
      confirm,
    };
    if (userId) body.user_id = userId;
    if (deliveryAddress) body.delivery_address = deliveryAddress;
    return request('/api/chat/confirm', {
      method: 'POST',
      body: JSON.stringify(body),
    });
  },

  getChatSessionHistory(sessionId, userId = null) {
    const qs = userId ? `?${new URLSearchParams({ user_id: userId }).toString()}` : '';
    return request(`/api/chat/sessions/${encodeURIComponent(sessionId)}${qs}`);
  },

  getPreferenceCatalog({ search = '', diet = '', excludeAllergens = [] } = {}) {
    const params = new URLSearchParams();
    if (search) params.set('search', search);
    if (diet) params.set('diet', diet);
    if (Array.isArray(excludeAllergens) && excludeAllergens.length > 0) {
      params.set('exclude_allergens', excludeAllergens.join(','));
    }
    const query = params.toString();
    return request(`/api/preferences/catalog${query ? `?${query}` : ''}`);
  },

  getRecommendations({ limitDishes = 24, limitRestaurants = 12 } = {}) {
    const params = new URLSearchParams({
      limit_dishes: String(limitDishes),
      limit_restaurants: String(limitRestaurants),
    });
    return request(`/api/restaurants/recommendations?${params.toString()}`);
  },

  // Restaurants & Menus
  listRestaurants({
    cuisine = '',
    location = '',
    city = '',
    search = '',
    isAvailable = null,
    isOpen = null,
    isVegetarian = null,
    vegType = '',
    minPrice = null,
    maxPrice = null,
    minRating = null,
    maxEta = null,
    originLat = null,
    originLng = null,
    limit = null,
    offset = 0,
  } = {}) {
    const params = new URLSearchParams();
    if (cuisine) params.set('cuisine', cuisine);
    if (location) params.set('location', location);
    if (city) params.set('city', city);
    if (search) params.set('search', search);
    if (isAvailable !== null) params.set('is_available', String(isAvailable));
    if (isOpen !== null) params.set('is_open', String(isOpen));
    if (isVegetarian !== null) params.set('is_vegetarian', String(isVegetarian));
    if (vegType) params.set('veg_type', vegType);
    if (minPrice !== null && minPrice !== '') params.set('min_price', String(minPrice));
    if (maxPrice !== null && maxPrice !== '') params.set('max_price', String(maxPrice));
    if (minRating !== null && minRating !== '') params.set('min_rating', String(minRating));
    if (maxEta !== null && maxEta !== '') params.set('max_eta', String(maxEta));
    if (originLat !== null && originLng !== null) {
      params.set('origin_lat', String(originLat));
      params.set('origin_lng', String(originLng));
    }
    if (limit !== null) params.set('limit', String(limit));
    if (offset > 0) params.set('offset', String(offset));
    const query = params.toString();
    return request(`/api/restaurants${query ? `?${query}` : ''}`);
  },

  getRestaurantDetails(restaurantId) {
    return request(`/api/restaurants/${restaurantId}`);
  },

  searchFoodItems({
    query,
    cuisine = '',
    location = '',
    city = '',
    isVegetarian = null,
    vegType = '',
    minPrice = null,
    maxPrice = null,
    minRating = null,
    maxEta = null,
    originLat = null,
    originLng = null,
    jainFriendly = null,
    excludeAllergens = [],
  } = {}) {
    const params = new URLSearchParams();
    params.set('query', query);
    if (cuisine) params.set('cuisine', cuisine);
    if (location) params.set('location', location);
    if (city) params.set('city', city);
    if (isVegetarian !== null) params.set('is_vegetarian', String(isVegetarian));
    if (vegType) params.set('veg_type', vegType);
    if (minPrice !== null && minPrice !== '') params.set('min_price', String(minPrice));
    if (maxPrice !== null && maxPrice !== '') params.set('max_price', String(maxPrice));
    if (minRating !== null && minRating !== '') params.set('min_rating', String(minRating));
    if (maxEta !== null && maxEta !== '') params.set('max_eta', String(maxEta));
    if (originLat !== null && originLng !== null) {
      params.set('origin_lat', String(originLat));
      params.set('origin_lng', String(originLng));
    }
    if (jainFriendly !== null) params.set('jain_friendly', String(jainFriendly));
    if (Array.isArray(excludeAllergens) && excludeAllergens.length > 0) {
      params.set('exclude_allergens', excludeAllergens.join(','));
    }
    return request(`/api/restaurants/food-search?${params.toString()}`);
  },

  getRestaurantMenu(
    restaurantId,
    {
      isVegetarian = null,
      vegType = '',
      jainFriendly = null,
      minPrice = null,
      maxPrice = null,
      maxSpiceLevel = null,
      isAvailable = null,
    } = {}
  ) {
    const params = new URLSearchParams();
    if (isVegetarian !== null) params.set('is_vegetarian', String(isVegetarian));
    if (vegType) params.set('veg_type', vegType);
    if (jainFriendly !== null) params.set('jain_friendly', String(jainFriendly));
    if (minPrice !== null && minPrice !== '') params.set('min_price', String(minPrice));
    if (maxPrice !== null && maxPrice !== '') params.set('max_price', String(maxPrice));
    if (maxSpiceLevel !== null && maxSpiceLevel !== '') params.set('max_spice_level', String(maxSpiceLevel));
    if (isAvailable !== null) params.set('is_available', String(isAvailable));
    const query = params.toString();
    return request(`/api/restaurants/${restaurantId}/menu${query ? `?${query}` : ''}`);
  },

  // Authenticated Cart (identity derived strictly from JWT Bearer token)
  getCart() {
    return request('/api/cart/me');
  },

  clearCart() {
    return request('/api/cart/me', { method: 'DELETE' });
  },

  addToCart({ menuItemId, quantity, restaurantId = null, allergyAcknowledgementToken = null }) {
    const body = {
      menu_item_id: menuItemId,
      quantity,
    };
    if (restaurantId) {
      body.restaurant_id = restaurantId;
    }
    if (allergyAcknowledgementToken) {
      body.allergy_acknowledgement_token = allergyAcknowledgementToken;
    }
    return request('/api/cart/items', {
      method: 'POST',
      body: JSON.stringify(body),
    });
  },

  updateCartItem({ cartItemId, quantity, allergyAcknowledgementToken = null }) {
    const body = { quantity };
    if (allergyAcknowledgementToken) {
      body.allergy_acknowledgement_token = allergyAcknowledgementToken;
    }
    return request(`/api/cart/items/${cartItemId}`, {
      method: 'PATCH',
      body: JSON.stringify(body),
    });
  },

  confirmAllergyAcknowledgement(token) {
    return request(`/api/cart/allergy-acknowledgements/${encodeURIComponent(token)}/confirm`, {
      method: 'POST',
    });
  },

  removeCartItem({ cartItemId }) {
    return request(`/api/cart/items/${cartItemId}`, {
      method: 'DELETE',
    });
  },

  removeRestaurantFromCart(restaurantId) {
    return request(`/api/cart/restaurants/${encodeURIComponent(restaurantId)}`, {
      method: 'DELETE',
    });
  },

  // Authenticated Orders, Preview-Confirmation & Lifecycle Simulator
  previewOrder({ deliveryAddress, originLat = null, originLng = null }) {
    const body = { delivery_address: deliveryAddress };
    if (originLat !== null && originLng !== null) {
      body.origin_lat = originLat;
      body.origin_lng = originLng;
    }
    return request('/api/orders/preview', {
      method: 'POST',
      body: JSON.stringify(body),
    });
  },

  confirmHighValuePreview(confirmationId) {
    return request(`/api/orders/preview/${encodeURIComponent(confirmationId)}/confirm-high-value`, {
      method: 'POST',
    });
  },

  placeOrder({ confirmationId, deliveryAddress = null, highValueConfirmationToken = null }) {
    const body = { confirmation_id: confirmationId };
    if (deliveryAddress) body.delivery_address = deliveryAddress;
    if (highValueConfirmationToken) {
      body.high_value_confirmation_token = highValueConfirmationToken;
    }
    return request('/api/orders', {
      method: 'POST',
      body: JSON.stringify(body),
    });
  },

  getUserOrders() {
    return request('/api/orders/me');
  },

  getOrderDetails(orderId) {
    return request(`/api/orders/${orderId}`);
  },

  cancelOrder(orderId, note = null) {
    return request(`/api/orders/${orderId}/cancel`, {
      method: 'POST',
      body: JSON.stringify(note ? { note } : {}),
    });
  },

  // Authentication & User Profiles (M1)
  register({
    email,
    password,
    fullName = null,
    city = '',
    deliveryAddress = null,
    diet = 'veg',
    allergens = [],
    foodPreferences = [],
    defaultBudget = null,
  }) {
    const body = {
      email,
      password,
      city,
      diet,
      allergens,
      food_preferences: foodPreferences,
    };
    if (fullName) body.full_name = fullName;
    if (deliveryAddress) body.delivery_address = deliveryAddress;
    if (defaultBudget !== null && defaultBudget !== '') body.default_budget = Number(defaultBudget);
    return request('/api/auth/register', {
      method: 'POST',
      body: JSON.stringify(body),
    });
  },

  login({ email, password }) {
    return request('/api/auth/login', {
      method: 'POST',
      body: JSON.stringify({ email, password }),
    });
  },

  getMyProfile() {
    return request('/api/users/me');
  },

  updateMyProfile({
    fullName,
    city,
    deliveryAddress,
    latitude,
    longitude,
    diet,
    allergens,
    foodPreferences,
    defaultBudget,
    onboardingCompleted,
    onboardingStep,
  }) {
    const body = {};
    if (fullName !== undefined) body.full_name = fullName || null;
    if (city !== undefined) body.city = city;
    if (deliveryAddress !== undefined) body.delivery_address = deliveryAddress || null;
    if (latitude !== undefined && longitude !== undefined) {
      body.latitude = latitude;
      body.longitude = longitude;
    }
    if (diet !== undefined) body.diet = diet;
    if (allergens !== undefined) body.allergens = allergens;
    if (foodPreferences !== undefined) body.food_preferences = foodPreferences;
    if (defaultBudget !== undefined) {
      body.default_budget = defaultBudget === '' || defaultBudget === null ? null : Number(defaultBudget);
    }
    if (onboardingCompleted !== undefined) body.onboarding_completed = onboardingCompleted;
    if (onboardingStep !== undefined) body.onboarding_step = onboardingStep;
    return request('/api/users/me', {
      method: 'PATCH',
      body: JSON.stringify(body),
    });
  },
};
