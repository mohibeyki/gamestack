import { createContext, ReactNode, useCallback, useContext, useEffect, useMemo, useRef, useState } from 'react';
import { api, SyncRun } from './api';
import { STORE_NAME } from './format';
import './syncstatus.css';

const POLL_MS = 2000;

type Activity = { running: SyncRun[]; check: () => void };
const SyncActivity = createContext<Activity>({ running: [], check: () => undefined });

/** The syncs queued or running right now, and `check()` to look again (after starting one, or when the server may have). */
export const useSyncActivity = () => useContext(SyncActivity);

const isRunning = (run: SyncRun) => run.status === 'queued' || run.status === 'running';

/** What the bar shows: summed counts over the running syncs that know their total, or null when none does. */
export function overall(running: SyncRun[]): { done: number; total: number } | null {
  const counted = running.filter(run => (run.progress?.total ?? 0) > 0);
  if (counted.length === 0) return null;
  return {
    done: counted.reduce((sum, run) => sum + Math.min(run.progress?.done ?? 0, run.progress!.total!), 0),
    total: counted.reduce((sum, run) => sum + run.progress!.total!, 0),
  };
}

export function progressText(run: SyncRun): string {
  const { stage, done, total } = run.progress ?? { stage: null, done: null, total: null };
  const counts = total ? `${done ?? 0}/${total}` : '';
  return `${STORE_NAME[run.platform] ?? run.platform}: ${[stage ?? (run.status === 'queued' ? 'Waiting to start' : 'Working'), counts].filter(Boolean).join(' ')}`;
}

/**
 * Looks at the sync runs when the app opens and whenever `check()` is called, and keeps polling every 2 s only while one is
 * queued or running. It only reads the server's sync runs; the server runs the syncs.
 */
export function SyncActivityProvider({ children }: { children: ReactNode }) {
  const [running, setRunning] = useState<SyncRun[]>([]);
  const timer = useRef<number | undefined>(undefined);
  const alive = useRef(true);
  const busy = useRef(false);
  const check = useCallback(() => {
    window.clearTimeout(timer.current);
    api.syncRuns().then(reply => (reply.runs ?? []).filter(isRunning), () => null).then(active => {
      if (!alive.current) return;
      if (active) { setRunning(active); busy.current = active.length > 0; }
      // Keep looking while something runs, also after a failed look.
      if (busy.current) timer.current = window.setTimeout(check, POLL_MS);
    });
  }, []);
  useEffect(() => {
    alive.current = true;
    check();
    return () => { alive.current = false; window.clearTimeout(timer.current); };
  }, [check]);
  const value = useMemo(() => ({ running, check }), [running, check]);
  return <SyncActivity.Provider value={value}>{children}</SyncActivity.Provider>;
}

export function SyncStatus({ running }: { running: SyncRun[] }) {
  if (running.length === 0) return null;
  const current = running.find(run => run.status === 'running') ?? running[0];
  const waiting = running.length - 1;
  const total = overall([current]);
  const percent = total ? Math.round((total.done / total.total) * 100) : null;
  const text = running.map(progressText).join('; ');
  return <div className="sync-status" role="progressbar" aria-label="Sync progress" aria-valuemin={0} aria-valuemax={100}
    aria-valuenow={percent ?? undefined} aria-valuetext={text} title={text}>
    <span className="sync-status-row">
      <span className="sync-status-label">{STORE_NAME[current.platform] ?? current.platform} sync</span>
      {waiting > 0 && <span className="sync-status-more">+{waiting}</span>}
      {total && <span className="sync-status-count">{total.done}/{total.total}</span>}
    </span>
    <span className="sync-status-track"><span className={`sync-status-fill ${percent == null ? 'is-indeterminate' : ''}`} style={percent == null ? undefined : { width: `${percent}%` }} /></span>
  </div>;
}
