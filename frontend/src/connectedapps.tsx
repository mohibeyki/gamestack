import { useState } from 'react';
import { Trash2 } from 'lucide-react';
import { api, ConnectedApp } from './api';
import { ACCESS_NAME } from './connect';
import { syncedAgo } from './format';
import { useAction, useLoad } from './hooks';
import { Toast, useToast } from './toast';
import { CopyField, Loading, Notice } from './ui';
import './account.css';

const ago = (iso: string) => syncedAgo(Date.parse(iso));

export default function ConnectedAppsPage() {
  const [version, setVersion] = useState(0);
  const { data, error: loadError } = useLoad(() => api.connectedApps(), [version], 'Could not load your connected apps');
  const { busy, error, run } = useAction();
  const [toast, setToast] = useToast();

  function revoke(app: ConnectedApp) {
    if (!window.confirm(`Revoke ${app.name}? It loses access to your library at once.`)) return;
    void run(async () => { await api.revokeApp(app.id); setToast({ message: `${app.name} revoked.` }); setVersion(v => v + 1); }, `Could not revoke ${app.name}`);
  }

  if (!data && !loadError) return <Loading />;
  return <main className="page account-page">
    <h1>Connected apps</h1>
    {(error || loadError) && <Notice kind="error">{error || loadError}</Notice>}
    {data && <>
      <section className="account-section">
        <p className="help-text">Add this address as a connector in Claude or any app that supports MCP.</p>
        <CopyField label="MCP address" value={data.mcp_url} />
        <p className="help-text">For Claude Code, run this command:</p>
        <CopyField label="Claude Code command" value={`claude mcp add --transport http gamestack ${data.mcp_url}`} />
      </section>
      <section className="account-section" aria-labelledby="apps-title">
        <h2 id="apps-title">Apps</h2>
        {data.apps.length === 0 ? <p className="help-text">No apps connected yet.</p> : <ul className="provider-list">
          {data.apps.map(app => <li key={app.id} className="provider-row">
            <div className="provider-who"><div>
              <strong>{app.name}</strong>
              <small>{ACCESS_NAME[app.access]} · {app.last_used_at ? `Last used ${ago(app.last_used_at)}` : 'Never used'}</small>
              {app.redirect_host && <small>Returns to {app.redirect_host}</small>}
              {!app.verified && <small className="provider-hint">Unverified app</small>}
            </div></div>
            <div className="provider-actions">
              <button className="button button-secondary" disabled={busy} onClick={() => revoke(app)}><Trash2 size={14} aria-hidden="true" /> Revoke <span className="sr-only">{app.name}</span></button>
            </div>
          </li>)}
        </ul>}
      </section>
      <section className="account-section" aria-labelledby="changes-title">
        <h2 id="changes-title">Recent changes</h2>
        {data.changes.length === 0 ? <p className="help-text">No changes yet.</p> : <ul className="provider-list">
          {data.changes.map(change => <li key={change.id} className="provider-row">
            <div className="provider-who"><div><strong>{change.summary}</strong><small>{change.app} · {ago(change.created_at)}</small></div></div>
          </li>)}
        </ul>}
      </section>
    </>}
    {toast && <Toast toast={toast} onClose={() => setToast(null)} />}
  </main>;
}
