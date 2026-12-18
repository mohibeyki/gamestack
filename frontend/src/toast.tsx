import { useEffect, useState } from 'react';
import { X } from 'lucide-react';

export type ToastState = { message: string; undo?: () => void };

export function useToast() {
  const [toast, setToast] = useState<ToastState | null>(null);
  useEffect(() => {
    if (!toast) return;
    const timer = window.setTimeout(() => setToast(null), 6000);
    return () => window.clearTimeout(timer);
  }, [toast]);
  return [toast, setToast] as const;
}

export function Toast({ toast, onClose }: { toast: ToastState; onClose: () => void }) {
  return <div className="toast" role="status"><span>{toast.message}</span>{toast.undo && <button onClick={toast.undo}>Undo</button>}
    <button className="toast-close" aria-label="Dismiss" onClick={onClose}><X size={14} /></button></div>;
}
