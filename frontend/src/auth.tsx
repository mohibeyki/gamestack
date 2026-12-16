import { createContext, ReactNode, useCallback, useContext, useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import { Gamepad2, HardDrive, LogOut } from 'lucide-react';
import { api, AUTH_REQUIRED_EVENT, getSession, Session, SignInProvider } from './api';
import './auth.css';
import { errorText } from './format';
import { ProviderIcon } from './providerIcons';
import { Loading, Notice } from './ui';

const AUTH_ERRORS: Record<string, string> = {
  invite_required: 'Sign-up is by invitation only. Ask the owner for an invite link.',
  invite_invalid: 'That invite link is no longer valid: it was used, has expired or was revoked. Ask for a new one.',
  state_mismatch: 'That sign-in expired or was started in a different browser. Try again.',
  denied: 'Sign-in was cancelled.',
  discord_error: 'Discord didn’t answer properly. Try again in a moment.',
  steam_error: 'Steam didn’t confirm the sign-in. Try again in a moment.',
  xbox_error: 'Xbox didn’t confirm the sign-in. Try again in a moment.',
  xbox_no_profile: 'That Microsoft account has no Xbox profile yet. Create a gamertag at xbox.com, then try again.',
  xbox_no_region: 'Xbox Live is not available in the country of that Microsoft account.',
  xbox_adult_verification: 'That Microsoft account needs adult or age verification before Xbox Live works. Finish it at xbox.com.',
  xbox_child_account: 'That is a child account. Add it to a Microsoft family and let an adult allow Xbox Live, then try again.',
  already_linked: 'That account already belongs to another Gamestack user, so it can’t be linked to this one.',
  provider_linked: 'You already have an account linked for that service. Unlink it first to use a different one.',
  sign_in_required: 'Sign in first, then link another account from the Account page.',
};
export const authErrorText = (code: string) => AUTH_ERRORS[code] ?? 'Sign-in failed. Try again.';

export const PROVIDER_NAME: Record<SignInProvider, string> = { discord: 'Discord', steam: 'Steam', xbox: 'Xbox' };
export type Flash = { kind: 'error' | 'success'; text: string };

const AuthContext = createContext<{ session: Session | null; signOut: () => Promise<void>; ended: () => void; refresh: () => Promise<void>; flash: Flash | null; clearFlash: () => void }>(
  { session: null, signOut: async () => {}, ended: () => {}, refresh: async () => {}, flash: null, clearFlash: () => {} });
export const useAuth = () => useContext(AuthContext);

// What the server put in the address after a sign-in or link (`/?auth_error=code`, `/?linked=steam`); read once and removed.
function takeAuthParams(): Flash | null {
  const params = new URLSearchParams(window.location.search);
  const code = params.get('auth_error');
  const linked = params.get('linked');
  if (code === null && linked === null) return null;
  params.delete('auth_error'); params.delete('linked');
  const rest = params.toString();
  window.history.replaceState(window.history.state, '', window.location.pathname + (rest ? `?${rest}` : '') + window.location.hash);
  if (code !== null) return { kind: 'error', text: authErrorText(code) };
  return { kind: 'success', text: `${PROVIDER_NAME[linked as SignInProvider] ?? 'Account'} linked.` };
}

// `/invite/<token>` is a link an admin handed out; the token rides along to the sign-in endpoints.
const inviteToken = () => /^\/invite\/([^/]+)/.exec(window.location.pathname)?.[1] ?? '';

export function SignInScreen({ message = '' }: { message?: string }) {
  const [providers, setProviders] = useState<SignInProvider[] | null>(null);
  const invite = inviteToken();
  useEffect(() => {
    let live = true;
    // If the server can't be asked, offer both: a button for a service that is off just ends in an error message.
    api.authProviders().then(found => { if (live) setProviders(found.providers); }, () => { if (live) setProviders(['discord', 'steam']); });
    return () => { live = false; };
  }, []);
  const query = invite ? `?invite=${encodeURIComponent(invite)}` : '';
  return <main className="sign-in">
    <div className="brand-mark"><Gamepad2 size={26} /></div>
    <h1>Gamestack</h1>
    <p className="sign-in-hint">{invite ? 'You have been invited. Sign in to create your account.' : 'Sign in to open your library.'}</p>
    {message && <Notice kind="error">{message}</Notice>}
    <div className="sign-in-buttons">
      {providers?.map(provider => <a key={provider} className={`button sign-in-button sign-in-${provider}`} href={`/api/auth/${provider}/login${query}`}>
        <ProviderIcon provider={provider} /><span>Sign in with {PROVIDER_NAME[provider]}</span></a>)}
    </div>
  </main>;
}

/** Shows the sign-in screen until the server knows who is asking, then the app. Server answers decide: a 401 anywhere
 *  sends the user back here. When the sign-in check itself fails (offline), an error screen offers a retry. */
export function AuthGate({ children }: { children: ReactNode }) {
  const [session, setSession] = useState<Session | null | undefined>(undefined);
  const [flash, setFlash] = useState<Flash | null>(takeAuthParams);
  const clearFlash = useCallback(() => setFlash(null), []);

  const [failure, setFailure] = useState('');
  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    let live = true;
    getSession().then(found => {
      // Someone who is signed in and comes back from linking an account (or failing to) lands on the Account page.
      if (found && flash && window.location.pathname === '/') window.history.replaceState(window.history.state, '', '/account');
      if (live) { setFailure(''); setSession(found); }
    }, e => { if (live) setFailure(errorText(e, 'Could not reach the server')); });
    return () => { live = false; };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [attempt]);
  const refresh = useCallback(async () => {
    try { setSession(await getSession()); } catch { /* keep what is shown; the next request reports the problem */ }
  }, []);
  useEffect(() => {
    const out = () => setSession(null);
    window.addEventListener(AUTH_REQUIRED_EVENT, out);
    return () => window.removeEventListener(AUTH_REQUIRED_EVENT, out);
  }, []);

  // The session is over (signed out, or the account deleted): back to the sign-in screen.
  const ended = useCallback(() => { setFlash(null); setSession(null); }, []);
  const signOut = useCallback(async () => {
    try { await api.logout(); } catch (e) { if (!(e instanceof Error && e.message.startsWith('Sign in'))) { setFlash({ kind: 'error', text: errorText(e, 'Could not sign out') }); return; } }
    ended();
  }, [ended]);

  if (failure) return <main className="sign-in"><div className="brand-mark"><Gamepad2 size={26} /></div><h1>Gamestack</h1>
    <Notice kind="error">{failure}</Notice><button className="button" onClick={() => { setFailure(''); setAttempt(count => count + 1); }}>Retry</button></main>;
  if (session === undefined) return <Loading />;
  if (session === null) return <SignInScreen message={flash?.kind === 'error' ? flash.text : ''} />;
  return <AuthContext.Provider value={{ session, signOut, ended, refresh, flash, clearFlash }}>{children}</AuthContext.Provider>;
}

/** Sidebar: the account (a link to the Account page) with Sign out, or "Local" when the server has no sign-in. */
export function AccountBadge() {
  const { session, signOut } = useAuth();
  const user = session?.user;
  if (!session) return null;
  if (!user) return <div className="account"><span className="account-avatar account-initial" aria-hidden="true"><HardDrive size={12} /></span><span className="account-name">Local</span></div>;
  return <div className="account">
    <Link className="account-link" to="/account" title="Account and sign-in methods">
      {user.avatar_url ? <img className="account-avatar" src={user.avatar_url} alt="" referrerPolicy="no-referrer" /> : <span className="account-avatar account-initial" aria-hidden="true">{user.display_name.slice(0, 1).toUpperCase()}</span>}
      <span className="account-name" title={`Signed in as ${user.display_name}`}>{user.display_name}</span>
    </Link>
    <button className="account-out" onClick={() => void signOut()} aria-label="Sign out" title="Sign out"><LogOut size={15} aria-hidden="true" /></button>
  </div>;
}
