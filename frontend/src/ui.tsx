import { ReactNode } from 'react';
import { LoaderCircle, X } from 'lucide-react';

export function Loading() {
  return <div className="page-loading"><LoaderCircle className="spin" /> Loading…</div>;
}

// A message box; with onDismiss it gets a close button.
export function Notice({ kind, onDismiss, dismissLabel = 'Dismiss', role, children }: {
  kind: 'error' | 'success' | 'warning' | 'info'; onDismiss?: () => void; dismissLabel?: string; role?: 'status'; children: ReactNode;
}) {
  return <div className={`notice notice-${kind}`} role={role}>{children}{onDismiss && <button onClick={onDismiss} aria-label={dismissLabel}><X size={16} /></button>}</div>;
}
