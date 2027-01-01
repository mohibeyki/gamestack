import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import App from './App';
import type { SteamPrice } from './api';

const game = { igdb_id: 5, name: 'Hades', cover_url: null, release_date: '2020-09-17' };
const price: SteamPrice = { final: '$6.24', original: '$24.99', discount_pct: 75, ends_at: '2027-01-04T18:00:00+00:00', on_sale: true, lowest_seen: true, url: 'https://store.steampowered.com/app/1145360/' };
const card = { id: 9, igdb_id: 5, position: 1, notes: '', user_rating: null, finish_date: null, target: null, target_price_cents: 700, price, game, stores: [], dlc: [] };
let patches: Record<string, unknown>[];
let onSale: unknown[];

beforeEach(() => {
  patches = [];
  onSale = [card];
  window.localStorage.clear();
  vi.stubGlobal('fetch', vi.fn(async (url: string, init?: RequestInit) => {
    if (init?.method === 'PATCH') patches.push(JSON.parse(String(init.body)));
    const responses: Record<string, unknown> = {
      '/api/v1/board': { columns: [{ id: 1, name: 'Wishlist', position: 1, cards: [card] }], syncing: [] },
      '/api/v1/on-sale': { cards: onSale },
      '/api/v1/games/5': { game, igdb_data: {}, card: { ...card, column_id: 1 }, stores: [], dlc: [] },
      '/api/v1/games/5/activity': { points: [] },
      '/api/v1/games/5/achievements': { stores: [] },
    };
    return new Response(JSON.stringify(responses[url] ?? {}), { status: 200, headers: { 'Content-Type': 'application/json' } });
  }));
});
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

describe('Wishlist deals', () => {
  it('lists the games on sale on Home and hides the section when there are none', async () => {
    window.history.replaceState({}, '', '/');
    render(<App />);
    const section = await screen.findByRole('region', { name: 'On sale' });
    expect(section.textContent).toContain('Hades-75%$6.24Ends Jan 4');
    cleanup();
    onSale = [];
    render(<App />);
    await screen.findByRole('heading', { name: 'Now playing' });
    expect(screen.queryByRole('region', { name: 'On sale' })).toBeNull();
  });

  it('shows the Steam price on the game page and saves the target price in cents', async () => {
    window.history.replaceState({}, '', '/games/5');
    render(<App />);
    const dialog = await screen.findByRole('dialog', { name: 'Hades' });
    expect(within(dialog).getByText('$6.24, was $24.99, ends Jan 4')).toBeTruthy();
    expect(within(dialog).getByText('Lowest price seen')).toBeTruthy();
    const field = within(dialog).getByLabelText('Tell me at or below') as HTMLInputElement;
    expect(field.value).toBe('7.00');
    fireEvent.change(field, { target: { value: '4.99' } });
    fireEvent.click(within(dialog).getByRole('button', { name: 'Save changes' }));
    await waitFor(() => expect(patches).toEqual([{ target_price_cents: 499 }]));
  });
});
