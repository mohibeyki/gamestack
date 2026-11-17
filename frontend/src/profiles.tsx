import { createContext, ReactNode, useCallback, useContext, useEffect, useState } from 'react';
import { Check, Gamepad2, LoaderCircle, Pencil, Plus, Trash2, X } from 'lucide-react';
import { api, clearProfile, getLastProfileId, getProfileId, PROFILE_REQUIRED_EVENT, Profile, setProfileId } from './api';
import './profiles.css';

const ProfileContext = createContext<{ profile: Profile; switchProfile: () => void } | null>(null);

export function useProfile() {
  const value = useContext(ProfileContext);
  if (!value) throw new Error('useProfile must be used inside ProfileGate');
  return value;
}

/** Shows "Who's playing?" until a profile is chosen on this browser, then renders the app. The choice is remembered. */
export function ProfileGate({ children }: { children: ReactNode }) {
  const [profiles, setProfiles] = useState<Profile[] | null>(null);
  const [currentId, setCurrentId] = useState<number | null>(() => getProfileId());
  const [error, setError] = useState('');

  const load = useCallback(async () => {
    try { setProfiles((await api.profiles()).profiles); setError(''); }
    catch (e) { setError(e instanceof Error ? e.message : 'Could not load profiles'); }
  }, []);
  useEffect(() => { void load(); }, [load]);
  useEffect(() => {
    const back = () => { setCurrentId(null); void load(); };
    window.addEventListener(PROFILE_REQUIRED_EVENT, back);
    return () => window.removeEventListener(PROFILE_REQUIRED_EVENT, back);
  }, [load]);

  const choose = useCallback((profile: Profile) => { setProfileId(profile.id); setCurrentId(profile.id); }, []);
  const switchProfile = useCallback(() => { clearProfile(); setCurrentId(null); void load(); }, [load]);

  if (profiles === null) {
    return error
      ? <div className="profile-gate"><div className="notice notice-error">{error}</div><button className="button button-secondary" onClick={() => void load()}>Try again</button></div>
      : <div className="page-loading"><LoaderCircle className="spin" /> Loading…</div>;
  }
  const current = profiles.find(profile => profile.id === currentId);
  if (!current) {
    return <ProfilePicker profiles={profiles} onChoose={choose} onChanged={load}
      onDeleted={id => { if (id === currentId) setCurrentId(null); }} />;
  }
  // Keying by profile guarantees no state from one profile survives into another.
  return <ProfileContext.Provider value={{ profile: current, switchProfile }}><div key={current.id}>{children}</div></ProfileContext.Provider>;
}

const HUES = [262, 205, 38, 160, 330, 12, 190, 90];
const hue = (id: number) => HUES[id % HUES.length];

function Avatar({ profile }: { profile: Profile }) {
  return <span className="profile-avatar" style={{ ['--hue' as string]: hue(profile.id) }} aria-hidden="true">{profile.name.trim().charAt(0).toUpperCase()}</span>;
}

function NameForm({ initial = '', label, onSave, onCancel }: { initial?: string; label: string; onSave: (name: string) => Promise<void>; onCancel: () => void }) {
  const [name, setName] = useState(initial);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  return <form className="profile-form" onSubmit={async event => {
    event.preventDefault();
    if (!name.trim() || busy) return;
    setBusy(true); setError('');
    try { await onSave(name.trim()); }
    catch (e) { setError(e instanceof Error ? e.message : 'Could not save'); setBusy(false); }
  }}>
    <label>{label}<input autoFocus maxLength={40} value={name} disabled={busy} onChange={event => setName(event.target.value)} onKeyDown={event => { if (event.key === 'Escape') onCancel(); }} /></label>
    <div className="profile-form-actions"><button type="submit" className="button button-primary" disabled={busy || !name.trim()}><Check size={14} /> Save</button><button type="button" className="button button-secondary" onClick={onCancel} disabled={busy}><X size={14} /> Cancel</button></div>
    {error && <p className="inline-error" role="alert">{error}</p>}
  </form>;
}

function ProfilePicker({ profiles, onChoose, onChanged, onDeleted }: { profiles: Profile[]; onChoose: (profile: Profile) => void; onChanged: () => Promise<void>; onDeleted: (id: number) => void }) {
  const [managing, setManaging] = useState(false);
  const [adding, setAdding] = useState(profiles.length === 0);
  const [renaming, setRenaming] = useState<number | null>(null);
  const [error, setError] = useState('');
  const last = getLastProfileId();

  async function remove(profile: Profile) {
    if (!window.confirm(`Delete “${profile.name}” and everything in it (board, notes, ratings, Steam library, saved connections)? This cannot be undone.`)) return;
    try { await api.deleteProfile(profile.id); onDeleted(profile.id); await onChanged(); setError(''); }
    catch (e) { setError(e instanceof Error ? e.message : 'Could not delete profile'); }
  }

  return <main className="profile-gate">
    <div className="brand-mark"><Gamepad2 size={26} /></div>
    <h1>{profiles.length ? 'Who’s playing?' : 'Welcome to Gamestack'}</h1>
    {!profiles.length && <p className="profile-hint">Create a profile to get your own board, ratings and Steam library.</p>}
    {error && <div className="notice notice-error"><span>{error}</span><button onClick={() => setError('')} aria-label="Dismiss"><X size={16} /></button></div>}
    <ul className="profile-grid">
      {profiles.map(profile => <li key={profile.id}>
        {renaming === profile.id
          ? <NameForm initial={profile.name} label="Profile name" onCancel={() => setRenaming(null)} onSave={async name => { await api.renameProfile(profile.id, name); setRenaming(null); await onChanged(); }} />
          : <div className={`profile-tile ${managing ? 'is-managing' : ''}`}>
            <button className="profile-pick" autoFocus={!managing && profile.id === last} disabled={managing} onClick={() => onChoose(profile)} aria-label={`Play as ${profile.name}`}>
              <Avatar profile={profile} /><span className="profile-name">{profile.name}</span>
            </button>
            {managing && <div className="profile-manage"><button className="button button-secondary" onClick={() => setRenaming(profile.id)} aria-label={`Rename ${profile.name}`}><Pencil size={14} /></button><button className="button button-secondary" onClick={() => void remove(profile)} aria-label={`Delete ${profile.name}`}><Trash2 size={14} /></button></div>}
          </div>}
      </li>)}
      {!managing && <li>{adding
        ? <NameForm label="New profile name" onCancel={() => setAdding(false)} onSave={async name => { const created = await api.createProfile(name); await onChanged(); onChoose(created); }} />
        : <button className="profile-tile profile-add" onClick={() => setAdding(true)} aria-label="Add profile"><span className="profile-avatar profile-avatar-add"><Plus size={28} /></span><span className="profile-name">Add profile</span></button>}</li>}
    </ul>
    {profiles.length > 0 && <button className="button button-secondary profile-manage-toggle" onClick={() => { setManaging(value => !value); setRenaming(null); setAdding(false); }}>{managing ? 'Done' : 'Manage profiles'}</button>}
  </main>;
}
