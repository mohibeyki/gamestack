import { ReactNode, useEffect, useRef } from 'react';

// Closes the topmost dialog on Escape.
function useEscape(onClose: () => void) {
  useEffect(() => {
    const handler = (event: KeyboardEvent) => { if (event.key === 'Escape' && !event.defaultPrevented) { event.preventDefault(); onClose(); } };
    document.addEventListener('keydown', handler);
    return () => document.removeEventListener('keydown', handler);
  }, [onClose]);
}

const FOCUSABLE = 'a[href],button:not([disabled]),input:not([disabled]),select:not([disabled]),textarea:not([disabled]),[tabindex]:not([tabindex="-1"])';

// Moves focus into a modal dialog when it opens (unless a field already took it), keeps Tab inside it and gives focus
// back to what opened it. Put the returned ref and tabIndex={-1} on the dialog element.
function useDialogFocus<T extends HTMLElement>() {
  const ref = useRef<T>(null);
  const opener = useRef(document.activeElement); // read while rendering, before an autoFocus field takes focus
  useEffect(() => {
    const dialog = ref.current;
    if (!dialog?.contains(document.activeElement)) dialog?.focus();
    const onKey = (event: KeyboardEvent) => {
      if (event.key !== 'Tab' || !dialog) return;
      const items = [...dialog.querySelectorAll<HTMLElement>(FOCUSABLE)];
      const first = items[0], last = items[items.length - 1];
      const active = document.activeElement;
      if (!first || !last) { event.preventDefault(); return; }
      if (!dialog.contains(active)) { event.preventDefault(); first.focus(); }
      else if (event.shiftKey && (active === first || active === dialog)) { event.preventDefault(); last.focus(); }
      else if (!event.shiftKey && active === last) { event.preventDefault(); first.focus(); }
    };
    document.addEventListener('keydown', onKey);
    return () => {
      document.removeEventListener('keydown', onKey);
      if (opener.current instanceof HTMLElement && opener.current.isConnected) opener.current.focus();
    };
  }, []);
  return ref;
}

// A modal dialog over a backdrop: Escape or a click outside closes it, focus stays inside it.
export function Modal({ label, className, onClose, children }: { label: string; className: string; onClose: () => void; children: ReactNode }) {
  useEscape(onClose);
  const ref = useDialogFocus<HTMLElement>();
  return <div className="modal-backdrop" onMouseDown={event => { if (event.target === event.currentTarget) onClose(); }}>
    <section ref={ref} tabIndex={-1} className={`modal ${className}`} role="dialog" aria-modal="true" aria-label={label}>{children}</section>
  </div>;
}
