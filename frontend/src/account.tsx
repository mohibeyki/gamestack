import { useCallback, useState } from 'react';
import { Link } from 'react-router-dom';
import { Check, Copy, RefreshCw, Trash2, Unlink } from 'lucide-react';
import { api, CreatedInvite, IntegrationStatuses, Invite, SignInProvider } from './api';
import { expiryHint } from './format';
import { GogModal, NintendoModal, PsnModal } from './psnmodal';
import { PROVIDER_NAME, useAuth } from './auth';
import { PROVIDER_ICONS, ProviderIcon } from './providerIcons';
import './account.css';
import { useAction, useLoad } from './hooks';
import { Loading, Notice } from './ui';

const PROVIDERS: SignInProvider[] = ['discord', 'steam', 'xbox'];
const when = (iso: string | null) => (iso ? new Date(iso).toLocaleDateString() : '');

/** The sign-in methods linked to this account, each with Link and Unlink; the last one cannot be unlinked. Xbox is also a store:
 *  its row says when the Xbox sign-in has expired (link again to renew it) and why the server cannot offer it. */
export function AccountSection({ available, integrations }: { available: SignInProvider[]; integrations?: IntegrationStatuses | null }) {
  const { session, refresh } = useAuth();
  const { busy, error, run } = useAction();
  const linked = session?.user?.providers;
  if (!linked) return null;
  const count = PROVIDERS.filter(p => linked[p]).length;
  return <section className="account-section" aria-labelledby="sign-in-methods">
    <h2 id="sign-in-methods">Sign-in methods</h2>
    <p className="help-text">Link more than one to sign in either way. Accounts are never merged: a Discord, Steam or Xbox account that already belongs to another user can’t be linked here. Xbox also syncs your Xbox games and achievements.</p>
    {error && <Notice kind="error">{error}</Notice>}
    <ul className="provider-list">
      {PROVIDERS.map(provider => {
        const found = linked[provider];
        const name = PROVIDER_NAME[provider];
        const unavailable = provider === 'xbox' ? integrations?.service?.xbox?.message : 'Not available on this server';
        if (!found && !available.includes(provider) && !unavailable) return null;
        const expired = provider === 'xbox' && !!integrations?.xbox?.needs_reconnect;
        return <li key={provider} className={`provider-row ${expired ? 'is-warning' : ''}`}>
          <div className="provider-who">
            {found?.avatar_url ? <img className="account-avatar" src={found.avatar_url} alt="" referrerPolicy="no-referrer" /> : <span className="account-avatar account-initial" aria-hidden="true">{PROVIDER_ICONS[provider] ? <ProviderIcon provider={provider} /> : name[0]}</span>}
            <div><strong>{name}</strong><small>{found ? `${found.name} · linked ${when(found.linked_at)}` : 'Not linked'}</small>
            {expired && <small className="provider-hint">Sign-in expired. Reconnect to keep syncing.</small>}</div>
          </div>
          <div className="provider-actions">
            {found && expired && <a className="button button-secondary" href={`/api/auth/${provider}/login?link=1`}><RefreshCw size={15} aria-hidden="true" /> Reconnect <span className="sr-only">{name}</span></a>}
            {found
              ? <button className="button button-secondary" disabled={busy || count < 2} title={count < 2 ? 'This is your only sign-in method' : undefined}
                  onClick={() => void run(async () => { await api.unlinkProvider(provider); await refresh(); }, `Could not unlink ${name}`)}><Unlink size={15} aria-hidden="true" /> Unlink <span className="sr-only">{name}</span></button>
              : available.includes(provider)
                ? <a className="button button-primary" href={`/api/auth/${provider}/login?link=1`}><ProviderIcon provider={provider} size={16} /> Link <span className="sr-only">{name}</span></a>
                : <small>{unavailable}</small>}
          </div>
        </li>;
      })}
    </ul>
  </section>;
}

type ConnectionRowProps = {
  provider: string; name: string; avatarUrl?: string | null; loaded: boolean; connected: boolean; needsReconnect: boolean;
  summary: string; hint?: string | null; busy: boolean; onConnect: () => void; onDisconnect: () => void;
};

function ConnectionRow({ provider, name, avatarUrl, loaded, connected, needsReconnect, summary, hint, busy, onConnect, onDisconnect }: ConnectionRowProps) {
  return <li className={`provider-row ${needsReconnect ? 'is-warning' : ''}`}>
    <div className="provider-who">
      {avatarUrl ? <img className="account-avatar" src={avatarUrl} alt="" referrerPolicy="no-referrer" /> : <span className="account-avatar account-initial" aria-hidden="true"><ProviderIcon provider={provider} /></span>}
      <div><strong>{name}</strong>
        <small>{!loaded ? 'Checking…' : needsReconnect ? 'Sign-in expired. Reconnect to keep syncing.' : connected ? summary : 'Not connected'}</small>
        {hint && <small className="provider-hint">{hint}</small>}</div>
    </div>
    <div className="provider-actions">
      {loaded && (connected
        ? <>
            <button className="button button-secondary" disabled={busy} onClick={onConnect}><RefreshCw size={15} aria-hidden="true" /> Reconnect <span className="sr-only">{name}</span></button>
            <button className="button button-secondary" disabled={busy} onClick={onDisconnect}><Unlink size={15} aria-hidden="true" /> Disconnect <span className="sr-only">{name}</span></button>
          </>
        : <button className="button button-primary" onClick={onConnect}><ProviderIcon provider={provider} size={16} /> Connect <span className="sr-only">{name}</span></button>)}
    </div>
  </li>;
}

/** Services connected to sync games (not sign-in methods). Also shown without accounts: connecting works there too. */
export function ConnectedAccounts() {
  const { session, refresh } = useAuth();
  const [version, setVersion] = useState(0);
  const { data, error: loadError } = useLoad(() => api.integrations(), [version], 'Could not load your connections');
  const [modal, setModal] = useState<'psn' | 'gog' | 'nintendo' | null>(null);
  const [notice, setNotice] = useState('');
  const { busy, error, run } = useAction();
  const hasUser = !!session?.user;
  const linkedAs = hasUser ? 'Linked as' : 'Connected as';
  const psnLink = session?.user?.connections?.psn ?? null;
  const gogLink = session?.user?.connections?.gog ?? null;
  const nintendoLink = session?.user?.connections?.nintendo ?? null;
  const psn = data?.psn;
  const gog = data?.gog;
  const nintendo = data?.nintendo;
  const psnConnected = !!psn?.configured || !!psn?.needs_reconnect;
  const gogConnected = !!gog?.configured || !!gog?.needs_reconnect;
  const nintendoConnected = !!nintendo?.configured || !!nintendo?.needs_reconnect;
  const psnName = psn?.online_id ?? psnLink?.online_id ?? null;
  const gogName = gog?.username ?? gogLink?.username ?? null;
  const nintendoName = nintendo?.nickname ?? nintendoLink?.nickname ?? null;
  const linkedSince = (linked_at?: string | null) => (linked_at && hasUser ? ` · linked ${when(linked_at)}` : '');
  async function saved(message: string) { setModal(null); setNotice(message); setVersion(v => v + 1); await refresh(); }
  function disconnect(name: string, remove: () => Promise<unknown>) {
    if (!window.confirm(`Disconnect ${name}? Your synced games stay in your library, but ${name} will stop syncing until you connect again.`)) return;
    void run(async () => { await remove(); await saved(`${name} disconnected.`); }, `Could not disconnect ${name}`);
  }
  return <section className="account-section" aria-labelledby="connected-accounts">
    <h2 id="connected-accounts">Connected accounts</h2>
    <p className="help-text">Used to sync your games. These can’t be used to sign in.</p>
    {notice && <Notice kind="success" role="status" onDismiss={() => setNotice('')}>{notice}</Notice>}
    {(error || loadError) && <Notice kind="error">{error || loadError}</Notice>}
    <ul className="provider-list">
      <ConnectionRow provider="playstation" name="PlayStation" avatarUrl={psnLink?.avatar_url} loaded={!!data} connected={psnConnected} needsReconnect={!!psn?.needs_reconnect}
        summary={`${linkedAs} ${psnName ?? 'your PlayStation account'}${linkedSince(psnLink?.linked_at)}`} hint={psn?.configured ? expiryHint(psn.expires_at) : null}
        busy={busy} onConnect={() => setModal('psn')} onDisconnect={() => disconnect('PlayStation', api.disconnectPSN)} />
      <ConnectionRow provider="gog" name="GOG" loaded={!!data} connected={gogConnected} needsReconnect={!!gog?.needs_reconnect}
        summary={`${linkedAs} ${gogName ?? 'your GOG account'}${linkedSince(gogLink?.linked_at)}`}
        busy={busy} onConnect={() => setModal('gog')} onDisconnect={() => disconnect('GOG', api.disconnectGOG)} />
      <ConnectionRow provider="nintendo" name="Nintendo" loaded={!!data} connected={nintendoConnected} needsReconnect={!!nintendo?.needs_reconnect}
        summary={`${linkedAs} ${nintendoName ?? 'your Nintendo account'}${linkedSince(nintendoLink?.linked_at)}`}
        busy={busy} onConnect={() => setModal('nintendo')} onDisconnect={() => disconnect('Nintendo', api.disconnectNintendo)} />
    </ul>
    {modal === 'psn' && <PsnModal configured={psnConnected} onClose={() => setModal(null)} onSaved={saved} />}
    {modal === 'nintendo' && <NintendoModal configured={nintendoConnected} onClose={() => setModal(null)} onSaved={saved} />}
    {modal === 'gog' && <GogModal configured={gogConnected} loginUrl={gog?.login_url} onClose={() => setModal(null)} onSaved={saved} />}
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
    <div className="field-row invite-create">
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

/** The name shown in the sidebar. */
function DisplayName({ current }: { current: string }) {
  const { refresh } = useAuth();
  const [name, setName] = useState(current);
  const { busy, error, run } = useAction();
  const trimmed = name.trim();
  return <section className="account-section" aria-labelledby="display-name-title">
    <h2 id="display-name-title">Display name</h2>
    {error && <Notice kind="error">{error}</Notice>}
    <form className="field-row name-form" onSubmit={event => {
      event.preventDefault();
      void run(async () => { await api.updateMe(trimmed); await refresh(); }, 'Could not save the name');
    }}>
      <label className="field-label">Name<input maxLength={40} value={name} onChange={event => setName(event.target.value)} /></label>
      <button type="submit" className="button button-primary" disabled={busy || !trimmed || trimmed === current}><Check size={15} aria-hidden="true" /> Save</button>
    </form>
  </section>;
}

/** Deleting the account removes the whole library and every connection; typing the name guards against a stray click. */
function DeleteAccount({ name }: { name: string }) {
  const { ended } = useAuth();
  const [typed, setTyped] = useState('');
  const { busy, error, run } = useAction();
  return <section className="account-section danger-zone" aria-labelledby="delete-title">
    <h2 id="delete-title">Delete account</h2>
    <p className="help-text">This deletes your whole library (board, notes, ratings, store progress) and every saved connection, and cannot be undone.
      {' '}<Link to="/sync">Export your library</Link> first if you want a copy.</p>
    {error && <Notice kind="error">{error}</Notice>}
    <div className="field-row name-form">
      <label className="field-label">Type {name} to confirm<input value={typed} autoComplete="off" onChange={event => setTyped(event.target.value)} /></label>
      <button className="button button-danger" disabled={busy || typed !== name} onClick={() => void run(async () => { await api.deleteMe(typed); ended(); }, 'Could not delete the account')}>
        <Trash2 size={15} aria-hidden="true" /> Delete account</button>
    </div>
  </section>;
}

export default function AccountPage() {
  const { session, flash, clearFlash } = useAuth();
  const { data } = useLoad(() => api.authProviders(), [], 'Could not load the sign-in methods');
  const { data: integrations } = useLoad(() => api.integrations(), [], 'Could not load your connections');
  const user = session?.user;
  if (!user) return <main className="page account-page"><h1>Account</h1><Notice kind="info">Sign-in is off (local mode). This server has a single library and no account to manage.</Notice><ConnectedAccounts /></main>;
  return <main className="page account-page">
    <h1>Account</h1>
    {user.is_admin && <p className="help-text">You are an admin.</p>}
    {flash && <Notice kind={flash.kind} onDismiss={clearFlash}>{flash.text}</Notice>}
    <DisplayName key={user.display_name} current={user.display_name} />
    <AccountSection available={data?.providers ?? []} integrations={integrations} />
    <ConnectedAccounts />
    {user.is_admin && session.signup === 'invite' && <InvitesPanel />}
    <DeleteAccount name={user.display_name} />
  </main>;
}
