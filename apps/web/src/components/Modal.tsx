'use client';

import { useEffect, useRef } from 'react';
import type { ReactNode } from 'react';

interface ModalProps {
  children: ReactNode;
  className?: string;
  labelledBy: string;
  onDismiss: () => void;
  returnFocusKey?: string;
}

export function Modal({ children, className, labelledBy, onDismiss, returnFocusKey }: ModalProps) {
  const element = useRef<HTMLDialogElement>(null);

  useEffect(() => {
    const dialog = element.current;
    if (!dialog) return;
    const focused = document.activeElement;
    if (!dialog.open) dialog.showModal();
    return () => {
      if (dialog.open) dialog.close();
      if (focused instanceof HTMLElement && focused !== document.body && focused.isConnected && !focused.matches(':disabled')) {
        focused.focus();
      } else {
        const fallback = returnFocusKey ? Array.from(document.querySelectorAll<HTMLElement>('[data-modal-trigger]')).find((item) => item.dataset.modalTrigger === returnFocusKey) : null;
        (fallback ?? document.querySelector<HTMLElement>('main h1'))?.focus();
      }
    };
  }, [returnFocusKey]);

  return <dialog ref={element} className={className} aria-labelledby={labelledBy} onCancel={(event) => { event.preventDefault(); onDismiss(); }}>
    {children}
  </dialog>;
}
