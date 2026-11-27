import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import App from './App';
import type { CardTarget } from './api';
import { pickCandidates } from './cards';

const game = { igdb_id: 5, name: 'Hades', slug: 'hades', cover_url: null, release_date: '2020-09-17' };
let target: CardTarget | null;
let patches: Record<string, unknown>[];

beforeEach(() => {
  window.localStorage.setItem('gamestack.profile', '1');
  target = null;
  patches = [];
  vi.stubGlobal('fetch', vi.fn(async (url: string, init?: RequestInit) => {
    if (url === '/api/v1/cards/9' && init?.method === 'PATCH') {
      const body = JSON.parse(String(init.body));
      patches.push(body);
      target = body.target;
      return json({ id: 9, notes: '', user_rating: null, finish_date: null, target });
    }
    const responses: Record<string, unknown> = {
      '/api/v1/profiles': { profiles: [{ id: 1, name: 'Sam' }] },
      '/api/v1/board': { columns: [{ id: 1, name: 'Owned', position: 1, cards: [{ id: 9, igdb_id: 5, position: 1, notes: '', user_rating: null, finish_date: null, target, game, stores: [], dlc: [] }] }], syncing: [] },
      '/api/v1/games/5': { game, igdb_data: {}, card: { id: 9, column_id: 1, notes: '', user_rating: null, finish_date: null, target }, stores: [], dlc: [] },
      '/api/v1/games/5/activity': { points: [] },
      '/api/v1/games/5/achievements': { stores: [] },
    };
    if (!(url in responses)) return json({});
    return json(responses[url]);
  }));
});
afterEach(() => { cleanup(); window.localStorage.clear(); vi.unstubAllGlobals(); });

const json = (body: unknown) => new Response(JSON.stringify(body), { status: 200, headers: { 'Content-Type': 'application/json' } });

describe('Targets', () => {
  it('saves the chosen target through the card update', async () => {
    window.history.replaceState({}, '', '/games/5');
    render(<App />);
    const picker = await screen.findByRole('group', { name: 'Your target for this game' });
    expect(picker.querySelector('[aria-pressed="true"]')?.textContent).toBe('None');
    fireEvent.click(screen.getByRole('button', { name: '100% it' }));
    expect(screen.getByRole('button', { name: '100% it' }).getAttribute('aria-pressed')).toBe('true');
    fireEvent.click(screen.getByRole('button', { name: 'Save changes' }));
    await waitFor(() => expect(patches).toHaveLength(1));
    expect(patches[0]).toMatchObject({ target: 'complete' });
  });

  it('shows the saved target and clears it with None', async () => {
    target = 'beat';
    window.history.replaceState({}, '', '/games/5');
    render(<App />);
    expect((await screen.findByRole('button', { name: 'Beat it' })).getAttribute('aria-pressed')).toBe('true');
    fireEvent.click(screen.getByRole('button', { name: 'None' }));
    fireEvent.click(screen.getByRole('button', { name: 'Save changes' }));
    await waitFor(() => expect(patches).toHaveLength(1));
    expect(patches[0]).toMatchObject({ target: null });
  });

  it('marks a library tile that has a target, and only that one', async () => {
    window.history.replaceState({}, '', '/');
    target = 'beat';
    const { unmount } = render(<App />);
    expect(await screen.findByRole('img', { name: 'Target: Beat it' })).toBeTruthy();
    unmount();
    target = null;
    render(<App />);
    await screen.findByRole('button', { name: 'Hades' });
    expect(screen.queryByRole('img', { name: /^Target:/ })).toBeNull();
  });

  it('saves Endless and explains it', async () => {
    window.history.replaceState({}, '', '/games/5');
    render(<App />);
    await screen.findByRole('group', { name: 'Your target for this game' });
    expect(screen.queryByText('No ending: kept out of backlog figures')).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: 'Endless' }));
    expect(screen.getByRole('button', { name: 'Endless' }).getAttribute('aria-pressed')).toBe('true');
    expect(screen.getByText('No ending: kept out of backlog figures')).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: 'Save changes' }));
    await waitFor(() => expect(patches).toHaveLength(1));
    expect(patches[0]).toMatchObject({ target: 'endless' });
  });

  it('shows an infinity mark instead of the target icon on an endless tile', async () => {
    window.history.replaceState({}, '', '/');
    target = 'endless';
    render(<App />);
    const mark = await screen.findByRole('img', { name: 'Target: Endless' });
    expect(mark.textContent).toBe('∞');
    expect(mark.querySelector('svg')).toBeNull();
  });

  it('leaves endless games out of Pick for me', () => {
    const card = (id: number, target: CardTarget | null) => ({ id, igdb_id: id, position: id, notes: '', user_rating: null, finish_date: null, target, game, stores: [], dlc: [] });
    const columns = [{ id: 1, name: 'Owned', position: 1, cards: [card(1, 'endless'), card(2, 'beat'), card(3, null)] }];
    expect(pickCandidates(columns).cards.map(c => c.id)).toEqual([2, 3]);
  });
});
