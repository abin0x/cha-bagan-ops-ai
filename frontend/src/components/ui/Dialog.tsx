"use client";

import { useCallback, useEffect, useId, useRef, type ReactNode } from "react";

const reducedMotion = () => typeof window !== "undefined" && window.matchMedia("(prefers-reduced-motion: reduce)").matches;

/**
 * Focus-managed modal built on the native <dialog>: showModal() traps focus and handles Escape;
 * on close we return focus to the element that opened it. Opening rises from the bottom of the
 * screen like an app leaving the dock; closing plays the same motion back before the dialog closes.
 */
export function Dialog({
  open,
  onClose,
  title,
  subtitle,
  children,
  testId,
  tone,
  size = "md",
  keepMounted = false,
}: {
  open: boolean;
  onClose: () => void;
  title: string;
  subtitle?: ReactNode;
  children: ReactNode;
  testId?: string;
  tone?: "danger";
  size?: "md" | "wide";
  /** Keep the content in the document while closed (hidden), so it stays searchable. */
  keepMounted?: boolean;
}) {
  const ref = useRef<HTMLDialogElement>(null);
  const opener = useRef<Element | null>(null);
  const titleId = useId();

  /** Play the closing motion, then close for real (which fires "close"). */
  const animateClose = useCallback(() => {
    const d = ref.current;
    if (!d?.open || d.classList.contains("is-closing")) return;
    if (reducedMotion()) {
      d.close();
      return;
    }
    d.classList.add("is-closing");
    let done = false;
    const finish = () => {
      if (done) return;
      done = true;
      d.classList.remove("is-closing");
      d.close();
    };
    d.addEventListener("animationend", finish, { once: true });
    setTimeout(finish, 400);
  }, []);

  useEffect(() => {
    const d = ref.current;
    if (!d) return;
    if (open && !d.open) {
      opener.current = document.activeElement;
      d.showModal();
    } else if (!open && d.open) {
      animateClose();
    }
  }, [open, animateClose]);

  useEffect(() => {
    const d = ref.current;
    if (!d) return;
    const handle = () => {
      onClose();
      const el = opener.current as HTMLElement | null;
      if (el && typeof el.focus === "function") el.focus();
    };
    const cancel = (e: Event) => {
      e.preventDefault();
      animateClose();
    };
    d.addEventListener("close", handle);
    d.addEventListener("cancel", cancel);
    return () => {
      d.removeEventListener("close", handle);
      d.removeEventListener("cancel", cancel);
    };
  }, [onClose, animateClose]);

  return (
    <dialog
      ref={ref}
      aria-labelledby={titleId}
      className={`cb-dialog${tone === "danger" ? " cb-dialog-danger" : ""}${size === "wide" ? " cb-dialog-wide" : ""}`}
      data-testid={testId}
      onClick={(e) => {
        // A click on the backdrop lands on the <dialog> element itself.
        if (e.target === e.currentTarget) animateClose();
      }}
    >
      <div className="cb-dialog-head">
        <span className="cb-dialog-lights" aria-hidden="true">
          <button type="button" tabIndex={-1} className="cb-light cb-light-red" onClick={animateClose} />
          <span className="cb-light cb-light-amber" />
          <span className="cb-light cb-light-green" />
        </span>
        <div className="cb-dialog-titles">
          <h2 id={titleId}>{title}</h2>
          {subtitle ? <p>{subtitle}</p> : null}
        </div>
        <button type="button" className="btn btn-quiet btn-sm" onClick={animateClose} aria-label="Close dialog">
          Close
        </button>
      </div>
      <div className="cb-dialog-body">{open || keepMounted ? children : null}</div>
    </dialog>
  );
}
