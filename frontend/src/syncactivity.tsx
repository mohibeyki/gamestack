import { createContext, ReactNode, useCallback, useContext, useEffect, useMemo, useRef, useState } from 'react';
import { api, SyncRun } from './api';
import { STORE_NAME } from './format';
import './syncstatus.css';

const POLL_MS = 2000;
const MAX_BACKOFF_MS = 30_000; // longest wait between steps while the server keeps failing
const MAX_FAILED_STEPS = 6; // steps in a row that may fail before the driver waits for the next check()
const NEXT_STEP_MS = 300; // right after a step that did work, the next one is probably due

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
 * Drives the syncs. On open and whenever `check()` is called it asks the server for one sync step (a few seconds of work on
 * the next queued run), and keeps asking while a sync is queued or running: after 300 ms when the step did work, else every 2 s (doubling up to 30 s while steps fail, and giving up after 6 failures in a row until `check()` is called again).
 */
export function SyncActivityProvider({ children }: { children: ReactNode }) {
  const [running, setRunning] = useState<SyncRun[]>([]);
  const timer = useRef<number | undefined>(undefined);
  const alive = useRef(true);
  const busy = useRef(false);
  const inFlight = useRef(false);
  const askedAgain = useRef(false);
  const failureDelay = useRef(0);
  const failedSteps = useRef(0);
  const progressPoll = useRef<number | undefined>(undefined);
  const step = useCallback((retry: boolean) => {
    window.clearTimeout(timer.current);
    if (!retry) failedSteps.current = 0;
    if (inFlight.current) { askedAgain.current = true; return; }
    inFlight.current = true;
    // A step can take minutes; meanwhile the progress bar reads the run list.
    progressPoll.current = window.setInterval(() => {
      api.syncRuns().then(({ runs }) => { if (alive.current && inFlight.current) setRunning(runs.filter(isRunning)); }, () => undefined);
    }, POLL_MS);
    api.syncStep().then(reply => reply, () => null).then(reply => {
      inFlight.current = false;
      window.clearInterval(progressPoll.current);
      if (!alive.current) return;
      if (reply) { setRunning((reply.runs ?? []).filter(isRunning)); busy.current = reply.pending; failureDelay.current = 0; failedSteps.current = 0; }
      else { failedSteps.current += 1; failureDelay.current = Math.min(Math.max(failureDelay.current * 2, POLL_MS), MAX_BACKOFF_MS); }
      // A failed step may have left a run unattended, so keep going after a failure whatever `busy` was, a few times.
      if (askedAgain.current || (reply ? busy.current : failedSteps.current < MAX_FAILED_STEPS)) {
        const soon = askedAgain.current || reply?.advanced != null;
        askedAgain.current = false;
        timer.current = window.setTimeout(() => step(true), soon ? NEXT_STEP_MS : Math.max(POLL_MS, failureDelay.current));
      }
    });
  }, []);
  const check = useCallback(() => step(false), [step]);
  useEffect(() => {
    alive.current = true;
    check();
    return () => { alive.current = false; window.clearTimeout(timer.current); window.clearInterval(progressPoll.current); };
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
