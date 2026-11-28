import { useCallback, useState } from 'react';
import { Copy, Link2, Trash2, Unlink } from 'lucide-react';
import { api, CreatedInvite, Invite, SignInProvider } from './api';
import { PROVIDER_NAME, useAuth } from './auth';
import './account.css';
import { useAction, useLoad } from './hooks';
import { Loading, Notice } from './ui';

const PROVIDERS: SignInProvider[] = ['discord', 'steam'];
const when = (iso: string | null) => (iso ? new Date(iso).toLocaleDateString() : '');

/** The sign-in methods linked to this account, each with Link and Unlink; the last one cannot be unlinked. */
export function AccountSection({ available }: { available: SignInProvider[] }) {
  const { session, refresh } = useAuth();
  const { busy, error, run } = useAction();
  const linked = session?.providers;
  if (!session?.user || !linked) return null;
  const count = PROVIDERS.filter(p => linked[p]).length;
  return <section className="account-section" aria-labelledby="sign-in-methods">
    <h2 id="sign-in-methods">Sign-in methods</h2>
    <p className="help-text">Link both to sign in either way. Accounts are never merged: a Discord or Steam account that already belongs to another user can’t be linked here.</p>
    {error && <Notice kind="error">{error}</Notice>}
    <ul className="provider-list">
      {PROVIDERS.map(provider => {
        const found = linked[provider];
        const name = PROVIDER_NAME[provider];
        return <li key={provider} className="provider-row">
          <div className="provider-who">
            {found?.avatar_url ? <img className="account-avatar" src={found.avatar_url} alt="" referrerPolicy="no-referrer" /> : <span className="account-avatar account-initial" aria-hidden="true">{name[0]}</span>}
            <div><strong>{name}</strong><small>{found ? `${found.name} · linked ${when(found.linked_at)}` : 'Not linked'}</small></div>
          </div>
          {found
            ? <button className="button button-secondary" disabled={busy || count < 2} title={count < 2 ? 'This is your only sign-in method' : undefined}
                onClick={() => void run(async () => { await api.unlinkProvider(provider); await refresh(); }, `Could not unlink ${name}`)}><Unlink size={15} aria-hidden="true" /> Unlink<span className="sr-only"> {name}</span></button>
            : available.includes(provider)
              ? <a className="button button-primary" href={`/api/auth/${provider}/login?link=1`}><Link2 size={15} aria-hidden="true" /> Link<span className="sr-only"> {name}</span></a>
              : <small>Not available on this server</small>}
        </li>;
      })}
    </ul>
  </section>;
}

const STATUS_TEXT: Record<Invite['status'], string> = { pending: 'Waiting', used: 'Used', expired: 'Expired' };

/** Admins: create single-use invite links (copy the link, shown once), see who used them, revoke them. */
export function InvitesPanel() {
  const [version, setVersion] = useState(0);
  const { data, error: loadError } = useLoad(() => api.invites(), [version], 'Could not load the invites');
  const [created, setCreated] = useState<CreatedInvite | null>(null);
  const [copied, setCopied] = useState(false);
  const [days, setDays] = useState(7);
  const { busy, error, run } = useAction();
  const reload = useCallback(() => setVersion(v => v + 1), []);
  async function copy(url: string) {
    try { await navigator.clipboard.writeText(url); setCopied(true); } catch { setCopied(false); }
  }
  return <section className="account-section" aria-labelledby="invites-title">
    <h2 id="invites-title">Invites</h2>
    <p className="help-text">An invite link lets one new person create an account with Discord or Steam. It works once and expires on its own.</p>
    {(error || loadError) && <Notice kind="error">{error || loadError}</Notice>}
    <div className="invite-create">
      <label className="field-label">Valid for (days)<input type="number" min={1} max={30} value={days} onChange={e => setDays(Number(e.target.value))} /></label>
      <button className="button button-primary" disabled={busy || !(days >= 1 && days <= 30)} onClick={() => void run(async () => { setCopied(false); setCreated(await api.createInvite(days)); reload(); }, 'Could not create the invite')}>Create invite link</button>
    </div>
    {created && <div className="invite-new">
      <p className="help-text">Copy this link now; it is not shown again.</p>
      <div className="invite-url"><input readOnly aria-label="Invite link" value={created.url} onFocus={e => e.target.select()} />
        <button className="button button-secondary" onClick={() => void copy(created.url)}><Copy size={15} aria-hidden="true" /> {copied ? 'Copied' : 'Copy link'}</button></div>
    </div>}
    {!data ? (loadError ? null : <Loading />) : data.invites.length === 0 ? <p className="help-text">No invites yet.</p> :
      <table className="invite-table"><thead><tr><th>Status</th><th>Created</th><th>Expires</th><th>Used by</th><th /></tr></thead><tbody>
        {data.invites.map(invite => <tr key={invite.id}>
          <td>{STATUS_TEXT[invite.status]}</td><td>{when(invite.created_at)}</td><td>{when(invite.expires_at)}</td>
          <td>{invite.status === 'used' ? `${invite.used_by ?? 'a deleted account'}, ${when(invite.used_at)}` : ''}</td>
          <td><button className="button button-secondary" disabled={busy} aria-label={`Revoke invite ${invite.id}`}
            onClick={() => void run(async () => { await api.revokeInvite(invite.id); reload(); }, 'Could not revoke the invite')}><Trash2 size={14} aria-hidden="true" /> {invite.status === 'pending' ? 'Revoke' : 'Remove'}</button></td>
        </tr>)}
      </tbody></table>}
  </section>;
}

export default function AccountPage() {
  const { session, flash, clearFlash } = useAuth();
  const { data } = useLoad(() => api.authProviders(), [], 'Could not load the sign-in methods');
  if (!session?.user) return <main className="page"><h1>Account</h1><p>Sign-in is turned off on this server, so there is no account to manage.</p></main>;
  return <main className="page account-page">
    <h1>Account</h1>
    <p className="help-text">Signed in as <strong>{session.user.display_name}</strong>{session.user.is_admin ? ' (admin)' : ''}.</p>
    {flash && <Notice kind={flash.kind} onDismiss={clearFlash}>{flash.text}</Notice>}
    <AccountSection available={data?.providers ?? []} />
    {session.user.is_admin && session.signup === 'invite' && <InvitesPanel />}
  </main>;
}
