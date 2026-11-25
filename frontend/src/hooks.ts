import { useEffect, useState } from 'react';
import { errorText } from './format';

// Loads something when the page opens and again whenever `deps` change. The previous data stays until the new
// data arrives, and an answer that comes back after `deps` changed again (or after leaving) is dropped.
export function useLoad<T>(load: () => Promise<T>, deps: unknown[], fallback: string): { data: T | null; error: string } {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState('');
  useEffect(() => {
    let stale = false;
    setError('');
    load().then(result => { if (!stale) setData(result); }, e => { if (!stale) setError(errorText(e, fallback)); });
    return () => { stale = true; };
  }, deps);
  return { data, error };
}

// Runs a button's action with `busy` set and the last error cleared; a failure becomes `error` (`fallback` when it has no message).
export function useAction() {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  async function run(action: () => Promise<unknown>, fallback: string) {
    setBusy(true); setError('');
    try { await action(); }
    catch (e) { setError(errorText(e, fallback)); }
    finally { setBusy(false); }
  }
  return { busy, error, setError, run };
}
