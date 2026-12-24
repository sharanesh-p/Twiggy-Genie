import React from 'react';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import App from '../App';

function jsonResponse(data, status = 200) {
  return Promise.resolve(
    new Response(JSON.stringify(data), {
      status,
      headers: { 'Content-Type': 'application/json' },
    })
  );
}

const ONBOARDED_USER = {
  user_id: 'u1',
  email: 'onboarded@example.com',
  full_name: 'Onboarded User',
  city: 'Bengaluru',
  diet: 'veg',
  allergens: [],
  food_preferences: [],
  is_eval: false,
  onboarding_completed: true,
  onboarding_step: 4,
};

function setAuthenticatedOnboardedSession(path = '/chat') {
  window.localStorage.setItem('twiggy_genie_access_token', 'jwt_app_test');
  window.history.pushState({}, '', path);
}

describe('Twiggy Genie Frontend (Mocked Backend API)', () => {
  beforeEach(() => {
    window.localStorage.clear();
    window.sessionStorage.clear();
    window.history.pushState({}, '', '/');
    vi.restoreAllMocks();
  });

  it('renders welcome screen, health degradation warning, and suggested prompts', async () => {
    setAuthenticatedOnboardedSession('/chat');
    globalThis.fetch = vi.fn((url) => {
      if (url.includes('/api/users/me')) {
        return jsonResponse(ONBOARDED_USER);
      }
      if (url.includes('/api/chat/health')) {
        return jsonResponse({
          status: 'degraded',
          llm_configured: false,
          llm_provider: 'openai_compatible',
          llm_model: null,
          llm_error: 'LLM_API_KEY is missing.',
          mcp_connected: true,
          mcp_server_url: 'http://localhost:8001/mcp',
          discovered_tools: ['search_restaurants'],
          mcp_error: null,
        });
      }
      if (url.includes('/api/cart/')) {
        return jsonResponse({
          id: null,
          user_id: 'u1',
          restaurant_id: null,
          restaurant_name: null,
          items: [],
          item_count: 0,
          total_amount: 0,
        });
      }
      if (url.includes('/api/orders/user/')) {
        return jsonResponse([]);
      }
      return jsonResponse({});
    });

    render(<App />);

    expect(await screen.findByText(/Welcome to Twiggy Genie/i)).toBeInTheDocument();
    expect(await screen.findByText(/AI Provider Not Configured:/i)).toBeInTheDocument();
    expect(
      screen.getByRole('button', { name: /Find South Indian restaurants in Jayanagar/i })
    ).toBeInTheDocument();
  });

  it('executes chat -> restaurant cards -> menu cards -> order confirmation flow', async () => {
    setAuthenticatedOnboardedSession('/chat');
    const fetchMock = vi.fn((url, options = {}) => {
      if (url.includes('/api/users/me')) {
        return jsonResponse(ONBOARDED_USER);
      }
      if (url.includes('/api/chat/health')) {
        return jsonResponse({
          status: 'ok',
          llm_configured: true,
          llm_provider: 'openai_compatible',
          llm_model: 'gpt-4o-mini',
          llm_error: null,
          mcp_connected: true,
          mcp_server_url: 'http://localhost:8001/mcp',
          discovered_tools: ['search_restaurants', 'get_restaurant_menu', 'place_order'],
          mcp_error: null,
        });
      }
      if (url.includes('/api/cart/')) {
        return jsonResponse({
          id: 1,
          user_id: 'u1',
          restaurant_id: 2,
          restaurant_name: 'Dosa Darbar',
          items: [
            {
              id: 10,
              menu_item_id: 11,
              item_name: 'Mysore Masala Dosa',
              is_vegetarian: true,
              quantity: 2,
              unit_price: 140,
              subtotal: 280,
            },
          ],
          item_count: 2,
          total_amount: 280,
        });
      }
      if (url.includes('/api/orders/user/')) {
        return jsonResponse([]);
      }
      if (url.endsWith('/api/chat') && options.method === 'POST') {
        const body = JSON.parse(options.body);
        if (body.message.includes('South Indian')) {
          return jsonResponse({
            session_id: 'sess_test_1',
            user_id: body.user_id,
            reply: 'Here is Dosa Darbar in Jayanagar.',
            tool_calls: [
              {
                tool_name: 'search_restaurants',
                arguments: { cuisine: 'South Indian' },
                is_error: false,
                blocked_for_confirmation: false,
                result: {
                  success: true,
                  count: 1,
                  restaurants: [
                    {
                      restaurant_id: 2,
                      name: 'Dosa Darbar',
                      description: 'Crispy South Indian dosas and filter coffee.',
                      cuisine_type: 'South Indian',
                      location: 'Jayanagar, Bengaluru',
                      rating: 4.7,
                      delivery_time: 25,
                      is_available: true,
                    },
                  ],
                },
              },
            ],
            requires_confirmation: false,
            pending_order: null,
            order: null,
          });
        }
        if (body.message.includes('menu of Dosa Darbar')) {
          return jsonResponse({
            session_id: 'sess_test_1',
            user_id: body.user_id,
            reply: 'Here is the menu for Dosa Darbar.',
            tool_calls: [
              {
                tool_name: 'get_menu',
                arguments: { restaurant_id: 2 },
                is_error: false,
                blocked_for_confirmation: false,
                result: {
                  success: true,
                  restaurant: { restaurant_id: 2, name: 'Dosa Darbar' },
                  menu_count: 1,
                  menu_items: [
                    {
                      menu_item_id: 11,
                      name: 'Mysore Masala Dosa',
                      description: 'Crisp crepe with red garlic chutney.',
                      category: 'Dosas',
                      price: 140,
                      is_vegetarian: true,
                      is_available: true,
                    },
                  ],
                },
              },
            ],
            requires_confirmation: false,
            pending_order: null,
            order: null,
          });
        }
        return jsonResponse({
          session_id: 'sess_test_1',
          user_id: body.user_id,
          reply: 'Please confirm your order from Dosa Darbar for ₹280.',
          tool_calls: [
            {
              tool_name: 'place_order',
              arguments: { user_id: body.user_id },
              is_error: false,
              blocked_for_confirmation: true,
              result: null,
            },
          ],
          requires_confirmation: true,
          pending_order: {
            confirmation_token: 'conf_abc',
            restaurant_id: 2,
            restaurant_name: 'Dosa Darbar',
            items: [
              {
                menu_item_id: 11,
                item_name: 'Mysore Masala Dosa',
                quantity: 2,
                unit_price: 140,
                subtotal: 280,
              },
            ],
            item_count: 2,
            total_amount: 280,
            delivery_address: null,
          },
          order: null,
        });
      }
      if (url.endsWith('/api/chat/confirm') && options.method === 'POST') {
        const body = JSON.parse(options.body);
        expect(body.session_id).toBe('sess_test_1');
        expect(body.confirm).toBe(true);
        expect(body.delivery_address).toBe('42 MG Road, Bengaluru');
        return jsonResponse({
          session_id: 'sess_test_1',
          user_id: body.user_id,
          confirmed: true,
          reply: 'Order #42 has been placed with status PLACED (Total: ₹280).',
          order: {
            id: 42,
            user_id: body.user_id,
            restaurant_id: 2,
            restaurant_name: 'Dosa Darbar',
            total_amount: 280,
            order_status: 'PLACED',
            delivery_address: '42 MG Road, Bengaluru',
            created_at: '2026-12-22T09:00:00Z',
            items: [],
          },
          requires_confirmation: false,
          pending_order: null,
        });
      }
      return jsonResponse({});
    });
    globalThis.fetch = fetchMock;

    render(<App />);

    // Step 1: Click suggested prompt -> renders restaurant card
    fireEvent.click(
      await screen.findByRole('button', { name: /Find South Indian restaurants in Jayanagar/i })
    );
    expect(await screen.findByText('Dosa Darbar')).toBeInTheDocument();

    // Step 2: Click "Ask Genie for Menu" -> renders menu card
    fireEvent.click(screen.getByRole('button', { name: /Ask Genie for Menu/i }));
    expect(await screen.findByText('Mysore Masala Dosa')).toBeInTheDocument();

    // Step 3: Ask to place order -> renders OrderConfirmationCard
    const input = screen.getByLabelText(/Message Twiggy Genie/i);
    fireEvent.change(input, { target: { value: 'Place my order' } });
    fireEvent.click(screen.getByRole('button', { name: /Send/i }));

    expect(
      await screen.findByRole('heading', { name: /Confirm Your Order/i })
    ).toBeInTheDocument();

    // Step 4: Empty and too-short addresses show validation message and do NOT call /api/chat/confirm
    fireEvent.click(screen.getByRole('button', { name: /Confirm Order/i }));
    expect(await screen.findByText(/at least 5 characters/i)).toBeInTheDocument();
    expect(
      fetchMock.mock.calls.some(([reqUrl]) => String(reqUrl).endsWith('/api/chat/confirm'))
    ).toBe(false);

    const addrInput = screen.getByLabelText(/Delivery Address/i);
    fireEvent.change(addrInput, { target: { value: 'abc' } });
    fireEvent.click(screen.getByRole('button', { name: /Confirm Order/i }));
    expect(await screen.findByText(/at least 5 characters/i)).toBeInTheDocument();
    expect(
      fetchMock.mock.calls.some(([reqUrl]) => String(reqUrl).endsWith('/api/chat/confirm'))
    ).toBe(false);

    // Step 5: Enter valid delivery address and confirm -> calls /api/chat/confirm
    fireEvent.change(addrInput, { target: { value: '42 MG Road, Bengaluru' } });
    fireEvent.click(screen.getByRole('button', { name: /Confirm Order/i }));

    await waitFor(() => {
      expect(screen.getByText(/Order #42 Confirmed/i)).toBeInTheDocument();
    });
  });

  it('navigates to Discover Restaurants, Cart, and My Orders pages', async () => {
    setAuthenticatedOnboardedSession('/chat');
    globalThis.fetch = vi.fn((url) => {
      if (url.includes('/api/users/me')) {
        return jsonResponse({ ...ONBOARDED_USER, email: 'nav@example.com' });
      }
      if (url.includes('/api/chat/health')) {
        return jsonResponse({
          status: 'ok',
          llm_configured: true,
          llm_provider: 'openai_compatible',
          llm_model: 'gpt-4o-mini',
          mcp_connected: true,
          mcp_server_url: 'http://localhost:8001/mcp',
          discovered_tools: [],
        });
      }
      if (url.endsWith('/api/restaurants')) {
        return jsonResponse([
          {
            id: 1,
            name: 'Spice Route Kitchen',
            description: 'North Indian tandoor specialties.',
            cuisine_type: 'North Indian',
            location: 'Indiranagar, Bengaluru',
            rating: 4.6,
            delivery_time: 30,
            is_available: true,
          },
        ]);
      }
      if (url.includes('/api/cart/')) {
        return jsonResponse({
          id: null,
          user_id: 'u1',
          restaurant_id: null,
          restaurant_name: null,
          items: [],
          item_count: 0,
          total_amount: 0,
        });
      }
      if (url.includes('/api/orders/me')) {
        return jsonResponse([
          {
            id: 7,
            user_id: 'u1',
            restaurant_id: 1,
            restaurant_name: 'Spice Route Kitchen',
            total_amount: 320,
            order_status: 'ACCEPTED',
            delivery_address: '10 Church Street, Bengaluru',
            created_at: '2026-12-22T09:00:00Z',
            items: [
              {
                id: 1,
                menu_item_id: 1,
                item_name: 'Paneer Tikka Masala',
                quantity: 1,
                unit_price: 320,
                subtotal: 320,
              },
            ],
            status_history: [
              { status: 'PLACED', previous_status: null, transitioned_at: '2026-12-22T09:00:00Z' },
              { status: 'ACCEPTED', previous_status: 'PLACED', transitioned_at: '2026-12-22T09:01:00Z' },
            ],
          },
        ]);
      }
      return jsonResponse({});
    });

    render(<App />);

    fireEvent.click(await screen.findByRole('link', { name: /Discover Restaurants/i }));
    expect(await screen.findByText('Spice Route Kitchen')).toBeInTheDocument();

    fireEvent.click(screen.getByRole('link', { name: /^Cart$/i }));
    expect(await screen.findByText(/Your cart is empty/i)).toBeInTheDocument();

    fireEvent.click(screen.getByRole('link', { name: /My Orders/i }));
    expect(await screen.findByText(/Order #7 — Spice Route Kitchen/i)).toBeInTheDocument();
    expect(screen.getByText(/Paneer Tikka Masala/i)).toBeInTheDocument();
  });

  it('renders Markdown formatting cleanly, hides MCP debug noise, and sorts food result cards by availability', async () => {
    setAuthenticatedOnboardedSession('/chat');
    const fetchMock = vi.fn((url, options = {}) => {
      if (url.includes('/api/users/me')) {
        return jsonResponse(ONBOARDED_USER);
      }
      if (url.includes('/api/chat/health')) {
        return jsonResponse({
          status: 'ok',
          llm_configured: true,
          llm_provider: 'gemini',
          llm_model: 'gemini-2.5-flash',
          mcp_connected: true,
          mcp_server_url: 'http://localhost:8001/mcp',
          discovered_tools: ['search_restaurants'],
        });
      }
      if (url.includes('/api/cart/items') && options.method === 'POST') {
        const body = JSON.parse(options.body);
        return jsonResponse(
          {
            id: 5,
            user_id: body.user_id,
            restaurant_id: 3,
            restaurant_name: 'Wok & Dragon',
            items: [
              {
                id: 21,
                menu_item_id: body.menu_item_id,
                item_name: 'Veg Hakka Noodles',
                is_vegetarian: true,
                quantity: 1,
                unit_price: 220,
                subtotal: 220,
              },
            ],
            item_count: 1,
            total_amount: 220,
          },
          201
        );
      }
      if (url.includes('/api/cart/')) {
        return jsonResponse({
          id: null,
          user_id: 'u1',
          restaurant_id: null,
          restaurant_name: null,
          items: [],
          item_count: 0,
          total_amount: 0,
        });
      }
      if (url.includes('/api/orders/user/')) {
        return jsonResponse([]);
      }
      if (url.endsWith('/api/chat') && options.method === 'POST') {
        const body = JSON.parse(options.body);
        return jsonResponse({
          session_id: 'sess_food_ui',
          user_id: body.user_id,
          reply: '### Noodle Matches\n\n- **Veg Hakka Noodles** — ₹220 at Wok & Dragon\n- **Midnight Noodles** — ₹210 (Restaurant closed)',
          tool_calls: [
            {
              tool_name: 'search_restaurants',
              arguments: { search: 'fried noodles' },
              is_error: false,
              blocked_for_confirmation: false,
              result: {
                success: true,
                match_type: 'food_items',
                count: 2,
                matching_items: [
                  {
                    restaurant_id: 9,
                    restaurant_name: 'Closed Noodle Bar',
                    restaurant_is_available: false,
                    restaurant_rating: 4.8,
                    restaurant_delivery_time: 20,
                    menu_item_id: 99,
                    name: 'Midnight Noodles',
                    description: 'Late night stir-fried noodles.',
                    category: 'Noodles',
                    price: 210,
                    is_vegetarian: true,
                    is_available: true,
                  },
                  {
                    restaurant_id: 3,
                    restaurant_name: 'Wok & Dragon',
                    restaurant_is_available: true,
                    restaurant_rating: 4.4,
                    restaurant_delivery_time: 35,
                    menu_item_id: 19,
                    name: 'Veg Hakka Noodles',
                    description: 'Wok-tossed noodles with crunchy bell peppers.',
                    category: 'Noodles',
                    price: 220,
                    is_vegetarian: true,
                    is_available: true,
                  },
                  {
                    restaurant_id: 3,
                    restaurant_name: 'Wok & Dragon',
                    restaurant_is_available: true,
                    restaurant_rating: 4.4,
                    restaurant_delivery_time: 35,
                    menu_item_id: 20,
                    name: 'Schezwan Noodles',
                    description: 'Spicy noodles.',
                    category: 'Noodles',
                    price: 240,
                    is_vegetarian: true,
                    is_available: false,
                  },
                ],
              },
            },
          ],
          requires_confirmation: false,
          pending_order: null,
          order: null,
        });
      }
      return jsonResponse({});
    });
    globalThis.fetch = fetchMock;

    render(<App />);

    const input = await screen.findByLabelText(/Message Twiggy Genie/i);
    fireEvent.change(input, { target: { value: 'fried noodles' } });
    fireEvent.click(screen.getByRole('button', { name: /Send/i }));

    // Markdown bold renders as <strong> without literal **
    const boldEl = await screen.findByText('Veg Hakka Noodles', { selector: 'strong' });
    expect(boldEl).toBeInTheDocument();
    expect(screen.queryByText(/\*\*Veg Hakka Noodles\*\*/)).not.toBeInTheDocument();

    // Repetitive MCP debug pill is hidden in customer UI
    expect(screen.queryByText(/MCP: search_restaurants/i)).not.toBeInTheDocument();

    // Available Now section and Unavailable Restaurants section render in order
    expect(screen.getByText(/Available Now/i)).toBeInTheDocument();
    expect(screen.getByText(/Currently Unavailable Restaurants/i)).toBeInTheDocument();

    // Out-of-stock and closed-restaurant buttons are disabled
    expect(screen.getByRole('button', { name: /Out of Stock/i })).toBeDisabled();
    expect(screen.getByRole('button', { name: /Restaurant Unavailable/i })).toBeDisabled();

    // Available in-stock item Add to Cart works via POST /api/cart/items
    const addBtn = screen.getByRole('button', { name: /^Add to Cart$/i });
    expect(addBtn).toBeEnabled();
    fireEvent.click(addBtn);

    expect(await screen.findByText(/Added to cart/i)).toBeInTheDocument();
  });

  it('supports registration, profile display/editing, validation, and logout on Account page', async () => {
    let currentProfile = {
      user_id: 'usr_m1_test',
      email: 'meera@example.com',
      delivery_address: '12 Church St, Bengaluru',
      city: 'Bengaluru',
      diet: 'veg',
      allergens: ['peanut'],
      default_budget: 500,
      is_eval: false,
      onboarding_completed: true,
      onboarding_step: 4,
      created_at: '2026-12-23T10:00:00Z',
      updated_at: '2026-12-23T10:00:00Z',
    };

    const fetchMock = vi.fn(async (url, options = {}) => {
      if (url.endsWith('/api/chat/health')) {
        return jsonResponse({ status: 'ok', llm_configured: true, mcp_connected: true, discovered_tools: [] });
      }
      if (url.includes('/api/cart/') || url.includes('/api/orders/user/')) {
        return url.includes('/api/cart/')
          ? jsonResponse({ id: null, user_id: 'usr', restaurant_id: null, restaurant_name: null, items: [], item_count: 0, total_amount: 0 })
          : jsonResponse([]);
      }
      if (url.endsWith('/api/users/me') && (!options.method || options.method === 'GET')) {
        return jsonResponse(currentProfile);
      }
      if (url.endsWith('/api/preferences/catalog')) {
        return jsonResponse({ total_canonical_dishes: 46, count: 0, items: [] });
      }
      if (url.endsWith('/api/auth/register') && options.method === 'POST') {
        const body = JSON.parse(options.body);
        expect(body.email).toBe('meera@example.com');
        expect(body.diet).toBe('veg');
        return jsonResponse(
          {
            access_token: 'jwt_m1_token_123',
            token_type: 'Bearer',
            user: { ...currentProfile, onboarding_completed: false, onboarding_step: 1 },
          },
          201
        );
      }
      if (url.endsWith('/api/users/me') && options.method === 'PATCH') {
        expect(options.headers.Authorization).toBe('Bearer jwt_m1_token_123');
        const body = JSON.parse(options.body);
        currentProfile = {
          ...currentProfile,
          city: body.city ?? currentProfile.city,
          delivery_address: body.delivery_address ?? currentProfile.delivery_address,
          diet: body.diet ?? currentProfile.diet,
          allergens: body.allergens ?? currentProfile.allergens,
          default_budget: body.default_budget ?? currentProfile.default_budget,
        };
        return jsonResponse(currentProfile);
      }
      return jsonResponse({});
    });
    globalThis.fetch = fetchMock;

    const appRender = render(<App />);

    // Navigate from root Login entry to standalone /signup page
    fireEvent.click(await screen.findByRole('link', { name: /Create an account/i }));
    expect(await screen.findByRole('heading', { name: /Create your Twiggy Genie account/i })).toBeInTheDocument();

    // Verify short password validation
    fireEvent.change(screen.getByLabelText(/Email Address/i), { target: { value: 'meera@example.com' } });
    fireEvent.change(screen.getByLabelText(/Password \(min 8 characters\)/i), { target: { value: 'short' } });
    fireEvent.change(screen.getByLabelText(/^Confirm Password$/i), { target: { value: 'short' } });
    fireEvent.click(screen.getByRole('button', { name: /^Create Account$/i }));
    expect((await screen.findAllByText(/at least 8 characters/i)).length).toBeGreaterThanOrEqual(1);

    // Submit valid registration -> enters onboarding Step 1 (Personal Details)
    fireEvent.change(screen.getByLabelText(/Password \(min 8 characters\)/i), {
      target: { value: 'StrongPass!123' },
    });
    fireEvent.change(screen.getByLabelText(/^Confirm Password$/i), {
      target: { value: 'StrongPass!123' },
    });
    expect(screen.queryByLabelText(/^City$/i)).not.toBeInTheDocument();
    expect(screen.queryByLabelText(/Dietary Preference/i)).not.toBeInTheDocument();
    expect(screen.queryByLabelText(/Allergens/i)).not.toBeInTheDocument();
    expect(screen.queryByLabelText(/Default Food Budget/i)).not.toBeInTheDocument();
    expect(screen.queryByLabelText(/Delivery Address/i)).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: /^Create Account$/i }));

    expect(await screen.findByRole('heading', { name: /Tell us about yourself/i })).toBeInTheDocument();

    // Returning user navigates to Profile (/account) via top-right avatar (Profile removed from sidebar)
    appRender.unmount();
    window.history.pushState({}, '', '/restaurants');
    render(<App />);
    expect(screen.queryByRole('link', { name: /^Profile$/i })).not.toBeInTheDocument();
    fireEvent.click(await screen.findByRole('link', { name: /Open profile for meera@example.com/i }));
    expect(await screen.findByText(/Your Preferences/i)).toBeInTheDocument();
    expect(screen.getAllByText('meera@example.com').length).toBeGreaterThanOrEqual(1);
    fireEvent.click(screen.getByRole('button', { name: /^Edit Profile$/i }));

    // Edit profile — changing City to Chennai while address still says Bengaluru triggers consistency validation first
    fireEvent.change(screen.getByLabelText(/^City$/i), { target: { value: 'Chennai' } });
    fireEvent.change(screen.getByLabelText(/Dietary Preference/i), { target: { value: 'jain' } });
    fireEvent.click(screen.getByRole('button', { name: /Save Profile/i }));
    expect(
      await screen.findByText(/The delivery address mentions Bengaluru, but your selected city is Chennai/i)
    ).toBeInTheDocument();

    // Updating Delivery Address to Chennai clears the conflict and saves
    fireEvent.change(screen.getByLabelText(/Delivery Address/i), { target: { value: '12 Marina Beach Rd, Chennai' } });
    fireEvent.click(screen.getByRole('button', { name: /Save Profile/i }));
    expect(await screen.findByText(/Profile updated successfully/i)).toBeInTheDocument();

    // Sign out clears token and returns to standalone Login page
    fireEvent.click(screen.getByRole('button', { name: /Sign Out/i }));
    expect(await screen.findByRole('heading', { name: /Sign in to Twiggy Genie/i })).toBeInTheDocument();
    expect(window.localStorage.getItem('twiggy_genie_access_token')).toBeNull();
  });

  it('requires two-step approval when awaiting_address returns a refreshed preview', async () => {
    setAuthenticatedOnboardedSession('/chat');
    let confirmCallCount = 0;

    globalThis.fetch = vi.fn((url, options = {}) => {
      if (url.includes('/api/users/me')) {
        return jsonResponse(ONBOARDED_USER);
      }
      if (url.includes('/api/chat/health')) {
        return jsonResponse({
          status: 'ok',
          llm_configured: true,
          llm_provider: 'gemini',
          llm_model: 'gemini-2.5-flash',
          mcp_connected: true,
          mcp_server_url: 'http://localhost:8001/mcp',
          discovered_tools: ['place_order'],
        });
      }
      if (url.includes('/api/cart/')) {
        return jsonResponse({
          id: 9,
          user_id: 'u1',
          restaurant_id: 2,
          restaurant_name: 'Dosa Darbar',
          items: [
            {
              id: 1,
              menu_item_id: 11,
              item_name: 'Mysore Masala Dosa',
              quantity: 1,
              unit_price: 140,
              subtotal: 140,
            },
          ],
          item_count: 1,
          total_amount: 140,
        });
      }
      if (url.includes('/api/orders/me')) {
        return jsonResponse([]);
      }
      if (url.endsWith('/api/chat') && options.method === 'POST') {
        return jsonResponse({
          session_id: 'sess_two_step',
          user_id: 'u1',
          reply: 'Please provide your delivery address to generate an order preview.',
          tool_calls: [],
          requires_confirmation: true,
          pending_order: {
            confirmation_token: 'awaiting_address',
            restaurant_id: 2,
            restaurant_name: 'Dosa Darbar',
            items: [
              {
                menu_item_id: 11,
                item_name: 'Mysore Masala Dosa',
                quantity: 1,
                unit_price: 140,
                subtotal: 140,
              },
            ],
            item_count: 1,
            total_amount: 140,
            delivery_address: null,
          },
          order: null,
        });
      }
      if (url.endsWith('/api/chat/confirm') && options.method === 'POST') {
        confirmCallCount += 1;
        const body = JSON.parse(options.body);
        expect(body.session_id).toBe('sess_two_step');
        expect(body.confirm).toBe(true);
        expect(body.delivery_address).toBe('42 MG Road, Bengaluru');

        if (confirmCallCount === 1) {
          return jsonResponse({
            session_id: 'sess_two_step',
            user_id: 'u1',
            confirmed: false,
            reply: 'Order preview generated for your delivery address. Please review the order summary and confirm to place your order.',
            order: null,
            requires_confirmation: true,
            pending_order: {
              confirmation_token: 'conf_preview_99',
              restaurant_id: 2,
              restaurant_name: 'Dosa Darbar',
              items: [
                {
                  menu_item_id: 11,
                  item_name: 'Mysore Masala Dosa',
                  quantity: 1,
                  unit_price: 140,
                  subtotal: 140,
                },
              ],
              item_count: 1,
              total_amount: 140,
              delivery_address: '42 MG Road, Bengaluru',
            },
          });
        }

        return jsonResponse({
          session_id: 'sess_two_step',
          user_id: 'u1',
          confirmed: true,
          reply: 'Order #99 has been placed with status PLACED.',
          order: {
            id: 99,
            user_id: 'u1',
            restaurant_id: 2,
            restaurant_name: 'Dosa Darbar',
            total_amount: 140,
            order_status: 'PLACED',
            delivery_address: '42 MG Road, Bengaluru',
            created_at: '2026-12-24T09:00:00Z',
            items: [],
          },
          requires_confirmation: false,
          pending_order: null,
        });
      }
      return jsonResponse({});
    });

    render(<App />);

    const chatInput = await screen.findByLabelText(/Message Twiggy Genie/i);
    fireEvent.change(chatInput, { target: { value: 'Place my order' } });
    fireEvent.click(screen.getByRole('button', { name: /Send/i }));

    expect(await screen.findByRole('heading', { name: /Confirm Your Order/i })).toBeInTheDocument();

    const addrInput = screen.getByLabelText(/Delivery Address/i);
    fireEvent.change(addrInput, { target: { value: '42 MG Road, Bengaluru' } });
    fireEvent.click(screen.getByRole('button', { name: /Confirm Order/i }));

    expect(
      await screen.findByText(/Order preview generated for your delivery address/i)
    ).toBeInTheDocument();
    expect(confirmCallCount).toBe(1);
    expect(screen.queryByText(/Order #99 Confirmed/i)).not.toBeInTheDocument();

    // Active confirmation card remains interactive with refreshed address prefilled for second click
    const confirmButtons = screen.getAllByRole('button', { name: /Confirm Order/i });
    const enabledConfirmBtn = confirmButtons.find((btn) => !btn.disabled);
    expect(enabledConfirmBtn).toBeTruthy();
    fireEvent.click(enabledConfirmBtn);

    expect(await screen.findByText(/Order #99 Confirmed/i)).toBeInTheDocument();
    expect(confirmCallCount).toBe(2);
  });
});
