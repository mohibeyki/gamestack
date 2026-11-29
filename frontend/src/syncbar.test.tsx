import { afterEach, describe, expect, it, vi } from 'vitest';
import { act, cleanup, render, screen } from '@testing-library/react';
import { SyncActivityProvider, SyncBar } from './syncactivity';
import type { SyncRun } from './api';

const run = (over: Partial<SyncRun> & { progress?: SyncRun['progress'] }): SyncRun =>
  ({ id: 1, platform: 'psn', status: 'running', started_at: '2026-01-01T00:00:00Z', summary: {}, ...over });

afterEach(() => { cleanup(); vi.unstubAllGlobals(); vi.useRealTimers(); });

describe('sync progress bar', () => {
  it('is hidden when no sync is running', () => {
    render(<SyncBar running={[]} />);
    expect(screen.queryByRole('progressbar')).toBeNull();
  });

  it('is determinate across running syncs, with the detail for assistive tech and a tooltip', () => {
    render(<SyncBar running={[
      run({ id: 1, platform: 'psn', progress: { stage: 'Reading trophy lists', done: 40, total: 100 } }),
      run({ id: 2, platform: 'steam', progress: { stage: 'Reading achievements', done: 10, total: 100 } }),
    ]} />);
    const bar = screen.getByRole('progressbar');
    expect(bar.getAttribute('aria-valuenow')).toBe('25');
    expect(bar.getAttribute('aria-valuetext')).toBe('PlayStation: Reading trophy lists 40/100; Steam: Reading achievements 10/100');
    expect(bar.getAttribute('title')).toBe(bar.getAttribute('aria-valuetext'));
    expect((bar.querySelector('.sync-bar-fill') as HTMLElement).style.width).toBe('25%');
  });

  it('is indeterminate when no running sync knows its total', () => {
    render(<SyncBar running={[run({ progress: { stage: 'Reading your library', done: null, total: null } })]} />);
    const bar = screen.getByRole('progressbar');
    expect(bar.getAttribute('aria-valuenow')).toBeNull();
    expect(bar.getAttribute('aria-valuetext')).toBe('PlayStation: Reading your library');
    expect(bar.querySelector('.sync-bar-fill')?.classList.contains('is-indeterminate')).toBe(true);
  });

  it('polls only while a sync runs, and goes away when it ends', async () => {
    vi.useFakeTimers();
    const replies = [
      [run({ progress: { stage: 'Matching titles', done: 1, total: 4 } })],
      [run({ progress: { stage: 'Matching titles', done: 3, total: 4 } })],
      [run({ status: 'completed' })],
    ];
    const fetchMock = vi.fn(async () => new Response(JSON.stringify({ runs: replies.shift() ?? [] }), { status: 200 }));
    vi.stubGlobal('fetch', fetchMock);
    render(<SyncActivityProvider><p>app</p></SyncActivityProvider>);
    await act(async () => { await vi.advanceTimersByTimeAsync(0); });
    expect(screen.getByRole('progressbar').getAttribute('aria-valuenow')).toBe('25');
    await act(async () => { await vi.advanceTimersByTimeAsync(2000); });
    expect(screen.getByRole('progressbar').getAttribute('aria-valuenow')).toBe('75');
    await act(async () => { await vi.advanceTimersByTimeAsync(2000); });
    expect(screen.queryByRole('progressbar')).toBeNull();
    const calls = fetchMock.mock.calls.length;
    await act(async () => { await vi.advanceTimersByTimeAsync(10000); });
    expect(fetchMock.mock.calls.length).toBe(calls); // idle: no more polling
  });

  it('does not poll at all when nothing runs', async () => {
    vi.useFakeTimers();
    const fetchMock = vi.fn(async () => new Response(JSON.stringify({ runs: [] }), { status: 200 }));
    vi.stubGlobal('fetch', fetchMock);
    render(<SyncActivityProvider><p>app</p></SyncActivityProvider>);
    await act(async () => { await vi.advanceTimersByTimeAsync(10000); });
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });
});
