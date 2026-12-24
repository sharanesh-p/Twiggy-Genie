import React from 'react';
import { fireEvent, render, screen } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import App from '../App';

function jsonResponse(body, status = 200) {
  return Promise.resolve({
    ok: status >= 200 && status < 300,
    status,
    json: () => Promise.resolve(body),
  });
}

describe('Onboarding-first application entry flow', () => {
  beforeEach(() => {
    window.localStorage.clear();
    window.sessionStorage.clear();
    window.history.pushState({}, '', '/');
    vi.restoreAllMocks();
  });

  it('shows standalone Login at / for signed-out visitors without flashing Genie Chat', async () => {
    globalThis.fetch = vi.fn(async () => jsonResponse({ status: 'ok', llm_configured: true, mcp_connected: true, discovered_tools: [] }));
    render(<App />);

    expect(await screen.findByRole('heading', { name: /Sign in to Twiggy Genie/i })).toBeInTheDocument();
    expect(screen.getByRole('link', { name: /Create an account/i })).toHaveAttribute('href', '/signup');
    expect(screen.queryByText(/Welcome to Twiggy Genie/i)).not.toBeInTheDocument();
    expect(screen.queryByLabelText(/Main navigation/i)).not.toBeInTheDocument();
  });

  it.each(['/restaurants', '/cart', '/orders', '/chat'])(
    'redirects signed-out direct navigation from %s to /login',
    async (protectedPath) => {
      globalThis.fetch = vi.fn(async () => jsonResponse({ status: 'ok', llm_configured: true, mcp_connected: true, discovered_tools: [] }));
      window.history.pushState({}, '', protectedPath);
      render(<App />);

      expect(await screen.findByRole('heading', { name: /Sign in to Twiggy Genie/i })).toBeInTheDocument();
      expect(window.location.pathname).toBe('/login');
    }
  );

  it('redirects completed returning user opening / straight to /restaurants (skips onboarding)', async () => {
    window.localStorage.setItem('twiggy_genie_access_token', 'jwt_completed');
    globalThis.fetch = vi.fn(async (url) => {
      const s = String(url);
      if (s.includes('/api/users/me')) {
        return jsonResponse({
          user_id: 'usr_done',
          email: 'done@example.com',
          full_name: 'Done User',
          city: 'Bengaluru',
          diet: 'veg',
          allergens: [],
          food_preferences: ['Idli Sambar'],
          is_eval: false,
          onboarding_completed: true,
          onboarding_step: 4,
        });
      }
      if (s.includes('/api/chat/health')) {
        return jsonResponse({ status: 'ok', llm_configured: true, mcp_connected: true, discovered_tools: [] });
      }
      if (s.includes('/api/restaurants')) {
        return jsonResponse([
          { id: 1, name: 'Done Kitchen', description: 'Ready', cuisine_type: 'South Indian', city: 'Bengaluru', location: 'Bengaluru', rating: 4.6, is_open: true, is_available: true },
        ]);
      }
      return jsonResponse([]);
    });

    render(<App />);
    expect(await screen.findByText('Done Kitchen')).toBeInTheDocument();
    expect(window.location.pathname).toBe('/restaurants');
    expect(screen.queryByRole('heading', { name: /Tell us about yourself/i })).not.toBeInTheDocument();
  });

  it('resumes incomplete returning user at their saved onboarding step on / and on refresh', async () => {
    window.localStorage.setItem('twiggy_genie_access_token', 'jwt_step2');
    globalThis.fetch = vi.fn(async (url) => {
      const s = String(url);
      if (s.includes('/api/users/me')) {
        return jsonResponse({
          user_id: 'usr_step2',
          email: 'step2@example.com',
          full_name: 'Step Two User',
          city: '',
          diet: 'jain',
          allergens: ['peanut'],
          food_preferences: [],
          is_eval: false,
          onboarding_completed: false,
          onboarding_step: 2,
        });
      }
      if (s.includes('/api/preferences/catalog')) {
        return jsonResponse({
          total_canonical_dishes: 1,
          count: 1,
          items: [
            { name: 'Idli Sambar', veg_type: 'veg', jain_friendly: true, allergens: [], image_url: '' },
          ],
        });
      }
      if (s.includes('/api/chat/health')) {
        return jsonResponse({ status: 'ok', llm_configured: true, mcp_connected: true, discovered_tools: [] });
      }
      return jsonResponse([]);
    });

    // Opening / routes to step 2 (Food Preferences)
    const first = render(<App />);
    expect(await screen.findByRole('heading', { name: /Tell us what you like\?/i })).toBeInTheDocument();
    expect(window.location.pathname).toBe('/onboarding/preferences');
    first.unmount();

    // Opening /restaurants directly also routes back to step 2 (no bypass, no loop)
    window.history.pushState({}, '', '/restaurants');
    render(<App />);
    expect(await screen.findByRole('heading', { name: /Tell us what you like\?/i })).toBeInTheDocument();
    expect(window.location.pathname).toBe('/onboarding/preferences');
  });

  it('keeps Genie Chat, New Chat, and recent session navigation working on /chat after onboarding', async () => {
    window.localStorage.setItem('twiggy_genie_access_token', 'jwt_chat_ok');
    globalThis.fetch = vi.fn(async (url, options = {}) => {
      const s = String(url);
      if (s.includes('/api/users/me')) {
        return jsonResponse({
          user_id: 'usr_chat',
          email: 'chat@example.com',
          full_name: 'Chat User',
          city: 'Bengaluru',
          diet: 'veg',
          allergens: [],
          is_eval: false,
          onboarding_completed: true,
          onboarding_step: 4,
        });
      }
      if (s.includes('/api/chat/health')) {
        return jsonResponse({ status: 'ok', llm_configured: true, mcp_connected: true, discovered_tools: [] });
      }
      if (s.endsWith('/api/chat') && options.method === 'POST') {
        return jsonResponse({
          session_id: 'sess_entry_1',
          user_id: 'usr_chat',
          reply: 'Here are great South Indian spots.',
          tool_calls: [],
          requires_confirmation: false,
          pending_order: null,
          order: null,
        });
      }
      if (s.includes('/api/restaurants')) {
        return jsonResponse([
          { id: 1, name: 'Home Cafe', description: 'Open', cuisine_type: 'South Indian', city: 'Bengaluru', location: 'Bengaluru', rating: 4.5, is_open: true, is_available: true },
        ]);
      }
      return jsonResponse([]);
    });

    window.history.pushState({}, '', '/restaurants');
    render(<App />);
    expect(await screen.findByText('Home Cafe')).toBeInTheDocument();

    // Navigate to Genie Chat (/chat) via sidebar
    fireEvent.click(screen.getByRole('link', { name: /Genie Chat/i }));
    expect(await screen.findByText(/Welcome to Twiggy Genie/i)).toBeInTheDocument();
    expect(window.location.pathname).toBe('/chat');

    // Send a message to create a recent session
    const input = screen.getByLabelText(/Message Twiggy Genie/i);
    fireEvent.change(input, { target: { value: 'Hi Genie' } });
    fireEvent.click(screen.getByRole('button', { name: /Send/i }));
    expect(await screen.findByText('Here are great South Indian spots.')).toBeInTheDocument();

    // New Chat stays on /chat and resets message view
    fireEvent.click(screen.getByRole('button', { name: /New Chat/i }));
    expect(window.location.pathname).toBe('/chat');
    expect(await screen.findByText(/Welcome to Twiggy Genie/i)).toBeInTheDocument();
  });

  it('prevents account data leakage across logout and login on root /', async () => {
    window.localStorage.setItem('twiggy_genie_access_token', 'jwt_alice');
    globalThis.fetch = vi.fn(async (url, options = {}) => {
      const s = String(url);
      const auth = options?.headers?.Authorization || '';
      if (s.includes('/api/users/me')) {
        if (auth.includes('jwt_bob')) {
          return jsonResponse({
            user_id: 'usr_bob',
            email: 'bob@example.com',
            full_name: 'Bob',
            city: 'Chennai',
            diet: 'nonveg',
            allergens: [],
            food_preferences: [],
            is_eval: false,
            onboarding_completed: true,
            onboarding_step: 4,
          });
        }
        return jsonResponse({
          user_id: 'usr_alice',
          email: 'alice@example.com',
          full_name: 'Alice',
          city: 'Bengaluru',
          diet: 'jain',
          allergens: ['peanut'],
          food_preferences: ['Idli Sambar'],
          is_eval: false,
          onboarding_completed: true,
          onboarding_step: 4,
        });
      }
      if (s.endsWith('/api/auth/login') && options.method === 'POST') {
        return jsonResponse({
          access_token: 'jwt_bob',
          token_type: 'Bearer',
          user: {
            user_id: 'usr_bob',
            email: 'bob@example.com',
            full_name: 'Bob',
            city: 'Chennai',
            diet: 'nonveg',
            allergens: [],
            food_preferences: [],
            is_eval: false,
            onboarding_completed: true,
            onboarding_step: 4,
          },
        });
      }
      if (s.includes('/api/chat/health')) {
        return jsonResponse({ status: 'ok', llm_configured: true, mcp_connected: true, discovered_tools: [] });
      }
      if (s.includes('/api/restaurants')) {
        return jsonResponse([]);
      }
      return jsonResponse([]);
    });

    window.history.pushState({}, '', '/account');
    render(<App />);
    expect((await screen.findAllByText('alice@example.com')).length).toBeGreaterThanOrEqual(1);

    fireEvent.click(screen.getByRole('button', { name: /Sign Out/i }));
    expect(await screen.findByRole('heading', { name: /Sign in to Twiggy Genie/i })).toBeInTheDocument();

    fireEvent.change(screen.getByLabelText(/Email Address/i), { target: { value: 'bob@example.com' } });
    fireEvent.change(screen.getByLabelText(/^Password$/i), { target: { value: 'Password123!' } });
    fireEvent.click(screen.getByRole('button', { name: /^Sign In$/i }));

    expect(await screen.findByRole('link', { name: /Open profile for Bob/i })).toBeInTheDocument();
    expect(window.location.pathname).toBe('/restaurants');
    fireEvent.click(screen.getByRole('link', { name: /Open profile for Bob/i }));
    expect((await screen.findAllByText('bob@example.com')).length).toBeGreaterThanOrEqual(1);
    expect(screen.queryByText('alice@example.com')).not.toBeInTheDocument();
    expect(screen.queryByText('Idli Sambar')).not.toBeInTheDocument();
  });
});
