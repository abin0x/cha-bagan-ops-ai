"use client";

import { useEffect, useId, useRef, type ReactNode } from "react";

/**
 * Focus-managed modal built on the native <dialog>: showModal() traps focus
 * and handles Escape; on close we return focus to the element that opened it.
 */
export function Dialog({ open, onClose, title, children, testId, tone }: { open: boolean; onClose: () => void; title: string; children: ReactNode; testId?: string; tone?: "danger" }) {
  const ref = useRef<HTMLDialogElement>(null);
  const opener = useRef<Element | null>(null);
  const titleId = useId();

  useEffect(() => {
    const d = ref.current;
    if (!d) return;
    if (open && !d.open) {
      opener.current = document.activeElement;
      d.showModal();
    } else if (!open && d.open) {
      d.close();
    }
  }, [open]);

  useEffect(() => {
    const d = ref.current;
    if (!d) return;
    const handle = () => {
      onClose();
      const el = opener.current as HTMLElement | null;
      if (el && typeof el.focus === "function") el.focus();
    };
    d.addEventListener("close", handle);
    return () => d.removeEventListener("close", handle);
  }, [onClose]);

  return (
    <dialog ref={ref} aria-labelledby={titleId} className={`cb-dialog${tone === "danger" ? " cb-dialog-danger" : ""}`} data-testid={testId}>
      <div className="cb-dialog-head">
        <h2 id={titleId}>{title}</h2>
        <button type="button" className="btn btn-quiet btn-sm" onClick={() => ref.current?.close()} aria-label="Close dialog">
          Close
        </button>
      </div>
      <div className="cb-dialog-body">{open ? children : null}</div>
    </dialog>
  );
}
