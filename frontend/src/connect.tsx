import { ReactNode, useState } from 'react';
import { useParams } from 'react-router-dom';
import { Gamepad2 } from 'lucide-react';
import { api, ApiError, AppAccess, ConnectRequest } from './api';
import { useAuth } from './auth';
import { CONNECT_ID } from './connectpending';
import { useAction, useLoad } from './hooks';
import { Loading, Notice } from './ui';

export const ACCESS_NAME: Record<AppAccess, string> = { read: 'Read only', write: 'Read and change' };
const ACCESS_HINT: Record<AppAccess, string> = {
  read: 'See your library and statistics. It cannot change anything.',
  write: 'Also add, move, rate, hide and edit games. It cannot delete them.',
};
const LOOPBACK_HOSTS = ['localhost', '127.0.0.1', '[::1]'];
const INVALID = 'This request is not valid or has expired. Start again from the app.';
const UNKNOWN_APP = 'This app\'s registration is no longer known. Remove Gamestack from the app, then add it again.';
const ERROR_PAGES: Record<string, string> = { invalid: INVALID, 'unknown-app': UNKNOWN_APP };

function isSafeRedirect(url: string): boolean {
  try {
    const { protocol, hostname } = new URL(url);
    return protocol === 'https:' || (protocol === 'http:' && LOOPBACK_HOSTS.includes(hostname));
  } catch { return false; }
}

const orNull = (error: unknown) => {
  if (error instanceof ApiError && error.status === 404) return null;
  throw error;
};

function Page({ children }: { children: ReactNode }) {
  return <main className="sign-in connect"><div className="brand-mark"><Gamepad2 size={26} /></div>{children}</main>;
}

export default function ConnectPage() {
  const { id = '' } = useParams();
  const usable = !(id in ERROR_PAGES) && CONNECT_ID.test(id);
  const { data, error } = useLoad<{ found: ConnectRequest | null }>(
    async () => ({ found: usable ? await api.connectRequest(id).catch(orNull) : null }), [id], 'Could not load the request');

  if (error) return <Page><h1>Gamestack</h1><Notice kind="error">{error}</Notice></Page>;
  if (!data) return <Page><Loading /></Page>;
  if (!data.found) return <Page><h1>Gamestack</h1><Notice kind="error">{ERROR_PAGES[id] ?? INVALID}</Notice></Page>;
  return <Approval key={id} id={id} request={data.found} />;
}

function Approval({ id, request }: { id: string; request: ConnectRequest }) {
  const user = useAuth().session?.user;
  const canWrite = request.scopes.includes('gamestack:write');
  const [access, setAccess] = useState<AppAccess | null>(!canWrite ? 'read' : request.verified ? 'write' : null);
  const [outcome, setOutcome] = useState<'done' | 'invalid' | null>(null);
  const { busy, error, run } = useAction();

  const decide = (approve: boolean) => void run(async () => {
    const answer = await api.decideConnect(id, approve, access ?? 'read').catch(orNull);
    if (!answer) return setOutcome('invalid');
    if (!isSafeRedirect(answer.redirect_to)) throw new Error('The app gave an unsafe return address. Nothing was opened.');
    window.location.replace(answer.redirect_to);
    setOutcome('done');
  }, 'Could not send your answer');

  if (outcome === 'done') return <Page><h1>Gamestack</h1><p className="sign-in-hint" role="status">Done. You can close this tab.</p></Page>;
  if (outcome === 'invalid') return <Page><h1>Gamestack</h1><Notice kind="error">{INVALID}</Notice></Page>;
  return <Page>
    <h1>{request.client_name}</h1>
    <p className="sign-in-hint">wants to connect to Gamestack</p>
    {!request.verified && <span className="unverified">Unverified app</span>}
    <div className="connect-facts">
      <p>Returns to <strong>{request.redirect_host}</strong></p>
      {request.loopback && <p>This is an app on this computer. Continue only if you just started this sign-in yourself.</p>}
      {user && <p>Signed in as <strong>{user.display_name}</strong></p>}
    </div>
    {canWrite
      ? <fieldset className="connect-access" disabled={busy}>
          <legend className="sr-only">Access</legend>
          {(['read', 'write'] as const).map(level => <label key={level}>
            <input type="radio" name="access" checked={access === level} onChange={() => setAccess(level)} aria-label={ACCESS_NAME[level]} />
            <span><strong>{ACCESS_NAME[level]}</strong><small>{ACCESS_HINT[level]}</small></span>
          </label>)}
        </fieldset>
      : <div className="connect-access"><div><span><strong>{ACCESS_NAME.read}</strong><small>{ACCESS_HINT.read}</small></span></div></div>}
    {error && <Notice kind="error">{error}</Notice>}
    <div className="connect-actions">
      <button className="button button-secondary" disabled={busy} onClick={() => decide(false)}>Cancel</button>
      <button className="button button-primary" disabled={busy || !access} onClick={() => decide(true)}>Allow</button>
    </div>
  </Page>;
}
