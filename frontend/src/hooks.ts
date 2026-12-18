import { useEffect, useState } from 'react';
import { errorText } from './format';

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
