import React from 'react';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import App, { AppShell } from '../App';
import { AppProvider } from '../context/AppContext';
import { resolveAuthRedirectTarget } from '../utils/authRedirect';

function jsonResponse(body, status = 200) {
  return Promise.resolve({
    ok: status >= 200 && status < 300,
    status,
    json: () => Promise.resolve(body),
  });
}

describe('Standalone LoginPage, SignupPage, auth redirects, account switching, and QA edge cases', () => {
  beforeEach(() => {
    window.localStorage.clear();
    window.sessionStorage.clear();
    window.history.pushState({}, '', '/');
    vi.restoreAllMocks();
  });

  it('rejects external, protocol-relative, backslash, and auth-loop redirect targets', () => {
    expect(resolveAuthRedirectTarget({ from: 'https://evil.example/steal' })).toBe('/restaurants');
    expect(resolveAuthRedirectTarget({ from: 'http://evil.example' })).toBe('/restaurants');
    expect(resolveAuthRedirectTarget({ from: '//evil.example/phish' })).toBe('/restaurants');
    expect(resolveAuthRedirectTarget({ from: '/\\evil.example' })).toBe('/restaurants');
    expect(resolveAuthRedirectTarget({ from: '/' })).toBe('/restaurants');
    expect(resolveAuthRedirectTarget({ from: '/login' })).toBe('/restaurants');
    expect(resolveAuthRedirectTarget({ from: '/signup' })).toBe('/restaurants');
    expect(resolveAuthRedirectTarget({ from: { pathname: '/login', search: '?a=1' } })).toBe('/restaurants');
    expect(resolveAuthRedirectTarget({ from: { pathname: '/signup' } })).toBe('/restaurants');
    expect(resolveAuthRedirectTarget({ from: { pathname: '/cart', search: '?tab=bill' } })).toBe('/cart?tab=bill');
    expect(resolveAuthRedirectTarget({ from: '/orders' })).toBe('/orders');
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
            onboarding_completed: true,
            onboarding_step: 4,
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

    window.history.pushState({}, '', '/cart');
    render(<App />);

    // Signed-out /cart redirects directly to standalone /login (preserving intended destination)
    expect(await screen.findByRole('heading', { name: /Sign in to Twiggy Genie/i })).toBeInTheDocument();
    expect(screen.queryByLabelText(/Main navigation/i)).not.toBeInTheDocument();
    // Do not trigger heavy live MCP health discovery while signed out
    const calledUrls = fetchMock.mock.calls.map(([u]) => String(u));
    expect(calledUrls.some((u) => u.includes('/api/chat/health'))).toBe(false);

    // Password visibility toggle
    const pwInput = screen.getByLabelText(/^Password$/i);
    expect(pwInput).toHaveAttribute('type', 'password');
    fireEvent.click(screen.getByRole('button', { name: /Show password/i }));
    expect(pwInput).toHaveAttribute('type', 'text');
    fireEvent.click(screen.getByRole('button', { name: /Hide password/i }));
    expect(pwInput).toHaveAttribute('type', 'password');

    // Empty email, malformed email, empty password validations
    fireEvent.click(screen.getByRole('button', { name: /^Sign In$/i }));
    expect(await screen.findByText(/Please enter your email address/i)).toBeInTheDocument();

    const emailInput = screen.getByLabelText(/Email Address/i);
    fireEvent.change(emailInput, { target: { value: 'not-an-email' } });
    fireEvent.click(screen.getByRole('button', { name: /^Sign In$/i }));
    expect(await screen.findByText(/Please enter a valid email address/i)).toBeInTheDocument();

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

  it('supports standalone /signup with full validation, toggles, duplicate error, auto-auth, login<->signup links, and redirect', async () => {
    let submittedPayload = null;
    const fetchMock = vi.fn(async (url, options = {}) => {
      const s = String(url);
      if (s.includes('/api/chat/health')) {
        return jsonResponse({ status: 'ok', llm_configured: true, mcp_connected: true, discovered_tools: [] });
      }
      if (s.endsWith('/api/auth/register') && options.method === 'POST') {
        const body = JSON.parse(options.body);
        submittedPayload = body;
        if (body.email === 'taken@example.com') {
          return jsonResponse({ detail: 'An account with this email already exists.' }, 409);
        }
        return jsonResponse(
          {
            access_token: 'jwt_signup_ok',
            token_type: 'Bearer',
            user: {
              user_id: 'usr_new_egg',
              email: body.email,
              city: body.city,
              diet: body.diet,
              allergens: body.allergens,
              default_budget: body.default_budget,
              delivery_address: body.delivery_address,
              is_eval: false,
              onboarding_completed: false,
              onboarding_step: 1,
              created_at: '2026-12-23T12:00:00Z',
              updated_at: '2026-12-23T12:00:00Z',
            },
          },
          201
        );
      }
      if (s.includes('/api/preferences/catalog')) {
        return jsonResponse({ total_canonical_dishes: 46, count: 0, items: [] });
      }
      if (s.includes('/api/users/me')) {
        return jsonResponse({
          user_id: 'usr_new_egg',
          email: 'newbie@example.com',
          city: 'Chennai',
          diet: 'eggetarian',
          allergens: ['peanut', 'dairy'],
          default_budget: 750,
          delivery_address: '10 Anna Salai, Chennai',
          is_eval: false,
          onboarding_completed: true,
          onboarding_step: 4,
          created_at: '2026-12-23T12:00:00Z',
          updated_at: '2026-12-23T12:00:00Z',
        });
      }
      if (s.includes('/api/cart/me')) {
        return jsonResponse({ id: null, user_id: 'usr_new_egg', restaurant_id: null, restaurant_name: null, items: [], item_count: 0, total_amount: 0 });
      }
      if (s.includes('/api/orders/me')) return jsonResponse([]);
      if (s.includes('/api/restaurants')) {
        return jsonResponse([
          { id: 1, name: 'South Kitchen', description: 'Classic', cuisine_type: 'South Indian', city: 'Chennai', location: 'Chennai', rating: 4.5, is_open: true, is_available: true },
        ]);
      }
      return jsonResponse([]);
    });
    globalThis.fetch = fetchMock;

    window.history.pushState({}, '', '/login');
    const firstSignupRender = render(<App />);

    // Login -> Signup navigation
    expect(await screen.findByRole('heading', { name: /Sign in to Twiggy Genie/i })).toBeInTheDocument();
    fireEvent.click(screen.getByRole('link', { name: /Create an account/i }));

    // Standalone /signup hides sidebar and mobile topbar
    expect(await screen.findByRole('heading', { name: /Create your Twiggy Genie account/i })).toBeInTheDocument();
    expect(screen.queryByLabelText(/Main navigation/i)).not.toBeInTheDocument();
    expect(screen.queryByRole('banner')).not.toBeInTheDocument();

    // Signup -> Login -> Signup round trip
    fireEvent.click(screen.getByRole('link', { name: /^Sign in$/i }));
    expect(await screen.findByRole('heading', { name: /Sign in to Twiggy Genie/i })).toBeInTheDocument();
    fireEvent.click(screen.getByRole('link', { name: /Create an account/i }));
    expect(await screen.findByRole('heading', { name: /Create your Twiggy Genie account/i })).toBeInTheDocument();

    // Password & Confirm Password visibility toggles
    const pw = screen.getByLabelText(/Password \(min 8 characters\)/i);
    const confirmPw = screen.getByLabelText(/^Confirm Password$/i);
    expect(pw).toHaveAttribute('type', 'password');
    expect(confirmPw).toHaveAttribute('type', 'password');
    fireEvent.click(screen.getByRole('button', { name: /^Show password$/i }));
    expect(pw).toHaveAttribute('type', 'text');
    fireEvent.click(screen.getByRole('button', { name: /^Show confirm password$/i }));
    expect(confirmPw).toHaveAttribute('type', 'text');

    // Missing fields validation
    fireEvent.click(screen.getByRole('button', { name: /^Create Account$/i }));
    expect((await screen.findAllByText(/Please enter your email address/i)).length).toBeGreaterThanOrEqual(1);

    // Password mismatch validation
    fireEvent.change(screen.getByLabelText(/Email Address/i), { target: { value: 'taken@example.com' } });
    fireEvent.change(pw, { target: { value: 'StrongPass!123' } });
    fireEvent.change(confirmPw, { target: { value: 'Mismatch!456' } });
    fireEvent.click(screen.getByRole('button', { name: /^Create Account$/i }));
    expect((await screen.findAllByText(/Passwords do not match/i)).length).toBeGreaterThanOrEqual(1);

    // Duplicate email rejection (409)
    fireEvent.change(confirmPw, { target: { value: 'StrongPass!123' } });
    fireEvent.click(screen.getByRole('button', { name: /^Create Account$/i }));
    expect(await screen.findByText(/already exists/i)).toBeInTheDocument();

    // Verify the 5 profile/onboarding fields were removed from Create Account
    expect(screen.queryByLabelText(/^City$/i)).not.toBeInTheDocument();
    expect(screen.queryByLabelText(/Dietary Preference/i)).not.toBeInTheDocument();
    expect(screen.queryByLabelText(/Allergens/i)).not.toBeInTheDocument();
    expect(screen.queryByLabelText(/Default Food Budget/i)).not.toBeInTheDocument();
    expect(screen.queryByLabelText(/Delivery Address/i)).not.toBeInTheDocument();

    // Valid registration submits credentials only and redirects into onboarding Step 1 (Personal Details)
    fireEvent.change(screen.getByLabelText(/Email Address/i), { target: { value: 'newbie@example.com' } });
    fireEvent.click(screen.getByRole('button', { name: /^Create Account$/i }));

    expect(await screen.findByRole('heading', { name: /Tell us about yourself/i })).toBeInTheDocument();
    expect(window.localStorage.getItem('twiggy_genie_access_token')).toBe('jwt_signup_ok');
    expect(submittedPayload).toMatchObject({
      email: 'newbie@example.com',
      password: 'StrongPass!123',
    });

    // Simulated refresh restores authenticated profile on /account
    firstSignupRender.unmount();
    window.history.pushState({}, '', '/account');
    render(<App />);
    expect((await screen.findAllByText('newbie@example.com')).length).toBeGreaterThanOrEqual(1);
    expect(screen.getAllByText(/eggetarian/i).length).toBeGreaterThanOrEqual(2);
  });

  it('redirects already-authenticated user away from /login and /signup, and clears private state on logout & account switch', async () => {
    window.localStorage.setItem('twiggy_genie_access_token', 'jwt_user_a');

    const fetchMock = vi.fn(async (url, options = {}) => {
      const s = String(url);
      const auth = options?.headers?.Authorization || '';
      if (s.includes('/api/users/me')) {
        return jsonResponse({
          user_id: auth.includes('jwt_user_b') ? 'usr_b' : 'usr_a',
          email: auth.includes('jwt_user_b') ? 'userb@example.com' : 'usera@example.com',
          city: 'Delhi',
          diet: 'veg',
          allergens: [],
          is_eval: false,
          onboarding_completed: true,
          onboarding_step: 4,
          created_at: '2026-12-23T10:00:00Z',
          updated_at: '2026-12-23T10:00:00Z',
        });
      }
      if (s.includes('/api/chat/health')) {
        return jsonResponse({ status: 'ok', llm_configured: true, mcp_connected: true, discovered_tools: [] });
      }
      if (s.includes('/api/cart/me')) {
        if (!auth) return jsonResponse({ detail: 'Authentication required.' }, 401);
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

    // Already authenticated user on /login redirects to /restaurants
    window.history.pushState({}, '', '/login');
    const first = render(<App />);
    expect(await screen.findByText('Public Cafe')).toBeInTheDocument();
    first.unmount();

    // Already authenticated user on /signup also redirects to /restaurants
    window.history.pushState({}, '', '/signup');
    render(<App />);
    expect(await screen.findByText('Public Cafe')).toBeInTheDocument();

    // Profile is no longer in sidebar; navigate via top-right avatar control & Sign Out
    expect(screen.queryByRole('link', { name: /^Profile$/i })).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('link', { name: /Open profile for usera@example.com/i }));
    fireEvent.click(await screen.findByRole('button', { name: /Sign Out/i }));
    expect(await screen.findByRole('heading', { name: /Sign in to Twiggy Genie/i })).toBeInTheDocument();
    expect(window.localStorage.getItem('twiggy_genie_access_token')).toBeNull();
    expect(screen.queryByText('Secret Paneer Dish')).not.toBeInTheDocument();
  });

  it('ignores external redirect state passed to /login', async () => {
    globalThis.fetch = vi.fn(async (url) => {
      const s = String(url);
      if (s.includes('/api/chat/health')) {
        return jsonResponse({ status: 'ok', llm_configured: true, mcp_connected: true, discovered_tools: [] });
      }
      if (s.endsWith('/api/auth/login')) {
        return jsonResponse({
          access_token: 'jwt_ext',
          token_type: 'Bearer',
          user: { user_id: 'u_ext', email: 'ext@example.com', city: '', diet: 'veg', allergens: [], is_eval: false, onboarding_completed: true, onboarding_step: 4, created_at: '2026-12-23T10:00:00Z', updated_at: '2026-12-23T10:00:00Z' },
        });
      }
      if (s.includes('/api/restaurants')) {
        return jsonResponse([
          { id: 1, name: 'Safe Local Kitchen', description: 'Open', cuisine_type: 'Indian', city: 'Pune', location: 'Pune', rating: 4.4, is_open: true, is_available: true },
        ]);
      }
      return jsonResponse([]);
    });

    render(
      <MemoryRouter initialEntries={[{ pathname: '/login', state: { from: '//evil.example/phish' } }]}>
        <AppProvider>
          <Routes>
            <Route path="/*" element={<AppShell />} />
          </Routes>
        </AppProvider>
      </MemoryRouter>
    );

    fireEvent.change(await screen.findByLabelText(/Email Address/i), { target: { value: 'ext@example.com' } });
    fireEvent.change(screen.getByLabelText(/^Password$/i), { target: { value: 'StrongPass!123' } });
    fireEvent.click(screen.getByRole('button', { name: /^Sign In$/i }));

    expect(await screen.findByText('Safe Local Kitchen')).toBeInTheDocument();
  });

  it('shows Egg (Eggetarian) indicator distinctly on MenuItemCard', async () => {
    window.localStorage.setItem('twiggy_genie_access_token', 'jwt_egg_user');
    const fetchMock = vi.fn(async (url) => {
      const s = String(url);
      if (s.includes('/api/users/me')) {
        return jsonResponse({
          user_id: 'usr_egg',
          email: 'egg@example.com',
          city: 'Pune',
          diet: 'eggetarian',
          allergens: [],
          is_eval: false,
          onboarding_completed: true,
          onboarding_step: 4,
        });
      }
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
          onboarding_completed: true,
          onboarding_step: 4,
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
