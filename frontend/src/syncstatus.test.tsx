import { afterEach, describe, expect, it, vi } from 'vitest';
import { act, cleanup, render, screen } from '@testing-library/react';
import { SyncActivityProvider, SyncStatus, useSyncActivity } from './syncactivity';
import type { SyncRun } from './api';

const run = (over: Partial<SyncRun> & { progress?: SyncRun['progress'] }): SyncRun =>
  ({ id: 1, platform: 'psn', status: 'running', started_at: '2026-01-01T00:00:00Z', summary: {}, ...over });

afterEach(() => { cleanup(); vi.unstubAllGlobals(); vi.useRealTimers(); });

describe('sync status in the sidebar', () => {
  it('is hidden when no sync is running', () => {
    render(<SyncStatus running={[]} />);
    expect(screen.queryByRole('progressbar')).toBeNull();
  });

  it('names the running store, the waiting count and the stage count', () => {
    render(<SyncStatus running={[
      run({ id: 2, platform: 'steam', status: 'queued' }),
      run({ id: 1, platform: 'xbox', progress: { stage: 'Reading trophy lists', done: 12, total: 40 } }),
    ]} />);
    const bar = screen.getByRole('progressbar');
    expect(bar.textContent).toBe('Xbox sync+112/40');
    expect(bar.getAttribute('aria-valuenow')).toBe('30');
    expect(bar.getAttribute('aria-valuetext')).toBe('Steam: Waiting to start; Xbox: Reading trophy lists 12/40');
    expect((bar.querySelector('.sync-status-fill') as HTMLElement).style.width).toBe('30%');
  });

  it('has no count and is indeterminate while the total is unknown', () => {
    render(<SyncStatus running={[run({ progress: { stage: 'Reading your library', done: null, total: null } })]} />);
    const bar = screen.getByRole('progressbar');
    expect(bar.textContent).toBe('PlayStation sync');
    expect(bar.getAttribute('aria-valuenow')).toBeNull();
    expect(bar.querySelector('.sync-status-fill')?.classList.contains('is-indeterminate')).toBe(true);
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
    function Probe() { const { running } = useSyncActivity(); return <SyncStatus running={running} />; }
    render(<SyncActivityProvider><Probe /></SyncActivityProvider>);
    await act(async () => { await vi.advanceTimersByTimeAsync(0); });
    expect(screen.getByRole('progressbar').getAttribute('aria-valuenow')).toBe('25');
    await act(async () => { await vi.advanceTimersByTimeAsync(2000); });
    expect(screen.getByRole('progressbar').getAttribute('aria-valuenow')).toBe('75');
    await act(async () => { await vi.advanceTimersByTimeAsync(2000); });
    expect(screen.queryByRole('progressbar')).toBeNull();
    const calls = fetchMock.mock.calls.length;
    await act(async () => { await vi.advanceTimersByTimeAsync(10000); });
    expect(fetchMock.mock.calls.length).toBe(calls);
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
