import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import App from './App';

const game = { igdb_id: 5, name: 'Hades', slug: 'hades', cover_url: null, release_date: '2020-09-17' };
let posts: { url: string; body: unknown }[];
let failure: string | null;
let targetCard: object | null;

const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } });

beforeEach(() => {
  posts = []; failure = null; targetCard = null;
  vi.stubGlobal('fetch', vi.fn(async (url: string, init?: RequestInit) => {
    if (init?.method === 'POST') {
      posts.push({ url, body: JSON.parse(String(init.body)) });
      return failure ? json({ detail: failure }, 404) : json({ matched: true, game: url.endsWith('/games/5/match') ? { ...game, igdb_id: 77 } : game, card_id: 9 });
    }
    const empty = { items: [] };
    const responses: Record<string, unknown> = {
      '/api/v1/board': { columns: [{ id: 1, name: 'Owned', position: 1, cards: [{ id: 9, igdb_id: 5, position: 1, notes: '', user_rating: null, finish_date: null, game, stores: [], dlc: [] }] }], hidden: [] },
      '/api/v1/games/5': { game, igdb_data: {}, card: { id: 9, column_id: 1, notes: '', user_rating: null, finish_date: null }, stores: [], dlc: [] },
      '/api/v1/games/77': { game: { ...game, igdb_id: 77 }, igdb_data: {}, card: targetCard, stores: [], dlc: [] },
      '/api/v1/games/5/activity': { points: [] },
      '/api/v1/games/5/achievements': { stores: [] },
      '/api/v1/integrations': { igdb: { configured: true }, steam: { configured: false }, psn: { configured: false }, gog: { configured: false } },
      '/api/v1/sync/runs': { runs: [] },
      '/api/v1/sync/step': { runs: [], advanced: null, pending: false },
      '/api/v1/sync/gog/unmatched': { items: [{ product_id: '7', title: 'Mystery Game', app_type: 'game', igdb_id: null }] },
      '/api/v1/igdb/search?q=Hadez': { results: [game] },
    };
    for (const store of ['steam', 'psn', 'nintendo', 'xbox']) responses[`/api/v1/sync/${store}/unmatched`] = empty;
    for (const store of ['steam', 'psn', 'gog', 'nintendo', 'xbox']) responses[`/api/v1/sync/${store}/items`] = empty;
    return json(responses[url] ?? {});
  }));
});
afterEach(() => { cleanup(); window.localStorage.clear(); vi.unstubAllGlobals(); });

describe('IGDB ID or link', () => {
  it('links an unmatched title from a typed IGDB link', async () => {
    window.history.replaceState({}, '', '/sync');
    render(<App />);
    const input = await screen.findByLabelText('IGDB ID or link for Mystery Game');
    fireEvent.change(input, { target: { value: ' https://www.igdb.com/games/hades ' } });
    fireEvent.click(screen.getByRole('button', { name: 'Use ID or link' }));
    await waitFor(() => expect(posts).toEqual([{ url: '/api/v1/sync/gog/items/7/match', body: { igdb_ref: 'https://www.igdb.com/games/hades' } }]));
  });

  it('shows the server error when the ID is unknown', async () => {
    failure = 'No IGDB game found with ID 99';
    window.history.replaceState({}, '', '/sync');
    render(<App />);
    fireEvent.change(await screen.findByLabelText('IGDB ID or link for Mystery Game'), { target: { value: '99' } });
    fireEvent.click(screen.getByRole('button', { name: 'Use ID or link' }));
    expect(await screen.findByText('No IGDB game found with ID 99')).toBeTruthy();
  });
});

describe('Change match', () => {
  async function openPicker() {
    window.history.replaceState({}, '', '/games/5');
    render(<App />);
    fireEvent.click(await screen.findByRole('button', { name: 'Wrong game? Change match' }));
  }

  it('moves the game to an ID typed in the dialog', async () => {
    await openPicker();
    fireEvent.change(screen.getByLabelText('IGDB ID or link for Hades'), { target: { value: '77' } });
    fireEvent.click(screen.getByRole('button', { name: 'Use ID or link' }));
    await waitFor(() => expect(posts).toEqual([{ url: '/api/v1/games/5/match', body: { igdb_ref: '77' } }]));
    await waitFor(() => expect(window.location.pathname).toBe('/games/77'));
  });

  it('moves the game to a search result', async () => {
    await openPicker();
    fireEvent.change(screen.getByLabelText('Search IGDB for Hades'), { target: { value: 'Hadez' } });
    fireEvent.click(screen.getByRole('button', { name: /Find match/ }));
    fireEvent.click(await screen.findByRole('button', { name: /Hades/ }));
    await waitFor(() => expect(posts).toEqual([{ url: '/api/v1/games/5/match', body: { igdb_id: 5 } }]));
  });

  it('shows the notes of the chosen game after the match', async () => {
    targetCard = { id: 12, column_id: 1, notes: 'right notes', user_rating: null, finish_date: null };
    await openPicker();
    fireEvent.change(screen.getByLabelText('IGDB ID or link for Hades'), { target: { value: '77' } });
    fireEvent.click(screen.getByRole('button', { name: 'Use ID or link' }));
    await waitFor(() => expect((screen.getByLabelText('Notes') as HTMLTextAreaElement).value).toBe('right notes'));
  });
});
