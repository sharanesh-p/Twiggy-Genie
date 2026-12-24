import React from 'react';
import { fireEvent, render, screen } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import App from '../App';
import { FoodImage } from '../components/FoodImage';

function jsonResponse(body, status = 200) {
  return Promise.resolve({
    ok: status >= 200 && status < 300,
    status,
    json: () => Promise.resolve(body),
  });
}

describe('Onboarding flow, preference catalog, geolocation fallback, and food imagery', () => {
  beforeEach(() => {
    window.localStorage.clear();
    window.sessionStorage.clear();
    window.history.pushState({}, '', '/');
    vi.restoreAllMocks();
  });

  it('walks through registration -> personal details -> food preferences -> location denial fallback -> personalized discovery', async () => {
    let profile = {
      user_id: 'usr_onb_1',
      email: 'onb@example.com',
      full_name: null,
      city: '',
      delivery_address: null,
      latitude: null,
      longitude: null,
      diet: 'veg',
      allergens: [],
      food_preferences: [],
      default_budget: null,
      is_eval: false,
      onboarding_completed: false,
      onboarding_step: 1,
      created_at: '2026-12-24T10:00:00Z',
      updated_at: '2026-12-24T10:00:00Z',
    };

    const catalogItems = [
      {
        name: 'Masala Dosa',
        slug: 'masala-dosa',
        image_url: '/images/dishes/masala-dosa.webp',
        sample_dataset_id: 'D0002',
        variant_count: 5,
        matching_dish_count: 70,
        restaurant_count: 50,
        veg_types: ['veg'],
        cuisines: ['South Indian'],
        jain_friendly: false,
        allergens: [],
        min_price: 120,
        max_price: 320,
      },
      {
        name: 'Paneer Butter Masala',
        slug: 'paneer-butter-masala',
        image_url: '/images/dishes/paneer-butter-masala.webp',
        sample_dataset_id: 'D0010',
        variant_count: 5,
        matching_dish_count: 65,
        restaurant_count: 45,
        veg_types: ['veg'],
        cuisines: ['North Indian'],
        jain_friendly: false,
        allergens: ['dairy'],
        min_price: 200,
        max_price: 380,
      },
    ];

    // Mock denied geolocation
    Object.defineProperty(globalThis.navigator, 'geolocation', {
      configurable: true,
      value: {
        getCurrentPosition: (_ok, err) => err({ code: 1 }),
      },
    });

    globalThis.fetch = vi.fn(async (url, options = {}) => {
      const s = String(url);
      if (s.includes('/api/chat/health')) {
        return jsonResponse({ status: 'ok', llm_configured: true, mcp_connected: true, discovered_tools: [] });
      }
      if (s.endsWith('/api/auth/register') && options.method === 'POST') {
        return jsonResponse({ access_token: 'jwt_onb', token_type: 'Bearer', user: profile }, 201);
      }
      if (s.includes('/api/users/me') && options.method === 'PATCH') {
        const body = JSON.parse(options.body);
        profile = {
          ...profile,
          ...body,
          ...(body.onboarding_completed ? { onboarding_step: 4 } : {}),
        };
        return jsonResponse(profile);
      }
      if (s.includes('/api/users/me')) return jsonResponse(profile);
      if (s.includes('/api/preferences/catalog')) {
        const term = new URL(s).searchParams.get('search') || '';
        const filtered = term
          ? catalogItems.filter((i) => i.name.toLowerCase().includes(term.toLowerCase()))
          : catalogItems;
        return jsonResponse({ total_canonical_dishes: 46, count: filtered.length, items: filtered });
      }
      if (s.includes('/api/restaurants/recommendations')) {
        return jsonResponse({
          diet: profile.diet,
          excluded_allergens: profile.allergens,
          city: profile.city,
          has_coordinates: false,
          food_preferences: profile.food_preferences,
          recommended_restaurants: [
            {
              restaurant: {
                id: 1,
                dataset_id: 'R001',
                name: 'South Hub',
                description: 'Fresh dosas',
                cuisine_type: 'South Indian',
                location: 'Bengaluru',
                rating: 4.7,
                is_open: true,
                is_available: true,
                image_url: '/images/restaurants/south-indian-1.webp',
              },
              safe_dish_count: 10,
              preference_match_count: 1,
              matches_city: true,
            },
          ],
          recommended_dishes: [],
        });
      }
      if (s.includes('/api/restaurants')) {
        return jsonResponse([
          {
            id: 1,
            dataset_id: 'R001',
            name: 'South Hub',
            description: 'Fresh dosas',
            cuisine_type: 'South Indian',
            location: 'Bengaluru',
            rating: 4.7,
            is_open: true,
            is_available: true,
            image_url: '/images/restaurants/south-indian-1.webp',
          },
        ]);
      }
      if (s.includes('/api/cart/me')) {
        return jsonResponse({ id: null, user_id: 'usr_onb_1', restaurant_id: null, restaurant_name: null, items: [], item_count: 0, total_amount: 0 });
      }
      if (s.includes('/api/orders/me')) return jsonResponse([]);
      return jsonResponse({});
    });

    // Register on /signup -> enters /onboarding/personal
    window.history.pushState({}, '', '/signup');
    render(<App />);
    fireEvent.change(await screen.findByLabelText(/Email Address/i), { target: { value: 'onb@example.com' } });
    fireEvent.change(screen.getByLabelText(/Password \(min 8 characters\)/i), { target: { value: 'StrongPass!123' } });
    fireEvent.change(screen.getByLabelText(/^Confirm Password$/i), { target: { value: 'StrongPass!123' } });
    fireEvent.click(screen.getByRole('button', { name: /^Create Account$/i }));

    // Step 1: Personal Details
    expect(await screen.findByRole('heading', { name: /Tell us about yourself/i })).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText(/Your Name/i), { target: { value: 'Meera Krishnan' } });
    fireEvent.click(screen.getByRole('radio', { name: /Eggetarian/i }));
    fireEvent.click(screen.getByRole('button', { name: /^Peanut$/i }));
    fireEvent.click(screen.getByRole('button', { name: /Continue to Food Preferences/i }));

    // Step 2: Food Preferences with search & multi-select
    expect(await screen.findByRole('heading', { name: /Tell us what you like\?/i })).toBeInTheDocument();
    expect(await screen.findByText('Masala Dosa')).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText(/Search food preferences/i), { target: { value: 'Masala' } });
    fireEvent.click(await screen.findByRole('button', { name: /Masala Dosa/i }));
    fireEvent.click(screen.getByRole('button', { name: /^Done$/i }));

    // Step 3: Location Setup — denied permission falls back gracefully to manual entry
    expect(await screen.findByRole('heading', { name: /Set your location to start exploring restaurants near you/i })).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: /Enable Device Location/i }));
    expect(await screen.findByText(/permission was denied/i)).toBeInTheDocument();

    fireEvent.change(screen.getByLabelText(/Or type another city/i), { target: { value: 'Bengaluru' } });
    fireEvent.change(screen.getByLabelText(/Delivery Address/i), { target: { value: '12 MG Road, Bengaluru' } });
    fireEvent.click(screen.getByRole('button', { name: /Finish & Explore Food/i }));

    // Personalized home page rendered
    expect(await screen.findByRole('heading', { name: /For You, Meera/i })).toBeInTheDocument();
    expect(await screen.findByText(/Picked For Your Taste/i)).toBeInTheDocument();
    expect(profile.onboarding_completed).toBe(true);
    expect(profile.food_preferences).toEqual(['Masala Dosa']);
  });

  it('resumes incomplete onboarding at the saved step on login', async () => {
    globalThis.fetch = vi.fn(async (url) => {
      const s = String(url);
      if (s.includes('/api/chat/health')) {
        return jsonResponse({ status: 'ok', llm_configured: true, mcp_connected: true, discovered_tools: [] });
      }
      if (s.endsWith('/api/auth/login')) {
        return jsonResponse({
          access_token: 'jwt_resume',
          token_type: 'Bearer',
          user: {
            user_id: 'usr_resume',
            email: 'resume@example.com',
            full_name: 'Arun',
            city: '',
            diet: 'veg',
            allergens: [],
            food_preferences: ['Masala Dosa'],
            onboarding_completed: false,
            onboarding_step: 3,
            is_eval: false,
            created_at: '2026-12-24T10:00:00Z',
            updated_at: '2026-12-24T10:00:00Z',
          },
        });
      }
      return jsonResponse([]);
    });

    window.history.pushState({}, '', '/login');
    render(<App />);
    fireEvent.change(await screen.findByLabelText(/Email Address/i), { target: { value: 'resume@example.com' } });
    fireEvent.change(screen.getByLabelText(/^Password$/i), { target: { value: 'StrongPass!123' } });
    fireEvent.click(screen.getByRole('button', { name: /^Sign In$/i }));

    expect(await screen.findByRole('heading', { name: /Set your location to start exploring restaurants near you/i })).toBeInTheDocument();
  });

  it('renders graceful placeholder when image fails to load or is missing', () => {
    const { rerender } = render(
      <FoodImage src="/images/dishes/missing.webp" alt="Masala Dosa" variant="dish" />
    );
    const img = screen.getByRole('img', { name: 'Masala Dosa' });
    expect(img).toHaveAttribute('loading', 'lazy');
    fireEvent.error(img);
    expect(screen.getByRole('img', { name: 'Masala Dosa' })).toHaveClass('food-image-fallback');

    rerender(
      <FoodImage src={null} alt="South Kitchen" variant="restaurant" showFallbackLabel />
    );
    expect(screen.getByText('South Kitchen')).toBeInTheDocument();
  });
});
