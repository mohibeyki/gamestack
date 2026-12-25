export const CONNECT_ID = /^[A-Za-z0-9_-]{1,128}$/;
const KEY = 'gamestack.connect';
const LIMIT_MS = 15 * 60_000;

function pendingConnect(): string | null {
  try {
    const { id, at } = JSON.parse(window.sessionStorage.getItem(KEY) ?? '{}') as { id?: unknown; at?: unknown };
    return typeof id === 'string' && CONNECT_ID.test(id) && typeof at === 'number' && Date.now() - at < LIMIT_MS ? id : null;
  } catch { return null; }
}

export function rememberConnect(): boolean {
  const id = /^\/connect\/([^/]+)\/?$/.exec(window.location.pathname)?.[1];
  if (id && CONNECT_ID.test(id)) {
    try { window.sessionStorage.setItem(KEY, JSON.stringify({ id, at: Date.now() })); } catch { }
  }
  return pendingConnect() !== null;
}

export function takeConnect(): string | null {
  const id = pendingConnect();
  try { window.sessionStorage.removeItem(KEY); } catch { }
  return id;
}
