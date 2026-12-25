import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import App from '../App';
import { MenuItemCard } from '../components/MenuItemCard';
import { RestaurantCard } from '../components/RestaurantCard';

function jsonResponse(data, status = 200) {
  return Promise.resolve({
    ok: status >= 200 && status < 300,
    status,
    json: () => Promise.resolve(data),
  });
}

describe('P0.3.10 — Identity derivation, Genie Chat allergy modal, and real image rendering', () => {
  beforeEach(() => {
    window.localStorage.clear();
    window.sessionStorage.clear();
    vi.restoreAllMocks();
  });

  it('waits for auth profile, omits deprecated user_id on chat calls, and handles chat allergy confirmation', async () => {
    window.localStorage.setItem('twiggy_genie_access_token', 'jwt_user_real');
    window.localStorage.setItem('twiggy_genie_user_id', 'stale_proto_user_xyz');
    window.sessionStorage.setItem('twiggy_genie_active_session_id', 'sess_existing_1');

    const calls = [];
    const fetchMock = vi.fn((url, opts = {}) => {
      const u = String(url);
      const method = opts.method || 'GET';
      const body = opts.body ? JSON.parse(opts.body) : null;
      calls.push({ url: u, method, body });

      if (u.endsWith('/api/users/me')) {
        return jsonResponse({
          user_id: 'usr_real_123',
          email: 'real@example.com',
          full_name: 'Real User',
          city: 'Bengaluru',
          diet: 'veg',
          allergens: ['peanut'],
          food_preferences: [],
          onboarding_completed: true,
          onboarding_step: 4,
        });
      }
      if (u.endsWith('/api/chat/health')) {
        return jsonResponse({
          status: 'ok',
          llm_configured: true,
          llm_provider: 'gemini',
          llm_model: 'gemini-3.5-flash-lite',
          mcp_connected: true,
          discovered_tools: ['search_restaurants', 'get_menu', 'add_to_cart', 'view_cart', 'remove_cart_item', 'preview_order', 'place_order', 'track_order'],
        });
      }
      if (u.endsWith('/api/cart/me')) {
        return jsonResponse({
          id: 1,
          user_id: 'usr_real_123',
          restaurant_id: null,
          restaurant_name: null,
          items: [],
          item_count: 0,
          total_amount: 0,
        });
      }
      if (u.endsWith('/api/orders/me')) {
        return jsonResponse([]);
      }
      if (u.includes('/api/chat/sessions/sess_existing_1')) {
        return jsonResponse({
          session_id: 'sess_existing_1',
          user_id: 'usr_real_123',
          messages: [],
          requires_confirmation: false,
          pending_order: null,
        });
      }
      if (u.endsWith('/api/chat') && method === 'POST') {
        return jsonResponse({
          session_id: 'sess_existing_1',
          user_id: 'usr_real_123',
          reply: 'Please respond to the allergy warning dialog before adding Peanut Chikki.',
          tool_calls: [],
          requires_confirmation: false,
          pending_order: null,
          pending_allergy_warning: {
            code: 'allergy_acknowledgement_required',
            requires_allergy_acknowledgement: true,
            acknowledgement_token: 'aa_chat_tok_1',
            menu_item_id: 101,
            item_name: 'Peanut Chikki',
            quantity: 1,
            matched_allergens: ['peanut'],
            allergens_verified: true,
            purpose: 'cart_add',
            message:
              "You have declared an allergy to peanuts. 'Peanut Chikki' contains peanuts. Are you ordering this for someone else who is not allergic? This acknowledgement does not make the dish safe for you.",
          },
        });
      }
      if (u.endsWith('/api/cart/allergy-acknowledgements/aa_chat_tok_1/confirm') && method === 'POST') {
        return jsonResponse({
          acknowledgement_token: 'aa_chat_tok_1',
          menu_item_id: 101,
          item_name: 'Peanut Chikki',
          quantity: 1,
          matched_allergens: ['peanut'],
          purpose: 'cart_add',
          acknowledged: true,
          expires_at: '2026-12-25T13:30:00Z',
        });
      }
      if (u.endsWith('/api/cart/items') && method === 'POST') {
        return jsonResponse(
          {
            id: 1,
            user_id: 'usr_real_123',
            restaurant_id: 1,
            restaurant_name: 'Chaat Hub 1',
            items: [
              {
                id: 55,
                menu_item_id: 101,
                item_name: 'Peanut Chikki',
                quantity: 1,
                unit_price: 120,
                subtotal: 120,
                allergens: ['peanut'],
                allergens_verified: true,
                image_url: '/images/dishes/chikki.webp',
              },
            ],
            item_count: 1,
            total_amount: 120,
          },
          201
        );
      }
      return jsonResponse({ detail: 'Not mocked: ' + u }, 404);
    });
    vi.stubGlobal('fetch', fetchMock);

    window.history.pushState({}, '', '/chat');
    render(<App />);

    // Wait for session history load — must NOT include deprecated stale prototype user_id
    await waitFor(() => {
      expect(calls.some((c) => c.url.includes('/api/chat/sessions/sess_existing_1'))).toBe(true);
    });
    const histCall = calls.find((c) => c.url.includes('/api/chat/sessions/sess_existing_1'));
    expect(histCall.url).not.toContain('user_id=');
    expect(histCall.url).not.toContain('stale_proto_user_xyz');

    // Send a chat request that triggers a backend-owned allergy warning
    const input = await screen.findByPlaceholderText(/Ask Genie for dishes/i);
    fireEvent.change(input, { target: { value: 'Add 1 Peanut Chikki from Chaat Hub 1' } });
    fireEvent.submit(input.closest('form'));

    // Chat POST must omit deprecated user_id
    await waitFor(() => {
      expect(screen.getByRole('alertdialog')).toBeInTheDocument();
    });
    const chatCall = calls.find((c) => c.url.endsWith('/api/chat') && c.method === 'POST');
    expect(chatCall.body.user_id).toBeUndefined();

    // Exact required question & action labels
    expect(
      screen.getByText(
        "You have declared an allergy to peanuts. 'Peanut Chikki' contains peanuts. Are you ordering this for someone else who is not allergic? This acknowledgement does not make the dish safe for you."
      )
    ).toBeInTheDocument();
    const confirmBtn = screen.getByRole('button', {
      name: /Yes, I'm ordering for someone else — Continue\./i,
    });
    expect(
      screen.getByRole('button', { name: /No — Remove this item\./i })
    ).toBeInTheDocument();

    fireEvent.click(confirmBtn);

    await waitFor(() => {
      expect(
        calls.some((c) => c.url.endsWith('/api/cart/allergy-acknowledgements/aa_chat_tok_1/confirm'))
      ).toBe(true);
      expect(
        calls.some(
          (c) =>
            c.url.endsWith('/api/cart/items') &&
            c.method === 'POST' &&
            c.body?.allergy_acknowledgement_token === 'aa_chat_tok_1'
        )
      ).toBe(true);
    });
    expect(await screen.findByText(/explicit acknowledgement that it is for someone else/i)).toBeInTheDocument();
  });

  it('renders actual restaurant and dish photographs instead of placeholders when image_url is provided', () => {
    render(
      <div>
        <RestaurantCard
          restaurant={{
            id: 7,
            name: 'Chaat Hub 1',
            cuisine_type: 'South Indian',
            description: 'Fresh South Indian food',
            rating: 4.5,
            location: 'Bengaluru',
            is_open: true,
            is_available: true,
            image_url: '/images/restaurants/south-indian-2.webp',
          }}
        />
        <MenuItemCard
          item={{
            id: 57,
            name: 'Idli Sambar',
            price: 150,
            is_vegetarian: true,
            veg_type: 'veg',
            is_available: true,
            allergens: [],
            allergens_verified: true,
            image_url: '/images/dishes/idli-sambar.webp',
          }}
        />
      </div>
    );

    expect(screen.getByAltText('Chaat Hub 1')).toHaveAttribute(
      'src',
      '/images/restaurants/south-indian-2.webp'
    );
    expect(screen.getByAltText('Idli Sambar')).toHaveAttribute(
      'src',
      '/images/dishes/idli-sambar.webp'
    );
  });
});
