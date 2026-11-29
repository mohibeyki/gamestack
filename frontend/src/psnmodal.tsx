import { ReactNode, useState } from 'react';
import { X } from 'lucide-react';
import { api } from './api';
import { useAction } from './hooks';
import { Modal } from './modal';
import { Notice } from './ui';

type TokenModalProps = {
  title: string; intro: string; steps: ReactNode; field: string; placeholder: string; empty: string; note: string; configured: boolean;
  save: (code: string) => Promise<unknown>; test: () => Promise<string | null>; disconnect: () => Promise<unknown>;
  onClose: () => void; onSaved: (msg: string) => Promise<void>;
};

// The sign-in dialog for stores that hand over a one-time code (PlayStation, GOG).
export function TokenModal({ title, intro, steps, field, placeholder, empty, note, configured, save, test, disconnect, onClose, onSaved }: TokenModalProps) {
  const [code, setCode] = useState('');
  const [message, setMessage] = useState('');
  const { busy, error, setError, run } = useAction();
  function connect() {
    if (!code.trim()) { setError(empty); return; }
    setMessage('');
    void run(async () => {
      await save(code.trim());
      const account = await test();
      const successMessage = account ? `Connected to ${title} as ${account}.` : `Connected to ${title}.`;
      setMessage(successMessage);
      await onSaved(successMessage);
    }, `Could not connect to ${title}`);
  }
  const disconnectStore = () => run(async () => { await disconnect(); await onSaved(`${title} disconnected.`); }, 'Could not disconnect');
  return <Modal label={`Connect ${title}`} className="credentials-modal" onClose={onClose}>
    <button className="modal-close" onClick={onClose} aria-label="Close"><X /></button><div className="eyebrow">INTEGRATION SETUP</div><h2>Connect {title}</h2>
    <p className="modal-intro">{intro}</p>
    <ol className="help-text">{steps}</ol>
    <label className="field-label">{field}
      <input type="password" autoComplete="new-password" value={code} onChange={e => setCode(e.target.value)} 
        placeholder={configured ? 'Connected; paste a new code to reconnect' : placeholder} /></label>
    <p className="help-text">{note}</p>
    {error && <Notice kind="error">{error}</Notice>}{message && <Notice kind="success">{message}</Notice>}
    <div className="modal-actions">{configured && <button className="button button-secondary" disabled={busy} onClick={() => void disconnectStore()}>Disconnect</button>}
      <button className="button button-secondary" onClick={onClose}>Cancel</button><button className="button button-primary" disabled={busy} onClick={connect}>
      {busy ? 'Connecting…' : 'Connect & test'}</button></div>
  </Modal>;
}

type PsnModalProps = { configured: boolean; onClose: () => void; onSaved: (msg: string) => Promise<void> };

/** The guided NPSSO dialog for connecting or reconnecting PlayStation; used by the Sync and Account pages. A refusal from
 *  the server (such as the PSN account belonging to another Gamestack account) is shown in the dialog. */
export function PsnModal({ configured, onClose, onSaved }: PsnModalProps) {
  return <TokenModal title="PlayStation" field="NPSSO code" placeholder="Paste NPSSO" empty="Paste your NPSSO code first." configured={configured}
    intro="PlayStation has no public sign-in for apps, so you hand Gamestack a one-time code from your own browser session."
    steps={<>
      <li>Sign in at <a href="https://www.playstation.com" target="_blank" rel="noreferrer">playstation.com</a> in this browser.</li>
      <li>Then open <a href="https://ca.account.sony.com/api/v1/ssocookie" target="_blank" rel="noreferrer">ca.account.sony.com/api/v1/ssocookie</a>.</li>
      <li>Copy the <code>npsso</code> value (pasting the whole page text is fine) and paste it below.</li>
    </>}
    note="Gamestack swaps the code for an expiring sign-in and does not keep the NPSSO itself, so you will need to reconnect from time to time. This uses an unofficial PlayStation API that may stop working."
    save={api.savePSN} test={async () => (await api.testPSN()).online_id} disconnect={api.disconnectPSN} onClose={onClose} onSaved={onSaved} />;
}

type GogModalProps = { configured: boolean; loginUrl?: string; onClose: () => void; onSaved: (msg: string) => Promise<void> };

/** The guided code dialog for connecting or reconnecting GOG; used by the Sync and Account pages. */
export function GogModal({ configured, loginUrl, onClose, onSaved }: GogModalProps) {
  return <TokenModal title="GOG" field="Code or redirect URL" placeholder="Paste code or URL" empty="Paste the code or the redirect URL first." configured={configured}
    intro="GOG has no public API for apps, so you sign in on GOG's own page and hand Gamestack the one-time code it ends with."
    steps={<>
      <li>Open {loginUrl ? <a href={loginUrl} target="_blank" rel="noreferrer">the GOG sign-in page</a> : 'the GOG sign-in page'} and log in.</li>
      <li>You land on a mostly blank page. Copy its address (or just the value after <code>code=</code>).</li>
      <li>Paste it below.</li>
    </>}
    note="Gamestack swaps the code for a sign-in and does not keep the code itself. Only your owned games and their titles are synced. This uses GOG's unofficial Galaxy sign-in, which may stop working."
    save={api.saveGOG} test={async () => (await api.testGOG()).username} disconnect={api.disconnectGOG} onClose={onClose} onSaved={onSaved} />;
}
