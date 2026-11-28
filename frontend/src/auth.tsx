import { createContext, ReactNode, useCallback, useContext, useEffect, useState } from 'react';
import { Gamepad2, LogIn, LogOut } from 'lucide-react';
import { api, AUTH_REQUIRED_EVENT, forgetProfiles, getSession, Session } from './api';
import './auth.css';
import { errorText } from './format';
import { Loading, Notice } from './ui';

const AUTH_ERRORS: Record<string, string> = {
  not_allowed: 'This Discord account isn’t on the allowlist. Ask the owner to add your Discord user id.',
  state_mismatch: 'That sign-in expired or was started in a different browser. Try again.',
  denied: 'Sign-in was cancelled.',
  discord_error: 'Discord didn’t answer properly. Try again in a moment.',
};
export const authErrorText = (code: string) => AUTH_ERRORS[code] ?? 'Sign-in failed. Try again.';

const AuthContext = createContext<{ session: Session | null; signOut: () => Promise<void> }>({ session: null, signOut: async () => {} });
export const useAuth = () => useContext(AuthContext);

// The sign-in error the server put in the address (`/?auth_error=code`); read once and removed from the address bar.
function takeAuthError(): string {
  const params = new URLSearchParams(window.location.search);
  const code = params.get('auth_error');
  if (code === null) return '';
  params.delete('auth_error');
  const rest = params.toString();
  window.history.replaceState(window.history.state, '', window.location.pathname + (rest ? `?${rest}` : '') + window.location.hash);
  return authErrorText(code);
}

export function SignInScreen({ message = '' }: { message?: string }) {
  return <main className="profile-gate sign-in">
    <div className="brand-mark"><Gamepad2 size={26} /></div>
    <h1>Gamestack</h1>
    <p className="profile-hint">Sign in with Discord to open your library.</p>
    {message && <Notice kind="error">{message}</Notice>}
    <a className="button button-primary sign-in-button" href="/api/auth/login"><LogIn size={16} aria-hidden="true" /> Sign in with Discord</a>
  </main>;
}

/** Shows the sign-in screen until the server knows who is asking, then the app. Server answers decide: a 401 anywhere
 *  sends the user back here. When the sign-in check itself fails (offline), the app opens and its own requests report it. */
export function AuthGate({ children }: { children: ReactNode }) {
  const [session, setSession] = useState<Session | null | undefined>(undefined);
  const [message, setMessage] = useState(takeAuthError);

  useEffect(() => {
    let live = true;
    getSession().then(found => { if (live) setSession(found); }, () => { if (live) setSession({ auth: 'none', user: null }); });
    return () => { live = false; };
  }, []);
  useEffect(() => {
    const out = () => setSession(null);
    window.addEventListener(AUTH_REQUIRED_EVENT, out);
    return () => window.removeEventListener(AUTH_REQUIRED_EVENT, out);
  }, []);

  const signOut = useCallback(async () => {
    try { await api.logout(); } catch (e) { if (!(e instanceof Error && e.message.startsWith('Sign in'))) { setMessage(errorText(e, 'Could not sign out')); return; } }
    forgetProfiles();
    setMessage('');
    setSession(null);
  }, []);

  if (session === undefined) return <Loading />;
  if (session === null) return <SignInScreen message={message} />;
  return <AuthContext.Provider value={{ session, signOut }}>{children}</AuthContext.Provider>;
}

/** Name and Sign out for the sidebar; renders nothing when the server has no sign-in (GAMESTACK_AUTH=none). */
export function AccountBadge() {
  const { session, signOut } = useAuth();
  const user = session?.user;
  if (!user) return null;
  return <div className="account">
    {user.avatar_url ? <img className="account-avatar" src={user.avatar_url} alt="" referrerPolicy="no-referrer" /> : <span className="account-avatar account-initial" aria-hidden="true">{user.username.slice(0, 1).toUpperCase()}</span>}
    <span className="account-name" title={`Signed in as ${user.username}`}>{user.username}</span>
    <button className="account-out" onClick={() => void signOut()} aria-label="Sign out" title="Sign out"><LogOut size={15} aria-hidden="true" /></button>
  </div>;
}
