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

describe('Egg allergy / Eggetarian conflict guard and full-screen onboarding', () => {
  beforeEach(() => {
    window.localStorage.clear();
    window.sessionStorage.clear();
    window.history.pushState({}, '', '/');
    vi.restoreAllMocks();
  });

  it('prevents Egg + Eggetarian conflict in both orders during onboarding', async () => {
    window.localStorage.setItem('twiggy_genie_access_token', 'jwt_egg_guard');
    globalThis.fetch = vi.fn(async (url) => {
      const s = String(url);
      if (s.includes('/api/users/me')) {
        return jsonResponse({
          user_id: 'usr_egg_guard',
          email: 'egg@example.com',
          full_name: 'Riya',
          city: '',
          diet: 'veg',
          allergens: [],
          food_preferences: [],
          is_eval: false,
          onboarding_completed: false,
          onboarding_step: 1,
        });
      }
      if (s.includes('/api/chat/health')) {
        return jsonResponse({ status: 'ok', llm_configured: true, mcp_connected: true, discovered_tools: [] });
      }
      return jsonResponse([]);
    });

    render(<App />);

    // Full-screen onboarding shell present
    expect(await screen.findByRole('heading', { name: /Tell us about yourself/i })).toBeInTheDocument();
    expect(document.querySelector('.onboarding-shell')).toBeInTheDocument();
    expect(document.querySelector('.onboarding-card')).toBeInTheDocument();

    // Scenario A: select Egg allergy first -> Eggetarian becomes disabled with clear message
    fireEvent.click(screen.getByRole('button', { name: /^Egg$/i }));
    const eggDietBtn = screen.getByRole('radio', { name: /Eggetarian/i });
    expect(eggDietBtn).toBeDisabled();
    expect(screen.getByText(/Eggetarian includes eggs and is incompatible/i)).toBeInTheDocument();

    // Other diets remain enabled
    expect(screen.getByRole('radio', { name: /^Vegetarian/i })).toBeEnabled();
    expect(screen.getByRole('radio', { name: /^Non-Vegetarian/i })).toBeEnabled();
    expect(screen.getByRole('radio', { name: /^Jain/i })).toBeEnabled();

    // Remove Egg -> Eggetarian becomes selectable again
    fireEvent.click(screen.getByRole('button', { name: /✕ Egg/i }));
    expect(eggDietBtn).toBeEnabled();

    // Scenario B: select Eggetarian first -> trying to select Egg shows explanation and does NOT select Egg
    fireEvent.click(eggDietBtn);
    expect(eggDietBtn).toHaveAttribute('aria-checked', 'true');
    fireEvent.click(screen.getByRole('button', { name: /^Egg$/i }));
    expect(screen.getByText(/Your current diet preference includes eggs/i)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /^Egg$/i })).toHaveAttribute('aria-pressed', 'false');
    expect(eggDietBtn).toHaveAttribute('aria-checked', 'true');
  });

  it('warns on existing conflicting profile and blocks save on /account until resolved', async () => {
    window.localStorage.setItem('twiggy_genie_access_token', 'jwt_conflict_existing');
    const fetchMock = vi.fn(async (url, options = {}) => {
      const s = String(url);
      if (s.includes('/api/users/me') && (!options.method || options.method === 'GET')) {
        return jsonResponse({
          user_id: 'usr_legacy_conflict',
          email: 'legacy@example.com',
          full_name: 'Legacy User',
          city: 'Bengaluru',
          diet: 'eggetarian',
          allergens: ['egg'],
          food_preferences: [],
          is_eval: false,
          onboarding_completed: true,
          onboarding_step: 4,
          created_at: '2026-12-23T10:00:00Z',
          updated_at: '2026-12-23T10:00:00Z',
        });
      }
      if (s.includes('/api/preferences/catalog')) {
        return jsonResponse({ total_canonical_dishes: 46, count: 0, items: [] });
      }
      if (s.includes('/api/chat/health')) {
        return jsonResponse({ status: 'ok', llm_configured: true, mcp_connected: true, discovered_tools: [] });
      }
      return jsonResponse([]);
    });
    globalThis.fetch = fetchMock;

    window.history.pushState({}, '', '/account');
    render(<App />);

    expect((await screen.findAllByText('legacy@example.com')).length).toBeGreaterThanOrEqual(1);
    fireEvent.click(screen.getByRole('button', { name: /^Edit Profile$/i }));

    expect(
      await screen.findByText(/Resolve this conflict by changing your dietary preference/i)
    ).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: /Save Profile/i }));
    expect(
      fetchMock.mock.calls.some(([, opts]) => opts?.method === 'PATCH')
    ).toBe(false);
  });
});
