import React from 'react';
import { describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen } from '@testing-library/react';
import { CartPanel } from '../components/CartPanel';
import { OrderConfirmationCard } from '../components/OrderConfirmationCard';

describe('Unified multi-restaurant cart UI', () => {
  it('renders 3 restaurant groups, subtotals, combined total, and independent controls', () => {
    const onUpdateQty = vi.fn();
    const onRemoveItem = vi.fn();
    const onRemoveRestaurant = vi.fn();

    const cart = {
      id: 1,
      user_id: 'u1',
      restaurant_id: null,
      restaurant_name: null,
      restaurant_count: 3,
      is_multi_restaurant: true,
      item_count: 5,
      subtotal_amount: 1170,
      delivery_fee: 0,
      tax_amount: 0,
      total_amount: 1170,
      items: [],
      restaurant_groups: [
        {
          restaurant_id: 10,
          restaurant_name: 'Spice Garden A',
          cuisine_type: 'North Indian',
          is_open: true,
          is_available: true,
          image_url: '/images/restaurants/north-indian-1.webp',
          item_count: 3,
          subtotal_amount: 420,
          total_amount: 420,
          items: [
            {
              id: 101,
              menu_item_id: 1,
              item_name: 'Paneer Butter Masala',
              quantity: 1,
              unit_price: 300,
              subtotal: 300,
              is_vegetarian: true,
              veg_type: 'veg',
              allergens: ['dairy'],
              allergens_verified: true,
              image_url: '/images/dishes/paneer-butter-masala.webp',
            },
            {
              id: 102,
              menu_item_id: 2,
              item_name: 'Butter Naan',
              quantity: 2,
              unit_price: 60,
              subtotal: 120,
              is_vegetarian: true,
              veg_type: 'veg',
              allergens: ['gluten'],
              allergens_verified: true,
              image_url: null,
            },
          ],
        },
        {
          restaurant_id: 20,
          restaurant_name: 'Royal Biryani B',
          cuisine_type: 'Biryani',
          is_open: false,
          is_available: false,
          image_url: '/images/restaurants/biryani-1.webp',
          item_count: 1,
          subtotal_amount: 530,
          total_amount: 530,
          items: [
            {
              id: 201,
              menu_item_id: 3,
              item_name: 'Chicken Biryani',
              quantity: 1,
              unit_price: 530,
              subtotal: 530,
              is_vegetarian: false,
              veg_type: 'nonveg',
              allergens: [],
              allergens_verified: true,
              image_url: null,
            },
          ],
        },
        {
          restaurant_id: 30,
          restaurant_name: 'Wok Express C',
          cuisine_type: 'Chinese',
          is_open: true,
          is_available: true,
          image_url: '/images/restaurants/chinese-1.webp',
          item_count: 1,
          subtotal_amount: 220,
          total_amount: 220,
          items: [
            {
              id: 301,
              menu_item_id: 4,
              item_name: 'Veg Fried Rice',
              quantity: 1,
              unit_price: 220,
              subtotal: 220,
              is_vegetarian: true,
              veg_type: 'veg',
              allergens: ['soy'],
              allergens_verified: true,
              image_url: null,
            },
          ],
        },
      ],
    };

    render(
      <CartPanel
        cart={cart}
        loading={false}
        error={null}
        onUpdateQty={onUpdateQty}
        onRemoveItem={onRemoveItem}
        onRemoveRestaurant={onRemoveRestaurant}
      />
    );

    expect(screen.getByRole('region', { name: /Cart group for Spice Garden A/i })).toBeInTheDocument();
    expect(screen.getByRole('region', { name: /Cart group for Royal Biryani B/i })).toBeInTheDocument();
    expect(screen.getByRole('region', { name: /Cart group for Wok Express C/i })).toBeInTheDocument();
    expect(screen.getByText(/currently closed or unavailable/i)).toBeInTheDocument();
    expect(screen.getByText(/atomically places 3 separate restaurant orders/i)).toBeInTheDocument();

    expect(screen.getByAltText('Spice Garden A')).toHaveAttribute(
      'src',
      '/images/restaurants/north-indian-1.webp'
    );
    expect(screen.getByAltText('Paneer Butter Masala')).toHaveAttribute(
      'src',
      '/images/dishes/paneer-butter-masala.webp'
    );

    fireEvent.click(screen.getByRole('button', { name: /Increase quantity of Butter Naan/i }));
    expect(onUpdateQty).toHaveBeenCalledWith(102, 3);

    fireEvent.click(screen.getByRole('button', { name: /Remove Veg Fried Rice/i }));
    expect(onRemoveItem).toHaveBeenCalledWith(301);

    fireEvent.click(screen.getByRole('button', { name: /Remove all items from Royal Biryani B/i }));
    expect(onRemoveRestaurant).toHaveBeenCalledWith(20);
  });

  it('shows per-restaurant breakdown in Genie OrderConfirmationCard', () => {
    render(
      <OrderConfirmationCard
        pendingOrder={{
          confirmation_token: 'conf_multi_1',
          restaurant_name: '2 restaurants',
          is_multi_restaurant: true,
          item_count: 2,
          total_amount: 650,
          delivery_address: '12 MG Road, Bengaluru',
          items: [],
          restaurant_groups: [
            {
              restaurant_id: 10,
              restaurant_name: 'Spice Garden A',
              subtotal_amount: 300,
              items: [{ menu_item_id: 1, item_name: 'Paneer Butter Masala', quantity: 1, unit_price: 300, subtotal: 300 }],
            },
            {
              restaurant_id: 20,
              restaurant_name: 'Royal Biryani B',
              subtotal_amount: 350,
              items: [{ menu_item_id: 2, item_name: 'Chicken Biryani', quantity: 1, unit_price: 350, subtotal: 350 }],
            },
          ],
        }}
        onConfirm={vi.fn()}
        onCancel={vi.fn()}
      />
    );
    expect(screen.getByText(/2 restaurants \(atomic checkout\)/i)).toBeInTheDocument();
    expect(screen.getByText(/Spice Garden A — ₹300/i)).toBeInTheDocument();
    expect(screen.getByText(/Royal Biryani B — ₹350/i)).toBeInTheDocument();
  });
});
