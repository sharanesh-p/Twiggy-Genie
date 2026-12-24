import React from 'react';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import App from '../App';
import { DietaryDot } from '../components/Icons';
import { MenuItemCard } from '../components/MenuItemCard';

function jsonResponse(body, status = 200) {
  return Promise.resolve({
    ok: status >= 200 && status < 300,
    status,
    json: () => Promise.resolve(body),
  });
}

function hexToRgb(hex) {
  const h = hex.replace('#', '');
  const full = h.length === 3 ? h.split('').map((c) => c + c).join('') : h;
  return [
    parseInt(full.slice(0, 2), 16) / 255,
    parseInt(full.slice(2, 4), 16) / 255,
    parseInt(full.slice(4, 6), 16) / 255,
  ];
}

function relativeLuminance([r, g, b]) {
  const ch = (c) => (c <= 0.03928 ? c / 12.92 : Math.pow((c + 0.055) / 1.055, 2.4));
  return 0.2126 * ch(r) + 0.7152 * ch(g) + 0.0722 * ch(b);
}

function contrastRatio(fgHex, bgHex) {
  const l1 = relativeLuminance(hexToRgb(fgHex));
  const l2 = relativeLuminance(hexToRgb(bgHex));
  const hi = Math.max(l1, l2);
  const lo = Math.min(l1, l2);
  return (hi + 0.05) / (lo + 0.05);
}

const ONBOARDED_A11Y_USER = {
  user_id: 'usr_a11y',
  email: 'a11y@example.com',
  full_name: 'Asha Rao',
  diet: 'veg',
  allergens: [],
  city: 'Chennai',
  delivery_address: '18 Marina Beach, Chennai',
  is_eval: false,
  onboarding_completed: true,
  onboarding_step: 4,
};

function assertNoSkippedHeadings(container) {
  const headings = Array.from(container.querySelectorAll('h1, h2, h3, h4, h5, h6'));
  expect(headings.length).toBeGreaterThanOrEqual(1);
  expect(headings[0].tagName).toBe('H1');
  let prev = 1;
  for (const h of headings) {
    const level = Number(h.tagName.slice(1));
    expect(level).toBeLessThanOrEqual(prev + 1);
    prev = level;
  }
}

describe('M7.5 Accessibility: contrast tokens, landmarks, navigation labels, and heading hierarchy', () => {
  beforeEach(() => {
    window.localStorage.clear();
    window.sessionStorage.clear();
    window.localStorage.setItem('twiggy_genie_access_token', 'jwt_a11y');
    vi.restoreAllMocks();
    globalThis.fetch = vi.fn(async (url) => {
      const s = String(url);
      if (s.includes('/api/users/me')) return jsonResponse(ONBOARDED_A11Y_USER);
      if (s.includes('/api/chat/health')) {
        return jsonResponse({ status: 'ok', llm_configured: true, mcp_connected: true, discovered_tools: [] });
      }
      if (s.includes('/api/cart/me')) {
        return jsonResponse({ id: 1, user_id: 'usr_a11y', restaurant_id: null, restaurant_name: null, items: [], item_count: 0, total_amount: 0 });
      }
      if (s.includes('/api/orders/me')) return jsonResponse([]);
      if (s.includes('/api/restaurants/recommendations')) {
        return jsonResponse({
          diet: 'veg',
          excluded_allergens: [],
          city: 'Chennai',
          has_coordinates: false,
          food_preferences: [],
          recommended_restaurants: [],
          recommended_dishes: [
            {
              restaurant: {
                id: 16,
                name: 'Spice Kitchen 16',
                rating: 4.6,
                is_open: true,
                is_available: true,
              },
              item: {
                id: 101,
                name: 'Masala Dosa (Large)',
                price: 180,
                veg_type: 'veg',
                is_vegetarian: true,
                is_available: true,
              },
            },
          ],
        });
      }
      if (s.includes('/api/restaurants')) {
        return jsonResponse([
          {
            id: 16,
            dataset_id: 'R016',
            name: 'Spice Kitchen 16',
            cuisine_type: 'Coastal',
            location: 'Chennai',
            rating: 4.6,
            is_open: true,
            is_available: true,
          },
        ]);
      }
      return jsonResponse({});
    });
  });

  it('meets WCAG AA (>= 4.5:1) contrast on core shared CSS tokens', () => {
    const cssPath = resolve(process.cwd(), 'src/styles/global.css');
    const css = readFileSync(cssPath, 'utf-8');
    const token = (name) => {
      const m = css.match(new RegExp(`${name}:\\s*(#[0-9a-fA-F]{3,6})`));
      expect(m, `Missing CSS token ${name}`).not.toBeNull();
      return m[1];
    };

    expect(contrastRatio('#ffffff', token('--accent'))).toBeGreaterThanOrEqual(4.5);
    expect(contrastRatio('#ffffff', token('--accent-hover'))).toBeGreaterThanOrEqual(4.5);
    expect(contrastRatio(token('--accent-text'), token('--accent-soft'))).toBeGreaterThanOrEqual(4.5);
    expect(contrastRatio(token('--text-muted'), token('--bg-page'))).toBeGreaterThanOrEqual(4.5);
    expect(contrastRatio(token('--text-muted'), token('--bg-surface'))).toBeGreaterThanOrEqual(4.5);
    expect(contrastRatio(token('--text-muted'), token('--bg-muted'))).toBeGreaterThanOrEqual(4.5);
    expect(contrastRatio(token('--text-muted'), token('--bg-sidebar'))).toBeGreaterThanOrEqual(4.5);
    expect(contrastRatio(token('--success'), token('--success-bg'))).toBeGreaterThanOrEqual(4.5);
    expect(contrastRatio(token('--warning'), token('--warning-bg'))).toBeGreaterThanOrEqual(4.5);
    expect(contrastRatio(token('--danger'), token('--danger-bg'))).toBeGreaterThanOrEqual(4.5);
    expect(contrastRatio(token('--info'), token('--info-bg'))).toBeGreaterThanOrEqual(4.5);
  });

  it.each(['/restaurants', '/chat', '/cart', '/orders', '/account'])(
    'renders exactly one main landmark, skip link, labeled nav, and valid headings on %s',
    async (route) => {
      window.history.pushState({}, '', route);
      const { container } = render(<App />);

      const skipLink = await screen.findByRole('link', { name: /Skip to main content/i });
      expect(skipLink).toHaveAttribute('href', '#main-content');
      const mains = container.querySelectorAll('main');
      expect(mains).toHaveLength(1);
      expect(mains[0]).toHaveAttribute('id', 'main-content');
      expect(screen.getByRole('navigation', { name: /Primary navigation/i })).toBeInTheDocument();
      await waitFor(() => assertNoSkippedHeadings(container));
    }
  );

  it('gives DietaryDot role="img" and supports roving Arrow-key navigation inside MenuItemCard radiogroup', () => {
    const { rerender } = render(<DietaryDot vegType="veg" isVegetarian />);
    expect(screen.getByRole('img', { name: 'Vegetarian' })).toBeInTheDocument();

    rerender(
      <MenuItemCard
        restaurantName="Spice Kitchen 16"
        familyGroup={{
          baseName: 'Masala Dosa',
          variants: [
            { id: 1, name: 'Masala Dosa (Regular)', price: 120, is_available: true, veg_type: 'veg', is_vegetarian: true },
            { id: 2, name: 'Masala Dosa (Large)', price: 180, is_available: true, veg_type: 'veg', is_vegetarian: true },
          ],
        }}
      />
    );
    const radios = screen.getAllByRole('radio');
    expect(radios[0]).toHaveAttribute('aria-checked', 'true');
    expect(radios[0]).toHaveAttribute('tabindex', '0');
    expect(radios[1]).toHaveAttribute('tabindex', '-1');

    fireEvent.keyDown(radios[0], { key: 'ArrowRight' });
    expect(radios[1]).toHaveAttribute('aria-checked', 'true');
    expect(radios[1]).toHaveAttribute('tabindex', '0');
    expect(radios[0]).toHaveAttribute('tabindex', '-1');
    expect(document.activeElement).toBe(radios[1]);
  });
});
