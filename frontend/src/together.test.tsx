import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import App from './App';
import { Together, TogetherGame } from './api';
import { withLocalSession } from './testsession';

const people = [{ id: 1, name: 'Me', avatar_url: null, me: true }, { id: 2, name: 'Sam', avatar_url: null, me: false }];
const game = (id: number, title: string, extra: Partial<TogetherGame> = {}): TogetherGame => ({
  igdb_id: id, title, cover_url: null, platforms: ['Steam'], modes: null, multiplayer: null, score: 10, all_finished: false,
  reason: 'Owned', people: [{ id: 1, status: 'owned', playtime_minutes: null, finished: false }], ...extra,
});
const answer = (ids: number[], games: TogetherGame[]): Together => ({ people: ids, games, total: games.length });

function mock(respond: (url: string) => Together) {
  const fetchMock = vi.fn(async (url: string) => {
    const body = url.startsWith('/api/v1/people') ? { people } : url.startsWith('/api/v1/together') ? respond(url) : null;
    if (!body) throw new Error(`Unexpected request: ${url}`);
    return new Response(JSON.stringify(body), { status: 200, headers: { 'Content-Type': 'application/json' } });
  });
  vi.stubGlobal('fetch', withLocalSession(fetchMock));
  return fetchMock;
}

beforeEach(() => { window.history.replaceState({}, '', '/together'); });
afterEach(() => { cleanup(); window.localStorage.clear(); vi.unstubAllGlobals(); });

describe('Play together', () => {
  it('starts with you selected and reloads the list when a person or the multiplayer switch changes', async () => {
    const fetchMock = mock(url => url.includes('people=1,2')
      ? answer([1, 2], [game(5, 'Overcooked', { reason: 'All 2 own it · Co-op', people: [{ id: 1, status: 'owned', playtime_minutes: null, finished: false }, { id: 2, status: 'wishlisted', playtime_minutes: null, finished: false }] })])
      : answer([1], [game(4, 'Solo Game')]));
    render(<App />);
    expect(await screen.findAllByRole('link', { name: 'Solo Game' })).toHaveLength(2);
    expect(screen.getByRole('button', { name: /Me \(you\)/ }).getAttribute('aria-pressed')).toBe('true');
    fireEvent.click(screen.getByRole('button', { name: 'Sam' }));
    expect(await screen.findByText('All 2 own it · Co-op')).toBeTruthy();
    expect(screen.queryByText('Solo Game')).toBeNull();
    fireEvent.click(screen.getByLabelText('Multiplayer only'));
    await waitFor(() => expect(fetchMock).toHaveBeenCalledWith('/api/v1/together?people=1,2&multiplayer=1', expect.anything()));
  });

  it('keeps at least one person selected, and links every game to its page', async () => {
    mock(() => answer([1, 2], [game(7, 'Theirs', { people: [{ id: 2, status: 'owned', playtime_minutes: null, finished: false }] })]));
    render(<App />);
    await screen.findByText('Theirs');
    expect(screen.getAllByRole('link', { name: 'Theirs' }).every(link => link.getAttribute('href') === '/games/7')).toBe(true);
    fireEvent.click(screen.getByRole('button', { name: /Me \(you\)/ }));
    expect(screen.getByRole('button', { name: /Me \(you\)/ }).getAttribute('aria-pressed')).toBe('true');
  });

  it('says so when nobody has games', async () => {
    mock(() => answer([1], []));
    render(<App />);
    expect(await screen.findByRole('heading', { name: 'Nothing to play yet' })).toBeTruthy();
  });
});
