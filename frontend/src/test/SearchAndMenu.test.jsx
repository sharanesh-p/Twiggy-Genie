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

const ONBOARDED_SEARCH_USER = {
  user_id: 'usr_1',
  email: 'search@example.com',
  full_name: 'Search User',
  diet: 'veg',
  allergens: [],
  city: 'Chennai',
  is_eval: false,
  onboarding_completed: true,
  onboarding_step: 4,
};

describe('Food search accuracy, contradictory empty states, and dedicated menu view', () => {
  beforeEach(() => {
    window.localStorage.clear();
    window.sessionStorage.clear();
    window.history.pushState({}, '', '/');
    vi.restoreAllMocks();
  });

  it('shows matching dishes without "No restaurants found", handles switching queries, and resets cleanly', async () => {
    window.localStorage.setItem('twiggy_genie_access_token', 'jwt_search_test');
    window.history.pushState({}, '', '/restaurants');
    const fetchMock = vi.fn(async (url) => {
      const s = String(url);
      if (s.includes('/api/users/me')) {
        return jsonResponse(ONBOARDED_SEARCH_USER);
      }
      if (s.includes('/api/chat/health')) {
        return jsonResponse({ status: 'ok', llm_configured: true, mcp_connected: true, discovered_tools: [] });
      }
      if (s.includes('/api/cart/me')) {
        return jsonResponse({ id: null, user_id: 'u1', restaurant_id: null, restaurant_name: null, items: [], item_count: 0, total_amount: 0 });
      }
      if (s.includes('/api/orders/me')) return jsonResponse([]);

      if (s.includes('/api/restaurants/food-search')) {
        if (s.includes('Chettinad')) {
          return jsonResponse({
            query: 'Chettinad Chicken',
            count: 2,
            results: [
              {
                restaurant: {
                  id: 10,
                  name: 'Madurai Spice House',
                  cuisine_type: 'South Indian',
                  city: 'Chennai',
                  location: 'Chennai',
                  rating: 4.7,
                  is_open: true,
                  is_available: true,
                },
                item: {
                  id: 101,
                  restaurant_id: 10,
                  name: 'Chettinad Chicken Curry',
                  price: 320,
                  is_vegetarian: false,
                  veg_type: 'nonveg',
                  is_available: true,
                },
                relevance_score: 10,
              },
              {
                restaurant: {
                  id: 11,
                  name: 'Closed Coastal Diner',
                  cuisine_type: 'Seafood',
                  city: 'Chennai',
                  location: 'Chennai',
                  rating: 4.2,
                  is_open: false,
                  is_available: false,
                },
                item: {
                  id: 102,
                  restaurant_id: 11,
                  name: 'Chettinad Chicken Fry',
                  price: 290,
                  is_vegetarian: false,
                  veg_type: 'nonveg',
                  is_available: true,
                },
                relevance_score: 9,
              },
            ],
          });
        }
        if (s.includes('Dragonfruit')) {
          return jsonResponse({ query: 'Dragonfruit Pizza', count: 0, results: [] });
        }
        if (s.includes('Tiffin')) {
          return jsonResponse({ query: 'Tiffin', count: 0, results: [] });
        }
        return jsonResponse({
          query: 'Dosa',
          count: 1,
          results: [
            {
              restaurant: {
                id: 12,
                name: 'Tiffin Express',
                cuisine_type: 'South Indian',
                city: 'Bengaluru',
                location: 'Bengaluru',
                rating: 4.5,
                is_open: true,
                is_available: true,
              },
              item: {
                id: 201,
                restaurant_id: 12,
                name: 'Out Of Stock Dosa',
                price: 120,
                is_vegetarian: true,
                veg_type: 'veg',
                is_available: false,
              },
              relevance_score: 9,
            },
          ],
        });
      }

      if (s.includes('/api/restaurants')) {
        if (s.includes('search=Chettinad')) return jsonResponse([]);
        if (s.includes('search=Dragonfruit')) return jsonResponse([]);
        if (s.includes('search=Tiffin')) {
          return jsonResponse([
            {
              id: 12,
              name: 'Tiffin Express',
              description: 'Fresh dosas.',
              cuisine_type: 'South Indian',
              city: 'Bengaluru',
              location: 'Bengaluru',
              rating: 4.5,
              is_open: true,
              is_available: true,
            },
          ]);
        }
        return jsonResponse([
          {
            id: 10,
            name: 'Madurai Spice House',
            description: 'Authentic Chettinad dishes.',
            cuisine_type: 'South Indian',
            city: 'Chennai',
            location: 'Chennai',
            rating: 4.7,
            is_open: true,
            is_available: true,
          },
        ]);
      }

      return jsonResponse({});
    });
    globalThis.fetch = fetchMock;

    render(<App />);
    expect(await screen.findByText('Madurai Spice House')).toBeInTheDocument();

    // Dish search with empty restaurant-name results -> shows dishes WITHOUT "No restaurants found"
    const searchInput = screen.getByLabelText(/Search restaurants or dishes/i);
    fireEvent.change(searchInput, { target: { value: 'Chettinad Chicken' } });
    fireEvent.click(screen.getByRole('button', { name: /^Search$/i }));

    expect(await screen.findByText('Chettinad Chicken Curry')).toBeInTheDocument();
    expect(screen.getByText('Madurai Spice House')).toBeInTheDocument();
    expect(screen.getByText('Closed Coastal Diner')).toBeInTheDocument();
    expect(screen.queryByText(/No restaurants found/i)).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: /Restaurant Unavailable/i })).toBeDisabled();

    // Switch to dish search with out-of-stock item -> unavailable dish disabled
    fireEvent.change(searchInput, { target: { value: 'Dosa' } });
    fireEvent.click(screen.getByRole('button', { name: /^Search$/i }));
    expect(await screen.findByText('Out Of Stock Dosa')).toBeInTheDocument();
    expect(screen.queryByText('Chettinad Chicken Curry')).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: /Out of Stock/i })).toBeDisabled();

    // Genuinely empty combined search -> single combined empty message
    fireEvent.change(searchInput, { target: { value: 'Dragonfruit Pizza' } });
    fireEvent.click(screen.getByRole('button', { name: /^Search$/i }));
    expect(await screen.findByText(/No matching restaurants or dishes found/i)).toBeInTheDocument();

    // Restaurant name match with no dish matches
    fireEvent.change(searchInput, { target: { value: 'Tiffin' } });
    fireEvent.click(screen.getByRole('button', { name: /^Search$/i }));
    expect(await screen.findByText('Tiffin Express')).toBeInTheDocument();

    // Reset clears inputs & reloads default restaurant list
    fireEvent.click(screen.getByRole('button', { name: /^Reset$/i }));
    expect(searchInput.value).toBe('');
    expect(await screen.findByText('Madurai Spice House')).toBeInTheDocument();
  });

  it('opens dedicated menu view hiding restaurant grid, applies menu filters, preserves search on Back, and posts authenticated Add to Cart', async () => {
    window.localStorage.setItem('twiggy_genie_access_token', 'jwt_valid_token');
    window.history.pushState({}, '', '/restaurants');
    let addCartCalled = false;

    const fetchMock = vi.fn(async (url, options = {}) => {
      const s = String(url);
      if (s.includes('/api/users/me')) {
        return jsonResponse({ ...ONBOARDED_SEARCH_USER, email: 'test@example.com' });
      }
      if (s.includes('/api/chat/health')) {
        return jsonResponse({ status: 'ok', llm_configured: true, mcp_connected: true, discovered_tools: [] });
      }
      if (s.includes('/api/cart/me')) {
        return jsonResponse({ id: null, user_id: 'usr_1', restaurant_id: null, restaurant_name: null, items: [], item_count: 0, total_amount: 0 });
      }
      if (s.includes('/api/cart/items') && options.method === 'POST') {
        expect(options.headers.Authorization).toBe('Bearer jwt_valid_token');
        addCartCalled = true;
        return jsonResponse({ id: 1, user_id: 'usr_1', restaurant_id: 10, restaurant_name: 'Madurai Spice House', items: [], item_count: 1, total_amount: 240 }, 201);
      }
      if (s.includes('/api/orders/me')) return jsonResponse([]);
      if (s.includes('/api/restaurants/10/menu')) {
        if (s.includes('veg_type=veg')) {
          return jsonResponse([
            { id: 501, restaurant_id: 10, name: 'Veg Kurma', category: 'Mains', price: 240, is_vegetarian: true, veg_type: 'veg', is_available: true },
          ]);
        }
        return jsonResponse([
          { id: 501, restaurant_id: 10, name: 'Veg Kurma', category: 'Mains', price: 240, is_vegetarian: true, veg_type: 'veg', is_available: true },
          { id: 502, restaurant_id: 10, name: 'Mutton Fry', category: 'Starters', price: 390, is_vegetarian: false, veg_type: 'nonveg', is_available: true },
        ]);
      }
      if (s.includes('/api/restaurants/food-search')) {
        return jsonResponse({
          query: 'Kurma',
          count: 1,
          results: [
            {
              restaurant: { id: 10, name: 'Madurai Spice House', cuisine_type: 'South Indian', city: 'Chennai', location: 'Chennai', rating: 4.7, is_open: true, is_available: true },
              item: { id: 501, restaurant_id: 10, name: 'Veg Kurma', price: 240, is_vegetarian: true, veg_type: 'veg', is_available: true },
              relevance_score: 10,
            },
          ],
        });
      }
      if (s.includes('/api/restaurants')) {
        return jsonResponse([
          { id: 10, name: 'Madurai Spice House', description: 'South Indian kitchen.', cuisine_type: 'South Indian', city: 'Chennai', location: 'Chennai', rating: 4.7, is_open: true, is_available: true },
        ]);
      }
      return jsonResponse({});
    });
    globalThis.fetch = fetchMock;

    render(<App />);
    const searchInput = await screen.findByLabelText(/Search restaurants or dishes/i);
    fireEvent.change(searchInput, { target: { value: 'Kurma' } });
    fireEvent.click(screen.getByRole('button', { name: /^Search$/i }));
    expect(await screen.findByText('Veg Kurma')).toBeInTheDocument();

    // Open dedicated menu view from matching dish card's View Menu button
    fireEvent.click(screen.getByRole('button', { name: /^View Menu$/i }));
    expect(await screen.findByText('Mutton Fry')).toBeInTheDocument();
    // Discovery search input is hidden while dedicated menu view is active
    expect(screen.queryByLabelText(/Search restaurants or dishes/i)).not.toBeInTheDocument();

    // Filter menu to veg only -> Mutton Fry removed
    fireEvent.change(screen.getByLabelText(/Filter menu by dietary type/i), { target: { value: 'veg' } });
    await waitFor(() => {
      expect(screen.queryByText('Mutton Fry')).not.toBeInTheDocument();
    });
    expect(screen.getByText('Veg Kurma')).toBeInTheDocument();

    // Authenticated Add to Cart succeeds
    fireEvent.click(screen.getByRole('button', { name: /\+ Add/i }));
    await waitFor(() => {
      expect(addCartCalled).toBe(true);
    });

    // Back to Restaurants restores prior search term and results
    fireEvent.click(screen.getByRole('button', { name: /Back to Restaurants/i }));
    const restoredInput = await screen.findByLabelText(/Search restaurants or dishes/i);
    expect(restoredInput.value).toBe('Kurma');
    expect(screen.getByText('Veg Kurma')).toBeInTheDocument();
  });

  it('suppresses contradictory "No restaurants found" assistant text when structured dish results exist', async () => {
    window.localStorage.setItem('twiggy_genie_access_token', 'jwt_chat_search');
    window.history.pushState({}, '', '/chat');
    const fetchMock = vi.fn(async (url, options = {}) => {
      const s = String(url);
      if (s.includes('/api/users/me')) {
        return jsonResponse(ONBOARDED_SEARCH_USER);
      }
      if (s.includes('/api/chat/health')) {
        return jsonResponse({ status: 'ok', llm_configured: true, mcp_connected: true, discovered_tools: ['search_restaurants'] });
      }
      if (s.includes('/api/cart/me')) {
        return jsonResponse({ id: null, user_id: 'u1', restaurant_id: null, restaurant_name: null, items: [], item_count: 0, total_amount: 0 });
      }
      if (s.includes('/api/orders/me')) return jsonResponse([]);
      if (s.endsWith('/api/chat') && options.method === 'POST') {
        return jsonResponse({
          session_id: 'sess_contradiction',
          user_id: 'u1',
          reply: 'No restaurants found. Chettinad Chicken is available below.',
          tool_calls: [
            {
              tool_name: 'search_restaurants',
              arguments: { search: 'Chettinad Chicken' },
              is_error: false,
              result: {
                success: true,
                match_type: 'food_items',
                restaurants: [],
                matching_items: [
                  {
                    restaurant_id: 10,
                    restaurant_name: 'Madurai Spice House',
                    restaurant_is_available: true,
                    menu_item_id: 101,
                    name: 'Chettinad Chicken Curry',
                    price: 320,
                    is_vegetarian: false,
                    veg_type: 'nonveg',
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
      return jsonResponse({});
    });
    globalThis.fetch = fetchMock;

    render(<App />);
    const input = await screen.findByLabelText(/Message Twiggy Genie/i);
    fireEvent.change(input, { target: { value: 'Chettinad Chicken' } });
    fireEvent.click(screen.getByRole('button', { name: /Send/i }));

    expect(await screen.findByText('Chettinad Chicken Curry')).toBeInTheDocument();
    expect(screen.queryByText(/No restaurants found/i)).not.toBeInTheDocument();
    expect(screen.getByText(/Chettinad Chicken is available below/i)).toBeInTheDocument();
  });

  it('forwards user coordinates for ETA and resets dedicated menu filters cleanly', async () => {
    window.localStorage.setItem('twiggy_genie_access_token', 'jwt_coords_menu');
    window.history.pushState({}, '', '/restaurants');
    const seenUrls = [];
    const fetchMock = vi.fn(async (url) => {
      const s = String(url);
      seenUrls.push(s);
      if (s.includes('/api/users/me')) {
        return jsonResponse({
          ...ONBOARDED_SEARCH_USER,
          latitude: 12.9716,
          longitude: 77.5946,
        });
      }
      if (s.includes('/api/chat/health')) {
        return jsonResponse({ status: 'ok', llm_configured: true, mcp_connected: true, discovered_tools: [] });
      }
      if (s.includes('/api/cart/me')) {
        return jsonResponse({ id: null, user_id: 'u1', restaurant_id: null, restaurant_name: null, items: [], item_count: 0, total_amount: 0 });
      }
      if (s.includes('/api/orders/me')) return jsonResponse([]);
      if (s.includes('/api/restaurants/recommendations')) {
        return jsonResponse({
          diet: 'veg',
          excluded_allergens: [],
          city: 'Chennai',
          has_coordinates: true,
          food_preferences: [],
          recommended_restaurants: [],
          recommended_dishes: [],
        });
      }
      if (s.includes('/api/restaurants/10/menu')) {
        if (s.includes('veg_type=veg')) {
          return jsonResponse([
            { id: 101, restaurant_id: 10, name: 'Veg Masala Dosa', price: 140, is_vegetarian: true, veg_type: 'veg', is_available: true },
          ]);
        }
        return jsonResponse([
          { id: 101, restaurant_id: 10, name: 'Veg Masala Dosa', price: 140, is_vegetarian: true, veg_type: 'veg', is_available: true },
          { id: 102, restaurant_id: 10, name: 'Egg Dosa', price: 170, is_vegetarian: false, veg_type: 'egg', is_available: true },
        ]);
      }
      if (s.includes('/api/restaurants')) {
        return jsonResponse([
          {
            id: 10,
            name: 'Madurai Spice House',
            description: 'South Indian kitchen.',
            cuisine_type: 'South Indian',
            city: 'Bengaluru',
            location: 'Bengaluru',
            rating: 4.7,
            is_open: true,
            is_available: true,
            estimated_eta_minutes: 18,
          },
        ]);
      }
      return jsonResponse({});
    });
    globalThis.fetch = fetchMock;

    render(<App />);
    expect(await screen.findByText('Madurai Spice House')).toBeInTheDocument();
    expect(seenUrls.some((u) => u.includes('origin_lat=12.9716') && u.includes('origin_lng=77.5946'))).toBe(true);

    fireEvent.click(screen.getByRole('button', { name: /Browse Menu/i }));
    expect(await screen.findByText('Egg Dosa')).toBeInTheDocument();

    fireEvent.change(screen.getByLabelText(/Filter menu by dietary type/i), { target: { value: 'veg' } });
    await waitFor(() => expect(screen.queryByText('Egg Dosa')).not.toBeInTheDocument());

    fireEvent.click(screen.getByRole('button', { name: /Reset Filters/i }));
    expect(await screen.findByText('Egg Dosa')).toBeInTheDocument();
    expect(screen.getByText('Veg Masala Dosa')).toBeInTheDocument();
  });
});
