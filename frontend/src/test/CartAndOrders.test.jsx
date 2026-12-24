import React from 'react';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import App from '../App';

function jsonResponse(body, status = 200) {
  return Promise.resolve({
    ok: status >= 200 && status < 300,
    status,
    json: () => Promise.resolve(body),
  });
}

const ONBOARDED_USER = {
  user_id: 'usr_m74',
  email: 'm74@example.com',
  full_name: 'Meera Nair',
  diet: 'veg',
  allergens: [],
  city: 'Bengaluru',
  delivery_address: '42 MG Road, Indiranagar, Bengaluru',
  is_eval: false,
  onboarding_completed: true,
  onboarding_step: 4,
};

describe('M7.4 CartPage, High-Value Two-Step Confirmation, Clear Cart, and OrdersPage', () => {
  beforeEach(() => {
    window.localStorage.clear();
    window.sessionStorage.clear();
    window.localStorage.setItem('twiggy_genie_access_token', 'jwt_m74');
    vi.restoreAllMocks();
  });

  it('supports high-value (> ₹2,000) two-step preview confirmation, clear cart, and item breakdown', async () => {
    let cart = {
      id: 7,
      user_id: 'usr_m74',
      restaurant_id: 1,
      restaurant_name: 'Dosa Darbar',
      items: [
        {
          id: 11,
          menu_item_id: 101,
          item_name: 'Masala Dosa Platter',
          is_vegetarian: true,
          veg_type: 'veg',
          quantity: 1,
          unit_price: 2500,
          subtotal: 2500,
        },
      ],
      item_count: 1,
      total_amount: 2500,
    };
    const postedOrders = [];
    let hvCalled = false;

    globalThis.fetch = vi.fn(async (url, opts = {}) => {
      const s = String(url);
      if (s.includes('/api/users/me')) return jsonResponse(ONBOARDED_USER);
      if (s.includes('/api/chat/health')) {
        return jsonResponse({ status: 'ok', llm_configured: true, mcp_connected: true, discovered_tools: [] });
      }
      if (s.includes('/api/orders/me')) return jsonResponse([]);
      if (s.includes('/api/cart/me') && opts.method === 'DELETE') {
        cart = { id: 7, user_id: 'usr_m74', restaurant_id: null, restaurant_name: null, items: [], item_count: 0, total_amount: 0 };
        return jsonResponse(cart);
      }
      if (s.includes('/api/cart/me')) return jsonResponse(cart);
      if (s.includes('/api/orders/preview/conf_hv_123/confirm-high-value') && opts.method === 'POST') {
        hvCalled = true;
        return jsonResponse({
          confirmation_id: 'conf_hv_123',
          user_id: 'usr_m74',
          restaurant_id: 1,
          restaurant_name: 'Dosa Darbar',
          items: [{ menu_item_id: 101, item_name: 'Masala Dosa Platter', quantity: 1, unit_price: 2500, subtotal: 2500 }],
          item_count: 1,
          total_amount: 2500,
          delivery_address: '42 MG Road, Indiranagar, Bengaluru',
          high_value_confirmation_required: true,
          high_value_confirmed: true,
          high_value_confirmation_token: 'hv_tok_abc123',
        });
      }
      if (s.includes('/api/orders/preview') && opts.method === 'POST') {
        return jsonResponse({
          confirmation_id: 'conf_hv_123',
          user_id: 'usr_m74',
          restaurant_id: 1,
          restaurant_name: 'Dosa Darbar',
          items: [{ menu_item_id: 101, item_name: 'Masala Dosa Platter', quantity: 1, unit_price: 2500, subtotal: 2500 }],
          item_count: 1,
          total_amount: 2500,
          delivery_address: '42 MG Road, Indiranagar, Bengaluru',
          estimated_eta_minutes: 28,
          eta_source: 'city_center_estimate',
          high_value_confirmation_required: true,
          high_value_confirmed: false,
          high_value_confirmation_token: null,
        });
      }
      if (s.endsWith('/api/orders') && opts.method === 'POST') {
        const body = JSON.parse(opts.body || '{}');
        postedOrders.push(body);
        cart = { id: 7, user_id: 'usr_m74', restaurant_id: null, restaurant_name: null, items: [], item_count: 0, total_amount: 0 };
        return jsonResponse({ id: 55, order_status: 'PLACED', total_amount: 2500 }, 201);
      }
      return jsonResponse({});
    });

    window.history.pushState({}, '', '/cart');
    render(<App />);

    expect(await screen.findByText('Masala Dosa Platter')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /Clear Cart/i })).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: /Preview Order/i }));
    expect(await screen.findByText(/Two separate explicit confirmations are required/i)).toBeInTheDocument();
    expect(screen.getByText(/1 × Masala Dosa Platter/i)).toBeInTheDocument();

    // Step 1 of 2
    fireEvent.click(screen.getByRole('button', { name: /Confirm High-Value Order \(1\/2\)/i }));
    await waitFor(() => expect(hvCalled).toBe(true));
    expect(postedOrders).toHaveLength(0);

    // Step 2 of 2
    fireEvent.click(await screen.findByRole('button', { name: /Confirm & Place Order \(2\/2\)/i }));
    await waitFor(() => expect(postedOrders).toHaveLength(1));
    expect(postedOrders[0].confirmation_id).toBe('conf_hv_123');
    expect(postedOrders[0].high_value_confirmation_token).toBe('hv_tok_abc123');
    expect(await screen.findByText(/Order #55 placed \(PLACED\)/i)).toBeInTheDocument();
  });

  it('clears the cart cleanly and renders order cancellation only for eligible orders', async () => {
    let cart = {
      id: 8,
      user_id: 'usr_m74',
      restaurant_id: 1,
      restaurant_name: 'Dosa Darbar',
      items: [
        {
          id: 12,
          menu_item_id: 102,
          item_name: 'Idli Vada',
          is_vegetarian: true,
          veg_type: 'veg',
          quantity: 2,
          unit_price: 120,
          subtotal: 240,
        },
      ],
      item_count: 2,
      total_amount: 240,
    };

    let orders = [
      {
        id: 101,
        restaurant_name: 'Dosa Darbar',
        order_status: 'PLACED',
        total_amount: 240,
        delivery_address: '42 MG Road, Bengaluru',
        created_at: '2026-12-24T12:00:00Z',
        items: [{ id: 1, item_name: 'Idli Vada', quantity: 2, unit_price: 120, subtotal: 240 }],
        status_history: [{ status: 'PLACED' }],
      },
      {
        id: 102,
        restaurant_name: 'Dosa Darbar',
        order_status: 'PREPARING',
        total_amount: 120,
        delivery_address: '42 MG Road, Bengaluru',
        created_at: '2026-12-24T11:30:00Z',
        items: [{ id: 2, item_name: 'Filter Coffee', quantity: 1, unit_price: 120, subtotal: 120 }],
        status_history: [{ status: 'PLACED' }, { status: 'ACCEPTED' }, { status: 'PREPARING' }],
      },
    ];

    globalThis.fetch = vi.fn(async (url, opts = {}) => {
      const s = String(url);
      if (s.includes('/api/users/me')) return jsonResponse(ONBOARDED_USER);
      if (s.includes('/api/chat/health')) {
        return jsonResponse({ status: 'ok', llm_configured: true, mcp_connected: true, discovered_tools: [] });
      }
      if (s.includes('/api/cart/me') && opts.method === 'DELETE') {
        cart = { id: 8, user_id: 'usr_m74', restaurant_id: null, restaurant_name: null, items: [], item_count: 0, total_amount: 0 };
        return jsonResponse(cart);
      }
      if (s.includes('/api/cart/me')) return jsonResponse(cart);
      if (s.includes('/api/orders/101/cancel') && opts.method === 'POST') {
        orders = orders.map((o) => (o.id === 101 ? { ...o, order_status: 'CANCELLED' } : o));
        return jsonResponse(orders[0]);
      }
      if (s.includes('/api/orders/me')) return jsonResponse(orders);
      return jsonResponse({});
    });

    window.history.pushState({}, '', '/cart');
    render(<App />);
    fireEvent.click(await screen.findByRole('button', { name: /Clear Cart/i }));
    expect(await screen.findByText(/Your cart is empty/i)).toBeInTheDocument();

    // Navigate to My Orders and verify Cancel Order only appears once (for PLACED #101, not PREPARING #102)
    fireEvent.click(screen.getByRole('link', { name: /My Orders/i }));
    expect(await screen.findByText(/Order #101/i)).toBeInTheDocument();
    expect(screen.getByText(/Order #102/i)).toBeInTheDocument();
    const cancelBtns = screen.getAllByRole('button', { name: /Cancel Order/i });
    expect(cancelBtns).toHaveLength(1);
    fireEvent.click(cancelBtns[0]);
    await waitFor(() => expect(screen.queryByRole('button', { name: /Cancel Order/i })).not.toBeInTheDocument());
  });
});
