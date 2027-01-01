import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import App from './App';
import type { Column, PlayNext, PlayNextOption } from './api';

const names = ['Hollow Knight', 'Celeste', 'Tunic'];
const option = (id: number): PlayNextOption => ({
  method: 'gem', label: 'Highly rated', reason: `Reason for ${names[id - 1]}.`, details: 'Owned · Steam', card_id: id, igdb_id: id,
  name: names[id - 1], cover_url: null, status: 'Owned', stores: ['Steam'], hours_played: null, hours_to_beat: null, early_access: false,
});
const columns: Column[] = [{
  id: 1, name: 'Owned', position: 1,
  cards: names.map((name, index) => ({ id: index + 1, igdb_id: index + 1, position: index, notes: '', user_rating: null, finish_date: null, dlc: [], stores: [], game: { igdb_id: index + 1, name, cover_url: null } })),
}];

let calls: { url: string; method: string }[];
let snoozed: Set<number>;
let statuses: Pick<PlayNext, 'playing_status' | 'skip_status'>;
let answer: (url: URL) => Promise<PlayNext> | PlayNext;

const body = (options: PlayNextOption[], extra: Partial<PlayNext> = {}): PlayNext => ({
  round: 0, has_more: false, stores: [{ key: 'steam', name: 'Steam' }, { key: 'gog', name: 'GOG' }], ...statuses, options, ...extra,
});
const asked = () => calls.filter(call => call.url.startsWith('/api/v1/play-next?')).map(call => new URL(call.url, 'http://x').searchParams);

beforeEach(() => {
  window.history.replaceState({}, '', '/play-next');
  calls = [];
  snoozed = new Set();
  statuses = { playing_status: { id: 2, name: 'Playing' }, skip_status: { id: 3, name: 'Not gonna bother' } };
  answer = () => body([option(1), option(2)].filter(item => !snoozed.has(item.card_id)));
  vi.stubGlobal('fetch', vi.fn(async (url: string, init?: RequestInit) => {
    const method = init?.method ?? 'GET';
    calls.push({ url, method });
    const snooze = /play-next\/(\d+)\/snooze/.exec(url);
    if (snooze) {
      if (method === 'PUT') snoozed.add(Number(snooze[1])); else snoozed.delete(Number(snooze[1]));
      return new Response(method === 'PUT' ? '{}' : null, { status: method === 'PUT' ? 200 : 204 });
    }
    if (url.startsWith('/api/v1/play-next')) return new Response(JSON.stringify(await answer(new URL(url, 'http://x'))), { status: 200 });
    if (url === '/api/v1/board') return new Response(JSON.stringify({ columns, syncing: [] }), { status: 200 });
    return new Response('{}', { status: 200 });
  }));
});
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

const rows = async () => within(await screen.findByRole('list', { name: 'Suggestions' })).getAllByRole('listitem');
const titles = async () => (await rows()).map(row => within(row).getByRole('heading').textContent);

describe('What to play next', () => {
  it('shows each game with its reason and no button for a status that does not exist', async () => {
    statuses = { playing_status: null, skip_status: null };
    render(<App />);
    const [first] = await rows();
    expect(first.textContent).toContain('Highly rated');
    expect(first.textContent).toContain('Reason for Hollow Knight.');
    expect(within(first).queryByRole('button', { name: 'Start playing' })).toBeNull();
    expect(within(first).queryByRole('button', { name: 'Not interested' })).toBeNull();
    expect(within(first).getByRole('button', { name: 'Not now' })).toBeTruthy();
  });

  it('asks for other sets, starts over, and a chip goes back to the first set', async () => {
    answer = url => {
      const round = Number(url.searchParams.get('round') ?? 0);
      return body([option(round + 1)], { round, has_more: round === 0 });
    };
    render(<App />);
    fireEvent.click(await screen.findByRole('button', { name: 'Show others' }));
    await waitFor(async () => expect(await titles()).toEqual(['Celeste']));
    fireEvent.click(screen.getByRole('button', { name: 'Start over' }));
    await waitFor(async () => expect(await titles()).toEqual(['Hollow Knight']));
    fireEvent.click(screen.getByRole('button', { name: 'Show others' }));
    await screen.findByRole('button', { name: 'Start over' });
    fireEvent.click(screen.getByRole('button', { name: 'Up to 5 h' }));
    await waitFor(() => expect(asked().at(-1)?.get('max_hours')).toBe('5'));
    await waitFor(async () => expect(await titles()).toEqual(['Hollow Knight']));
    expect(asked().at(-1)?.get('round')).toBeNull();
  });

  it('sets a game aside and takes it back', async () => {
    render(<App />);
    const [first] = await rows();
    fireEvent.click(within(first).getByRole('button', { name: 'Not now' }));
    await screen.findByText('Hollow Knight is set aside for 30 days');
    await waitFor(async () => expect(await titles()).toEqual(['Celeste']));
    fireEvent.click(screen.getByRole('button', { name: 'Undo' }));
    await waitFor(async () => expect(await titles()).toEqual(['Hollow Knight', 'Celeste']));
    expect(calls.filter(call => call.url.includes('/snooze')).map(call => call.method)).toEqual(['PUT', 'DELETE']);
  });

  it('keeps the newest answer when an older one arrives late', async () => {
    let release = () => {};
    answer = url => url.searchParams.get('max_hours') === '5'
      ? new Promise(resolve => { release = () => resolve(body([option(2)])); })
      : body([option(url.searchParams.has('max_hours') ? 3 : 1)]);
    render(<App />);
    await rows();
    fireEvent.click(screen.getByRole('button', { name: 'Up to 5 h' }));
    fireEvent.click(screen.getByRole('button', { name: 'Up to 10 h' }));
    await waitFor(async () => expect(await titles()).toEqual(['Tunic']));
    release();
    await new Promise(resolve => setTimeout(resolve, 20));
    expect(await titles()).toEqual(['Tunic']);
  });
});
