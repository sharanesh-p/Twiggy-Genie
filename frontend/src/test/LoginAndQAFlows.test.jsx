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

describe('Standalone LoginPage, auth redirects, account switching, and QA edge cases', () => {
  beforeEach(() => {
    window.localStorage.clear();
    window.sessionStorage.clear();
    window.history.pushState({}, '', '/');
    vi.restoreAllMocks();
  });

  it('renders standalone /login without sidebar, validates fields, toggles password visibility, and redirects to requested route', async () => {
    const fetchMock = vi.fn(async (url, options = {}) => {
      const s = String(url);
      if (s.includes('/api/chat/health')) {
        return jsonResponse({ status: 'ok', llm_configured: true, mcp_connected: true, discovered_tools: [] });
      }
      if (s.endsWith('/api/auth/login') && options.method === 'POST') {
        const body = JSON.parse(options.body);
        if (body.password === 'WrongPass!123') {
          return jsonResponse({ detail: 'Invalid email or password.' }, 401);
        }
        return jsonResponse({
          access_token: 'jwt_login_ok',
          token_type: 'Bearer',
          user: {
            user_id: 'usr_returning',
            email: 'returning@example.com',
            city: 'Bengaluru',
            diet: 'eggetarian',
            allergens: ['peanut'],
            default_budget: 600,
            delivery_address: '42 MG Road, Bengaluru',
            is_eval: false,
            created_at: '2026-12-23T10:00:00Z',
            updated_at: '2026-12-23T10:00:00Z',
          },
        });
      }
      if (s.includes('/api/cart/me')) {
        if (!options?.headers?.Authorization) {
          return jsonResponse({ detail: 'Authentication required.' }, 401);
        }
        return jsonResponse({
          id: 5,
          user_id: 'usr_returning',
          restaurant_id: 1,
          restaurant_name: 'Chaat Hub 1',
          items: [
            { id: 1, menu_item_id: 1, item_name: 'Mysore Masala Dosa', is_vegetarian: true, veg_type: 'veg', quantity: 50, unit_price: 200, subtotal: 10000 },
          ],
          item_count: 50,
          total_amount: 10000,
        });
      }
      if (s.includes('/api/orders/me')) return jsonResponse([]);
      return jsonResponse([]);
    });
    globalThis.fetch = fetchMock;

    // Visit protected /cart while logged out -> shows Sign In prompt linking to /login
    window.history.pushState({}, '', '/cart');
    render(<App />);
    expect(await screen.findByText(/Sign in to view your cart/i)).toBeInTheDocument();
    fireEvent.click(screen.getAllByRole('link', { name: /^Sign In$/i })[1]);

    // Standalone /login hides the main sidebar navigation
    expect(await screen.findByRole('heading', { name: /Sign in to Twiggy Genie/i })).toBeInTheDocument();
    expect(screen.queryByLabelText(/Main navigation/i)).not.toBeInTheDocument();

    // Password visibility toggle
    const pwInput = screen.getByLabelText(/^Password$/i);
    expect(pwInput).toHaveAttribute('type', 'password');
    fireEvent.click(screen.getByRole('button', { name: /Show password/i }));
    expect(pwInput).toHaveAttribute('type', 'text');
    fireEvent.click(screen.getByRole('button', { name: /Hide password/i }));
    expect(pwInput).toHaveAttribute('type', 'password');

    // Empty email validation
    fireEvent.click(screen.getByRole('button', { name: /^Sign In$/i }));
    expect(await screen.findByText(/Please enter your email address/i)).toBeInTheDocument();

    // Malformed email validation
    const emailInput = screen.getByLabelText(/Email Address/i);
    fireEvent.change(emailInput, { target: { value: 'not-an-email' } });
    fireEvent.click(screen.getByRole('button', { name: /^Sign In$/i }));
    expect(await screen.findByText(/Please enter a valid email address/i)).toBeInTheDocument();

    // Empty password validation
    fireEvent.change(emailInput, { target: { value: 'returning@example.com' } });
    fireEvent.click(screen.getByRole('button', { name: /^Sign In$/i }));
    expect(await screen.findByText(/Please enter your password/i)).toBeInTheDocument();

    // Wrong password displays 401 error
    fireEvent.change(pwInput, { target: { value: 'WrongPass!123' } });
    fireEvent.click(screen.getByRole('button', { name: /^Sign In$/i }));
    expect(await screen.findByText(/Invalid email or password/i)).toBeInTheDocument();

    // Valid login redirects back to /cart and restores cart (with + disabled at max qty 50!)
    fireEvent.change(pwInput, { target: { value: 'CorrectPass!123' } });
    fireEvent.click(screen.getByRole('button', { name: /^Sign In$/i }));

    expect(await screen.findByText('Mysore Masala Dosa')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /Increase quantity of Mysore Masala Dosa/i })).toBeDisabled();
  });

  it('redirects already-authenticated user away from /login and clears private cart/orders on logout', async () => {
    window.localStorage.setItem('twiggy_genie_access_token', 'jwt_user_a');

    const fetchMock = vi.fn(async (url, options = {}) => {
      const s = String(url);
      if (s.includes('/api/users/me')) {
        return jsonResponse({
          user_id: 'usr_a',
          email: 'usera@example.com',
          city: 'Delhi',
          diet: 'veg',
          allergens: [],
          is_eval: false,
          created_at: '2026-12-23T10:00:00Z',
          updated_at: '2026-12-23T10:00:00Z',
        });
      }
      if (s.includes('/api/chat/health')) {
        return jsonResponse({ status: 'ok', llm_configured: true, mcp_connected: true, discovered_tools: [] });
      }
      if (s.includes('/api/cart/me')) {
        if (!options?.headers?.Authorization) {
          return jsonResponse({ detail: 'Authentication required.' }, 401);
        }
        return jsonResponse({
          id: 9,
          user_id: 'usr_a',
          restaurant_id: 2,
          restaurant_name: 'Private User A Cart',
          items: [
            { id: 9, menu_item_id: 9, item_name: 'Secret Paneer Dish', is_vegetarian: true, veg_type: 'veg', quantity: 1, unit_price: 300, subtotal: 300 },
          ],
          item_count: 1,
          total_amount: 300,
        });
      }
      if (s.includes('/api/orders/me')) return jsonResponse([]);
      if (s.includes('/api/restaurants')) {
        return jsonResponse([
          { id: 2, name: 'Public Cafe', description: 'Open cafe', cuisine_type: 'Healthy', city: 'Delhi', location: 'Delhi', rating: 4.5, is_open: true, is_available: true },
        ]);
      }
      return jsonResponse([]);
    });
    globalThis.fetch = fetchMock;

    window.history.pushState({}, '', '/login');
    render(<App />);

    // Already authenticated user on /login redirects to /restaurants
    expect(await screen.findByText('Public Cafe')).toBeInTheDocument();

    // Navigate to Profile & Sign Out -> Cart must NOT retain User A's Secret Paneer Dish
    fireEvent.click(screen.getByRole('link', { name: /^Profile$/i }));
    fireEvent.click(await screen.findByRole('button', { name: /Sign Out/i }));
    expect(await screen.findByRole('heading', { name: /Create Account/i })).toBeInTheDocument();

    fireEvent.click(screen.getByRole('link', { name: /^Cart$/i }));
    expect(await screen.findByText(/Sign in to view your cart/i)).toBeInTheDocument();
    expect(screen.queryByText('Secret Paneer Dish')).not.toBeInTheDocument();
  });

  it('shows Egg (Eggetarian) indicator distinctly on MenuItemCard', async () => {
    const fetchMock = vi.fn(async (url) => {
      const s = String(url);
      if (s.includes('/api/chat/health')) {
        return jsonResponse({ status: 'ok', llm_configured: true, mcp_connected: true, discovered_tools: [] });
      }
      if (s.includes('/api/cart/me') || s.includes('/api/orders/me')) {
        return s.includes('/api/cart/me')
          ? jsonResponse({ id: null, user_id: 'u', restaurant_id: null, restaurant_name: null, items: [], item_count: 0, total_amount: 0 })
          : jsonResponse([]);
      }
      if (s.includes('/api/restaurants/1/menu')) {
        return jsonResponse([
          {
            id: 77,
            restaurant_id: 1,
            name: 'Egg Curry',
            price: 210,
            veg_type: 'egg',
            is_vegetarian: false,
            jain_friendly: false,
            spice_level: 3,
            prep_minutes: 15,
            rating: 4.4,
            allergens: ['egg'],
            is_available: true,
          },
        ]);
      }
      if (s.includes('/api/restaurants')) {
        return jsonResponse([
          { id: 1, name: 'Egg Spot', description: 'Great eggs', cuisine_type: 'North Indian', city: 'Pune', location: 'Pune', rating: 4.4, is_open: true, is_available: true },
        ]);
      }
      return jsonResponse({});
    });
    globalThis.fetch = fetchMock;

    window.history.pushState({}, '', '/restaurants');
    render(<App />);
    fireEvent.click(await screen.findByRole('button', { name: /Browse Menu/i }));
    expect(await screen.findByText('Egg Curry')).toBeInTheDocument();
    expect(screen.getByLabelText('Eggetarian')).toBeInTheDocument();
    expect(screen.getByText(/Spice 3\/5/i)).toBeInTheDocument();
    expect(screen.getByText(/Allergens: egg/i)).toBeInTheDocument();
    await waitFor(() => {
      expect(screen.queryByLabelText('Non-Vegetarian')).not.toBeInTheDocument();
    });
  });

  it('closes mobile navigation drawer via Close button and Escape key, and renders singular 1 item label', async () => {
    window.localStorage.setItem('twiggy_genie_access_token', 'jwt_mobile');
    globalThis.fetch = vi.fn(async (url) => {
      const s = String(url);
      if (s.includes('/api/users/me')) {
        return jsonResponse({
          user_id: 'usr_m',
          email: 'mobile@example.com',
          city: 'Bengaluru',
          diet: 'veg',
          allergens: [],
          is_eval: false,
          created_at: '2026-12-23T10:00:00Z',
          updated_at: '2026-12-23T10:00:00Z',
        });
      }
      if (s.includes('/api/chat/health')) {
        return jsonResponse({ status: 'ok', llm_configured: true, mcp_connected: true, discovered_tools: [] });
      }
      if (s.includes('/api/cart/me')) {
        return jsonResponse({
          id: 11,
          user_id: 'usr_m',
          restaurant_id: 1,
          restaurant_name: 'Mobile Bistro',
          items: [
            { id: 1, menu_item_id: 1, item_name: 'Idli', is_vegetarian: true, veg_type: 'veg', quantity: 1, unit_price: 90, subtotal: 90 },
          ],
          item_count: 1,
          total_amount: 90,
        });
      }
      if (s.includes('/api/orders/me')) return jsonResponse([]);
      return jsonResponse([]);
    });

    window.history.pushState({}, '', '/cart');
    render(<App />);

    expect(await screen.findByText('1 item')).toBeInTheDocument();
    expect(screen.queryByText('1 items')).not.toBeInTheDocument();

    const sidebar = screen.getByLabelText(/Main navigation/i);
    fireEvent.click(screen.getByRole('button', { name: /Open navigation menu/i }));
    expect(sidebar.className).toContain('open');

    fireEvent.keyDown(window, { key: 'Escape' });
    expect(sidebar.className).not.toContain('open');

    fireEvent.click(screen.getByRole('button', { name: /Open navigation menu/i }));
    expect(sidebar.className).toContain('open');
    fireEvent.click(screen.getByRole('button', { name: /Close navigation menu/i }));
    expect(sidebar.className).not.toContain('open');
  });
});
