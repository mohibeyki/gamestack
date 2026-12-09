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

  it('steps while a sync is pending (quickly after work, else every 2 s) and stops when it ends', async () => {
    vi.useFakeTimers();
    const replies = [
      { runs: [run({ progress: { stage: 'Matching titles', done: 1, total: 4 } })], advanced: 1, pending: true },
      { runs: [run({ progress: { stage: 'Matching titles', done: 3, total: 4 } })], advanced: null, pending: true },
      { runs: [run({ status: 'completed' })], advanced: 1, pending: false },
    ];
    const fetchMock = vi.fn(async (_url: string, _init?: RequestInit) => new Response(JSON.stringify(replies.shift() ?? { runs: [], advanced: null, pending: false }), { status: 200 }));
    vi.stubGlobal('fetch', fetchMock);
    function Probe() { const { running } = useSyncActivity(); return <SyncStatus running={running} />; }
    render(<SyncActivityProvider><Probe /></SyncActivityProvider>);
    await act(async () => { await vi.advanceTimersByTimeAsync(0); });
    expect(fetchMock.mock.calls[0]).toEqual(['/api/v1/sync/step', expect.objectContaining({ method: 'POST' })]);
    expect(screen.getByRole('progressbar').getAttribute('aria-valuenow')).toBe('25');
    await act(async () => { await vi.advanceTimersByTimeAsync(300); });
    expect(screen.getByRole('progressbar').getAttribute('aria-valuenow')).toBe('75');
    await act(async () => { await vi.advanceTimersByTimeAsync(1000); });
    expect(fetchMock).toHaveBeenCalledTimes(2);
    await act(async () => { await vi.advanceTimersByTimeAsync(1000); });
    expect(screen.queryByRole('progressbar')).toBeNull();
    const calls = fetchMock.mock.calls.length;
    await act(async () => { await vi.advanceTimersByTimeAsync(10000); });
    expect(fetchMock.mock.calls.length).toBe(calls);
  });

  it('does not step again when nothing is pending', async () => {
    vi.useFakeTimers();
    const fetchMock = vi.fn(async () => new Response(JSON.stringify({ runs: [], advanced: null, pending: false }), { status: 200 }));
    vi.stubGlobal('fetch', fetchMock);
    render(<SyncActivityProvider><p>app</p></SyncActivityProvider>);
    await act(async () => { await vi.advanceTimersByTimeAsync(10000); });
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it('keeps stepping after a failed step, backing off up to 30 s and starting over after a success', async () => {
    vi.useFakeTimers();
    const outcomes = [500, 500, 500, 200];
    const fetchMock = vi.fn(async () => outcomes.length > 0 && outcomes[0] === 500
      ? (outcomes.shift(), new Response('{}', { status: 500 }))
      : (outcomes.shift(), new Response(JSON.stringify({ runs: [], advanced: null, pending: false }), { status: 200 })));
    vi.stubGlobal('fetch', fetchMock);
    render(<SyncActivityProvider><p>app</p></SyncActivityProvider>);
    await act(async () => { await vi.advanceTimersByTimeAsync(0); });
    expect(fetchMock).toHaveBeenCalledTimes(1);
    await act(async () => { await vi.advanceTimersByTimeAsync(1999); });
    expect(fetchMock).toHaveBeenCalledTimes(1);
    await act(async () => { await vi.advanceTimersByTimeAsync(1); });
    expect(fetchMock).toHaveBeenCalledTimes(2);
    await act(async () => { await vi.advanceTimersByTimeAsync(3999); });
    expect(fetchMock).toHaveBeenCalledTimes(2);
    await act(async () => { await vi.advanceTimersByTimeAsync(1); });
    expect(fetchMock).toHaveBeenCalledTimes(3);
    await act(async () => { await vi.advanceTimersByTimeAsync(8000); });
    expect(fetchMock).toHaveBeenCalledTimes(4);
    await act(async () => { await vi.advanceTimersByTimeAsync(60000); });
    expect(fetchMock).toHaveBeenCalledTimes(4);
  });
});
