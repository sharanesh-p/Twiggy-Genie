import React, { createContext, useCallback, useContext, useEffect, useState } from 'react';
import {
  api,
  ApiError,
  getStoredAccessToken,
  setStoredAccessToken,
} from '../services/api';
import {
  getOrCreatePrototypeUserId,
  getStoredActiveSessionId,
  getStoredRecentSessions,
  saveRecentSession,
  setStoredActiveSessionId,
} from '../utils/session';

const AppContext = createContext(null);

function makeMsgId() {
  return `msg_${Date.now()}_${Math.random().toString(36).slice(2, 7)}`;
}

function makeEmptyCart(uid = '') {
  return {
    id: null,
    user_id: uid,
    restaurant_id: null,
    restaurant_name: null,
    restaurant_count: 0,
    is_multi_restaurant: false,
    items: [],
    restaurant_groups: [],
    item_count: 0,
    subtotal_amount: 0,
    delivery_fee: 0,
    tax_amount: 0,
    total_amount: 0,
  };
}

export function AppProvider({ children }) {
  const [prototypeUserId] = useState(() => getOrCreatePrototypeUserId());
  const [authUser, setAuthUser] = useState(null);
  const [authInitialized, setAuthInitialized] = useState(false);
  const [authLoading, setAuthLoading] = useState(false);
  const [authError, setAuthError] = useState(null);
  const userId = authUser?.user_id || prototypeUserId;
  const [sessionId, setSessionIdState] = useState(() => getStoredActiveSessionId());
  const [recentSessions, setRecentSessions] = useState(() => getStoredRecentSessions(userId));
  const [messages, setMessages] = useState([]);
  const [pendingConfirmation, setPendingConfirmation] = useState(null);
  const [isSendingChat, setIsSendingChat] = useState(false);
  const [isConfirmingOrder, setIsConfirmingOrder] = useState(false);
  const [chatError, setChatError] = useState(null);

  const [cart, setCart] = useState(() => makeEmptyCart(userId));
  const [cartLoading, setCartLoading] = useState(false);
  const [cartError, setCartError] = useState(null);

  const [orders, setOrders] = useState([]);
  const [ordersLoading, setOrdersLoading] = useState(false);
  const [ordersError, setOrdersError] = useState(null);
  const [pendingAllergyWarning, setPendingAllergyWarning] = useState(null);
  const [allergyBusy, setAllergyBusy] = useState(false);
  const [allergyNotice, setAllergyNotice] = useState(null);

  const [health, setHealth] = useState({
    backendOnline: null,
    status: 'checking',
    llmConfigured: false,
    llmProvider: '',
    llmModel: null,
    llmError: null,
    mcpConnected: false,
    discoveredTools: [],
    mcpError: null,
  });

  const setSessionId = useCallback((nextId) => {
    setSessionIdState(nextId);
    setStoredActiveSessionId(nextId);
  }, []);

  const refreshHealth = useCallback(async () => {
    try {
      const data = await api.getChatHealth();
      setHealth({
        backendOnline: true,
        status: data.status,
        llmConfigured: Boolean(data.llm_configured),
        llmProvider: data.llm_provider || '',
        llmModel: data.llm_model || null,
        llmError: data.llm_error || null,
        mcpConnected: Boolean(data.mcp_connected),
        discoveredTools: data.discovered_tools || [],
        mcpError: data.mcp_error || null,
      });
    } catch (err) {
      setHealth({
        backendOnline: false,
        status: 'offline',
        llmConfigured: false,
        llmProvider: '',
        llmModel: null,
        llmError: err instanceof ApiError ? err.message : 'Backend unavailable.',
        mcpConnected: false,
        discoveredTools: [],
        mcpError: null,
      });
    }
  }, []);

  const refreshCart = useCallback(async () => {
    if (!getStoredAccessToken()) {
      setCart(makeEmptyCart(userId));
      setCartLoading(false);
      setCartError(null);
      return;
    }
    setCartLoading(true);
    setCartError(null);
    try {
      const data = await api.getCart();
      setCart(data);
    } catch (err) {
      if (err instanceof ApiError && err.status === 401) {
        setStoredAccessToken(null);
        setAuthUser(null);
        setCart(makeEmptyCart(userId));
      } else {
        setCartError(err instanceof Error ? err.message : 'Failed to load cart.');
      }
    } finally {
      setCartLoading(false);
    }
  }, [userId]);

  const refreshOrders = useCallback(async () => {
    if (!getStoredAccessToken()) {
      setOrders([]);
      setOrdersLoading(false);
      setOrdersError(null);
      return;
    }
    setOrdersLoading(true);
    setOrdersError(null);
    try {
      const data = await api.getUserOrders();
      setOrders(Array.isArray(data) ? data : []);
    } catch (err) {
      if (err instanceof ApiError && err.status === 401) {
        setStoredAccessToken(null);
        setAuthUser(null);
        setOrders([]);
      } else {
        setOrdersError(err instanceof Error ? err.message : 'Failed to load orders.');
      }
    } finally {
      setOrdersLoading(false);
    }
  }, []);

  const loadSession = useCallback(
    async (targetSessionId) => {
      if (!targetSessionId || !getStoredAccessToken()) return;
      setChatError(null);
      try {
        // Omit deprecated user_id so backend derives identity strictly from JWT
        const data = await api.getChatSessionHistory(targetSessionId);
        setSessionId(data.session_id);
        setMessages(
          (data.messages || []).map((m, idx) => ({
            id: `hist_${idx}_${m.timestamp}`,
            role: m.role,
            content: m.content,
            toolCalls: [],
          }))
        );
        setPendingConfirmation(
          data.requires_confirmation && data.pending_order
            ? { sessionId: data.session_id, pendingOrder: data.pending_order }
            : null
        );
      } catch (err) {
        if (err instanceof ApiError && (err.status === 404 || err.status === 403)) {
          // Clear stale or cross-user session ID cleanly
          setSessionId(null);
          setMessages([]);
          setPendingConfirmation(null);
          setChatError(
            err.status === 403
              ? 'Previous chat session belonged to a different account. Starting a new session.'
              : 'Previous chat session expired after a backend restart. Starting a new session.'
          );
        } else {
          setChatError(err instanceof Error ? err.message : 'Unable to load conversation.');
        }
      }
    },
    [setSessionId]
  );

  const refreshProfile = useCallback(async () => {
    if (!getStoredAccessToken()) {
      setAuthUser(null);
      setAuthInitialized(true);
      return null;
    }
    try {
      const profile = await api.getMyProfile();
      setAuthUser(profile);
      return profile;
    } catch (err) {
      if (err instanceof ApiError && err.status === 401) {
        setStoredAccessToken(null);
        setAuthUser(null);
        setCart(makeEmptyCart(prototypeUserId));
        setOrders([]);
      }
      return null;
    } finally {
      setAuthInitialized(true);
    }
  }, [prototypeUserId]);

  const clearPrivateState = useCallback(
    (nextUserId) => {
      setSessionId(null);
      setMessages([]);
      setPendingConfirmation(null);
      setChatError(null);
      setCart(makeEmptyCart(nextUserId));
      setCartError(null);
      setOrders([]);
      setOrdersError(null);
      setPendingAllergyWarning(null);
      setAllergyNotice(null);
      setRecentSessions(getStoredRecentSessions(nextUserId));
    },
    [setSessionId]
  );

  const login = useCallback(
    async ({ email, password }) => {
      setAuthLoading(true);
      setAuthError(null);
      try {
        const res = await api.login({ email, password });
        setStoredAccessToken(res.access_token);
        clearPrivateState(res.user.user_id);
        setAuthUser(res.user);
        setAuthInitialized(true);
        return { ok: true, user: res.user };
      } catch (err) {
        const msg = err instanceof Error ? err.message : 'Login failed.';
        setAuthError(msg);
        return { ok: false, error: msg };
      } finally {
        setAuthLoading(false);
      }
    },
    [clearPrivateState]
  );

  const register = useCallback(
    async (payload) => {
      setAuthLoading(true);
      setAuthError(null);
      try {
        const res = await api.register(payload);
        setStoredAccessToken(res.access_token);
        clearPrivateState(res.user.user_id);
        setAuthUser(res.user);
        setAuthInitialized(true);
        return { ok: true, user: res.user };
      } catch (err) {
        const msg = err instanceof Error ? err.message : 'Registration failed.';
        setAuthError(msg);
        return { ok: false, error: msg };
      } finally {
        setAuthLoading(false);
      }
    },
    [clearPrivateState]
  );

  const updateProfile = useCallback(async (payload) => {
    setAuthLoading(true);
    setAuthError(null);
    try {
      const updated = await api.updateMyProfile(payload);
      setAuthUser(updated);
      return { ok: true, user: updated };
    } catch (err) {
      const msg = err instanceof Error ? err.message : 'Profile update failed.';
      setAuthError(msg);
      return { ok: false, error: msg };
    } finally {
      setAuthLoading(false);
    }
  }, []);

  const logout = useCallback(() => {
    setStoredAccessToken(null);
    setAuthUser(null);
    setAuthError(null);
    clearPrivateState(prototypeUserId);
  }, [clearPrivateState, prototypeUserId]);

  useEffect(() => {
    refreshProfile();
  }, [refreshProfile]);

  useEffect(() => {
    refreshCart();
    refreshOrders();
  }, [refreshCart, refreshOrders]);

  useEffect(() => {
    if (authUser?.user_id) {
      refreshHealth();
    }
  }, [authUser?.user_id, refreshHealth]);

  useEffect(() => {
    if (authInitialized && authUser?.user_id && sessionId) {
      loadSession(sessionId);
    }
  }, [authInitialized, authUser?.user_id]); // eslint-disable-line react-hooks/exhaustive-deps

  const startNewChat = useCallback(() => {
    setSessionId(null);
    setMessages([]);
    setPendingConfirmation(null);
    setChatError(null);
  }, [setSessionId]);

  const sendMessage = useCallback(
    async (rawText, options = {}) => {
      const text = (rawText || '').trim();
      if (!text || isSendingChat) return null;

      setChatError(null);
      const userMsg = { id: makeMsgId(), role: 'user', content: text };
      setMessages((prev) => [...prev, userMsg]);
      setIsSendingChat(true);

      try {
        const res = await api.sendChatMessage({
          message: text,
          sessionId,
          deliveryAddress: options.deliveryAddress || null,
          confirmOrder: Boolean(options.confirmOrder),
        });

        setSessionId(res.session_id);
        const updatedRecent = saveRecentSession(userId, res.session_id, text);
        setRecentSessions(updatedRecent);

        const assistantMsg = {
          id: makeMsgId(),
          role: 'assistant',
          content: res.reply,
          toolCalls: res.tool_calls || [],
          requiresConfirmation: Boolean(res.requires_confirmation),
          pendingOrder: res.pending_order || null,
          pendingAllergyWarning: res.pending_allergy_warning || null,
          order: res.order || null,
        };
        setMessages((prev) => [...prev, assistantMsg]);

        if (
          res.pending_allergy_warning?.requires_allergy_acknowledgement &&
          res.pending_allergy_warning?.acknowledgement_token
        ) {
          setPendingAllergyWarning({
            ...res.pending_allergy_warning,
            action: 'add',
            source: 'chat',
            menuItemId: res.pending_allergy_warning.menu_item_id,
            quantity: res.pending_allergy_warning.quantity,
          });
        }

        if (res.requires_confirmation && res.pending_order) {
          setPendingConfirmation({
            sessionId: res.session_id,
            pendingOrder: res.pending_order,
          });
        } else {
          setPendingConfirmation(null);
        }

        const toolNames = new Set((res.tool_calls || []).map((t) => t.tool_name));
        if (
          toolNames.has('add_to_cart') ||
          toolNames.has('update_cart_item') ||
          toolNames.has('remove_cart_item') ||
          toolNames.has('get_cart') ||
          res.order
        ) {
          await refreshCart();
        }
        if (res.order || toolNames.has('place_order')) {
          await refreshOrders();
        }

        return res;
      } catch (err) {
        const msg =
          err instanceof Error
            ? err.message
            : 'Failed to communicate with Twiggy Genie.';
        setChatError(msg);
        return null;
      } finally {
        setIsSendingChat(false);
      }
    },
    [isSendingChat, refreshCart, refreshOrders, sessionId, setSessionId, userId]
  );

  const confirmOrder = useCallback(
    async ({ confirm, deliveryAddress }) => {
      const targetSessionId = pendingConfirmation?.sessionId || sessionId;
      if (!targetSessionId || isConfirmingOrder) return null;

      setChatError(null);
      setIsConfirmingOrder(true);
      try {
        const res = await api.confirmPendingOrder({
          sessionId: targetSessionId,
          confirm,
          deliveryAddress: deliveryAddress || null,
        });

        const assistantMsg = {
          id: makeMsgId(),
          role: 'assistant',
          content: res.reply,
          toolCalls: [],
          requiresConfirmation: Boolean(res.requires_confirmation),
          pendingOrder: res.pending_order || null,
          order: res.order || null,
        };
        setMessages((prev) => [...prev, assistantMsg]);

        if (res.requires_confirmation && res.pending_order) {
          setPendingConfirmation({
            sessionId: res.session_id,
            pendingOrder: res.pending_order,
          });
        } else {
          setPendingConfirmation(null);
        }

        await refreshCart();
        if (res.order) {
          await refreshOrders();
        }
        return res;
      } catch (err) {
        const msg = err instanceof Error ? err.message : 'Order confirmation failed.';
        setChatError(msg);
        return { error: msg };
      } finally {
        setIsConfirmingOrder(false);
      }
    },
    [isConfirmingOrder, pendingConfirmation, refreshCart, refreshOrders, sessionId]
  );

  const addItemDirectly = useCallback(
    async (menuItemId, quantity = 1, allergyAcknowledgementToken = null) => {
      setCartError(null);
      try {
        const updatedCart = await api.addToCart({
          menuItemId,
          quantity,
          allergyAcknowledgementToken,
        });
        setCart(updatedCart);
        setPendingConfirmation(null);
        return { ok: true, cart: updatedCart };
      } catch (err) {
        const status = err instanceof ApiError ? err.status : 0;
        const message = err instanceof Error ? err.message : 'Could not add item to cart.';
        const data = err instanceof ApiError ? err.data : null;
        if (status === 409 && data?.requires_allergy_acknowledgement && data?.acknowledgement_token) {
          setPendingAllergyWarning({
            ...data,
            message,
            action: 'add',
            menuItemId,
            quantity,
          });
          return { ok: false, error: message, status, requiresAllergyAcknowledgement: true };
        }
        if (status === 401) {
          setStoredAccessToken(null);
          setAuthUser(null);
        }
        setCartError(message);
        return { ok: false, error: message, status };
      }
    },
    []
  );

  const updateCartQuantity = useCallback(
    async (cartItemId, quantity, allergyAcknowledgementToken = null) => {
      setCartError(null);
      try {
        const updatedCart = await api.updateCartItem({
          cartItemId,
          quantity,
          allergyAcknowledgementToken,
        });
        setCart(updatedCart);
        setPendingConfirmation(null);
        return { ok: true, cart: updatedCart };
      } catch (err) {
        const status = err instanceof ApiError ? err.status : 0;
        const message = err instanceof Error ? err.message : 'Could not update cart item.';
        const data = err instanceof ApiError ? err.data : null;
        if (status === 409 && data?.requires_allergy_acknowledgement && data?.acknowledgement_token) {
          setPendingAllergyWarning({
            ...data,
            message,
            action: 'update',
            cartItemId,
            quantity,
          });
          return { ok: false, error: message, status, requiresAllergyAcknowledgement: true };
        }
        setCartError(message);
        return { ok: false, error: message };
      }
    },
    []
  );

  const removeCartItem = useCallback(
    async (cartItemId) => {
      setCartError(null);
      try {
        const updatedCart = await api.removeCartItem({ cartItemId });
        setCart(updatedCart);
        setPendingConfirmation(null);
        return { ok: true, cart: updatedCart };
      } catch (err) {
        const message = err instanceof Error ? err.message : 'Could not remove cart item.';
        setCartError(message);
        return { ok: false, error: message };
      }
    },
    []
  );

  const removeRestaurantGroup = useCallback(
    async (restaurantId) => {
      setCartError(null);
      try {
        const updatedCart = await api.removeRestaurantFromCart(restaurantId);
        setCart(updatedCart);
        setPendingConfirmation(null);
        return { ok: true, cart: updatedCart };
      } catch (err) {
        const message =
          err instanceof Error ? err.message : 'Could not remove restaurant items from cart.';
        setCartError(message);
        return { ok: false, error: message };
      }
    },
    []
  );

  const clearCart = useCallback(async () => {
    setCartError(null);
    try {
      const updatedCart = await api.clearCart();
      setCart(updatedCart);
      setPendingConfirmation(null);
      return { ok: true, cart: updatedCart };
    } catch (err) {
      const message = err instanceof Error ? err.message : 'Could not clear cart.';
      setCartError(message);
      return { ok: false, error: message };
    }
  }, []);

  const previewOrder = useCallback(async ({ deliveryAddress }) => {
    setCartError(null);
    try {
      const preview = await api.previewOrder({ deliveryAddress });
      return { ok: true, preview };
    } catch (err) {
      const status = err instanceof ApiError ? err.status : 0;
      const message = err instanceof Error ? err.message : 'Could not preview order.';
      const data = err instanceof ApiError ? err.data : null;
      if (status === 409 && data?.requires_allergy_acknowledgement && data?.acknowledgement_token) {
        setPendingAllergyWarning({
          ...data,
          message,
          action: 'checkout',
        });
        return { ok: false, error: message, requiresAllergyAcknowledgement: true };
      }
      setCartError(message);
      return { ok: false, error: message };
    }
  }, []);

  const confirmHighValuePreview = useCallback(async (confirmationId) => {
    setCartError(null);
    try {
      const preview = await api.confirmHighValuePreview(confirmationId);
      return { ok: true, preview };
    } catch (err) {
      const message =
        err instanceof Error ? err.message : 'Could not confirm high-value order preview.';
      setCartError(message);
      return { ok: false, error: message };
    }
  }, []);

  const placeOrderFromPreview = useCallback(
    async ({ confirmationId, deliveryAddress = null, highValueConfirmationToken = null }) => {
      setCartError(null);
      try {
        const order = await api.placeOrder({
          confirmationId,
          deliveryAddress,
          highValueConfirmationToken,
        });
        await refreshCart();
        await refreshOrders();
        return { ok: true, order };
      } catch (err) {
        const status = err instanceof ApiError ? err.status : 0;
        const message = err instanceof Error ? err.message : 'Could not place order.';
        const data = err instanceof ApiError ? err.data : null;
        if (status === 409 && data?.requires_allergy_acknowledgement && data?.acknowledgement_token) {
          setPendingAllergyWarning({
            ...data,
            message,
            action: 'checkout',
          });
          return { ok: false, error: message, requiresAllergyAcknowledgement: true };
        }
        setCartError(message);
        return { ok: false, error: message };
      }
    },
    [refreshCart, refreshOrders]
  );

  const acknowledgeAllergyWarning = useCallback(async () => {
    const warning = pendingAllergyWarning;
    if (!warning?.acknowledgement_token || allergyBusy) return { ok: false };
    setAllergyBusy(true);
    setCartError(null);
    try {
      await api.confirmAllergyAcknowledgement(warning.acknowledgement_token);
      setPendingAllergyWarning(null);
      setAllergyNotice({
        type: 'success',
        action: warning.action,
        itemName: warning.item_name || 'the dish',
        text:
          warning.action === 'checkout'
            ? `Explicit acknowledgement recorded for '${warning.item_name || 'the dish'}' (for someone who is not allergic). Click Review Order / Confirm to continue checkout.`
            : `Explicit acknowledgement recorded for '${warning.item_name || 'the dish'}' (for someone who is not allergic).`,
      });
      if (warning.action === 'add') {
        const addResult = await addItemDirectly(
          warning.menuItemId,
          warning.quantity,
          warning.acknowledgement_token
        );
        if (warning.source === 'chat') {
          setMessages((prev) => [
            ...prev,
            {
              id: makeMsgId(),
              role: 'assistant',
              content: addResult.ok
                ? `Added ${warning.item_name || 'the item'} (qty ${warning.quantity}) to your cart after your explicit acknowledgement that it is for someone else.`
                : addResult.error || 'Could not add the acknowledged item to your cart.',
              toolCalls: [],
            },
          ]);
        }
        return addResult;
      }
      if (warning.action === 'update') {
        return await updateCartQuantity(
          warning.cartItemId,
          warning.quantity,
          warning.acknowledgement_token
        );
      }
      return { ok: true, acknowledged: true };
    } catch (err) {
      const message =
        err instanceof Error ? err.message : 'Could not record allergy acknowledgement.';
      setCartError(message);
      setPendingAllergyWarning(null);
      return { ok: false, error: message };
    } finally {
      setAllergyBusy(false);
    }
  }, [addItemDirectly, allergyBusy, pendingAllergyWarning, updateCartQuantity]);

  const declineAllergyWarning = useCallback(async () => {
    const warning = pendingAllergyWarning;
    setPendingAllergyWarning(null);
    if (!warning) return { ok: true };
    const existingCartItemId = warning.cart_item_id ?? warning.cartItemId ?? null;
    let res = { ok: true };
    if (existingCartItemId && (warning.action === 'update' || warning.action === 'checkout')) {
      res = await removeCartItem(existingCartItemId);
    }
    setAllergyNotice({
      type: 'info',
      action: warning.action,
      itemName: warning.item_name || 'the item',
      text: existingCartItemId && (warning.action === 'update' || warning.action === 'checkout')
        ? `Removed '${warning.item_name || 'the conflicting item'}' from your cart.`
        : `Cancelled — '${warning.item_name || 'the conflicting item'}' was not added to your cart.`,
    });
    if (warning.source === 'chat') {
      setMessages((prev) => [
        ...prev,
        {
          id: makeMsgId(),
          role: 'assistant',
          content: `Cancelled — ${warning.item_name || 'the conflicting item'} was not added to your cart.`,
          toolCalls: [],
        },
      ]);
    }
    return res;
  }, [pendingAllergyWarning, removeCartItem]);

  const cancelOrder = useCallback(async (orderId) => {
    setOrdersError(null);
    try {
      const updated = await api.cancelOrder(orderId);
      setOrders((prev) => prev.map((o) => (o.id === orderId ? updated : o)));
      return { ok: true, order: updated };
    } catch (err) {
      const message = err instanceof Error ? err.message : 'Could not cancel order.';
      setOrdersError(message);
      return { ok: false, error: message };
    }
  }, []);

  return (
    <AppContext.Provider
      value={{
        userId,
        authUser,
        authInitialized,
        authLoading,
        authError,
        setAuthError,
        login,
        register,
        logout,
        refreshProfile,
        updateProfile,
        sessionId,
        recentSessions,
        messages,
        pendingConfirmation,
        isSendingChat,
        isConfirmingOrder,
        chatError,
        setChatError,
        cart,
        cartLoading,
        cartError,
        setCartError,
        orders,
        ordersLoading,
        ordersError,
        health,
        refreshHealth,
        refreshCart,
        refreshOrders,
        startNewChat,
        loadSession,
        sendMessage,
        confirmOrder,
        addItemDirectly,
        updateCartQuantity,
        removeCartItem,
        removeRestaurantGroup,
        clearCart,
        previewOrder,
        confirmHighValuePreview,
        placeOrderFromPreview,
        cancelOrder,
        pendingAllergyWarning,
        allergyBusy,
        allergyNotice,
        setAllergyNotice,
        acknowledgeAllergyWarning,
        declineAllergyWarning,
      }}
    >
      {children}
    </AppContext.Provider>
  );
}

export function useApp() {
  const ctx = useContext(AppContext);
  if (!ctx) {
    throw new Error('useApp must be used inside AppProvider');
  }
  return ctx;
}
