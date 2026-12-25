import React from 'react';
import { describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen } from '@testing-library/react';
import { AllergyWarningModal } from '../components/AllergyWarningModal';
import { ChatMessage } from '../components/ChatMessage';
import { FoodImage, isSafeImageSrc } from '../components/FoodImage';
import { MenuItemCard } from '../components/MenuItemCard';

describe('P0.3.9 — Visual menu, image safety, and allergy warning UI', () => {
  it('compacts duplicate full textual menu when visual menu cards are rendered', () => {
    const msg = {
      id: 'm1',
      role: 'assistant',
      content:
        'Here is the full menu:\n- Idli Sambar — ₹150\n- Masala Dosa — ₹220\n- Medu Vada — ₹120\n\nNote: Delivery time is currently unavailable.',
      toolCalls: [
        {
          tool_name: 'get_menu',
          is_error: false,
          result: {
            restaurant: {
              restaurant_id: 1,
              name: 'Chaat Hub 1',
              is_available: true,
              image_url: '/images/restaurants/south-indian-1.webp',
            },
            menu_items: [
              {
                menu_item_id: 1,
                name: 'Idli Sambar',
                price: 150,
                is_vegetarian: true,
                veg_type: 'veg',
                is_available: true,
                allergens: [],
                allergens_verified: true,
                image_url: '/images/dishes/idli-sambar.webp',
              },
              {
                menu_item_id: 2,
                name: 'Masala Dosa',
                price: 220,
                is_vegetarian: true,
                veg_type: 'veg',
                is_available: true,
                allergens: ['gluten'],
                allergens_verified: true,
                image_url: '/images/dishes/masala-dosa.webp',
              },
              {
                menu_item_id: 3,
                name: 'Medu Vada',
                price: 120,
                is_vegetarian: true,
                veg_type: 'veg',
                is_available: true,
                allergens: [],
                allergens_verified: true,
                image_url: '/images/dishes/medu-vada.webp',
              },
            ],
          },
        },
      ],
    };

    render(<ChatMessage message={msg} />);
    expect(screen.getByText(/Here is the menu for Chaat Hub 1\./i)).toBeInTheDocument();
    expect(screen.getByText(/Delivery time is currently unavailable/i)).toBeInTheDocument();
    // Visual restaurant header card + dish cards remain accessible with distinct real photos
    expect(screen.getByAltText('Chaat Hub 1')).toHaveAttribute(
      'src',
      '/images/restaurants/south-indian-1.webp'
    );
    expect(screen.getByAltText('Idli Sambar')).toHaveAttribute('src', '/images/dishes/idli-sambar.webp');
    expect(screen.getByAltText('Masala Dosa')).toHaveAttribute('src', '/images/dishes/masala-dosa.webp');
    expect(screen.getByAltText('Medu Vada')).toHaveAttribute('src', '/images/dishes/medu-vada.webp');
  });

  it('keeps full textual fallback when visual menu cards are unavailable', () => {
    const msg = {
      id: 'm2',
      role: 'assistant',
      content: 'Could not load cards:\n- Idli Sambar\n- Masala Dosa\n- Medu Vada',
      toolCalls: [
        {
          tool_name: 'get_menu',
          is_error: false,
          result: { restaurant: { name: 'Chaat Hub 1' }, menu_items: [] },
        },
      ],
    };
    render(<ChatMessage message={msg} />);
    expect(screen.getByText(/Could not load cards/i)).toBeInTheDocument();
    expect(screen.getByText(/Medu Vada/)).toBeInTheDocument();
  });

  it('preserves allergy refusal and safe alternative replies even when menu cards exist', () => {
    const msg = {
      id: 'm2b',
      role: 'assistant',
      content:
        'I cannot fulfill the shellfish-restricted request due to your shellfish allergy. Safe alternatives include: Idli Sambar, Masala Dosa, and Medu Vada.',
      toolCalls: [
        {
          tool_name: 'get_menu',
          is_error: false,
          result: {
            restaurant: { restaurant_id: 1, name: 'Chaat Hub 1', is_available: true },
            menu_items: [
              { menu_item_id: 1, name: 'Idli Sambar', price: 150, is_available: true, allergens: [], allergens_verified: true },
              { menu_item_id: 2, name: 'Masala Dosa', price: 220, is_available: true, allergens: [], allergens_verified: true },
              { menu_item_id: 3, name: 'Medu Vada', price: 120, is_available: true, allergens: [], allergens_verified: true },
            ],
          },
        },
      ],
    };
    render(<ChatMessage message={msg} />);
    expect(screen.getByText(/shellfish allergy/i)).toBeInTheDocument();
    expect(screen.getByText(/Safe alternatives include/i)).toBeInTheDocument();
  });

  it('validates image URLs and falls back cleanly on missing or invalid sources', () => {
    expect(isSafeImageSrc('/images/dishes/idli-sambar.webp')).toBe(true);
    expect(isSafeImageSrc('https://example.com/photo.webp')).toBe(true);
    expect(isSafeImageSrc('javascript:alert(1)')).toBe(false);
    expect(isSafeImageSrc('//evil.example/x.png')).toBe(false);
    expect(isSafeImageSrc('not a valid url')).toBe(false);

    const { rerender } = render(<FoodImage src="javascript:alert(1)" alt="Bad Dish" variant="dish" />);
    expect(screen.getByRole('img', { name: 'Bad Dish' }).tagName).toBe('DIV');

    rerender(<FoodImage src={null} alt="Missing Dish" variant="dish" />);
    expect(screen.getByRole('img', { name: 'Missing Dish' }).tagName).toBe('DIV');

    rerender(<FoodImage src="/images/dishes/broken.webp" alt="Broken Dish" variant="dish" />);
    const img = screen.getByAltText('Broken Dish');
    fireEvent.error(img);
    expect(screen.getByRole('img', { name: 'Broken Dish' }).tagName).toBe('DIV');
  });

  it('renders unverified allergen notice on MenuItemCard when metadata is unverified', () => {
    render(
      <MenuItemCard
        item={{
          menu_item_id: 99,
          name: 'Mystery Salad',
          price: 180,
          is_vegetarian: true,
          veg_type: 'veg',
          is_available: true,
          allergens: [],
          allergens_verified: false,
          image_url: null,
        }}
        restaurantName="Test Kitchen"
      />
    );
    expect(screen.getByText(/Allergen info: unverified \/ unavailable/i)).toBeInTheDocument();
  });

  it('renders AllergyWarningModal with both explicit actions', () => {
    const onConfirm = vi.fn();
    const onDecline = vi.fn();
    render(
      <AllergyWarningModal
        warning={{
          item_name: 'Peanut Chikki',
          matched_allergens: ['peanut'],
          message:
            'You have declared an allergy to peanuts. This dish contains peanuts. Are you ordering this for someone else?',
        }}
        onConfirm={onConfirm}
        onDecline={onDecline}
      />
    );
    expect(screen.getByRole('alertdialog')).toBeInTheDocument();
    expect(
      screen.getByText(
        /You have declared an allergy to peanuts\. This dish contains peanuts\. Are you ordering this for someone else\?/i
      )
    ).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: /Yes, I'm ordering for someone else — Continue\./i }));
    expect(onConfirm).toHaveBeenCalledTimes(1);
    fireEvent.click(screen.getByRole('button', { name: /No — Remove this item\./i }));
    expect(onDecline).toHaveBeenCalledTimes(1);
  });
});
