"use client";

import { useEffect, useRef, useState, useSyncExternalStore } from "react";
import { createPortal } from "react-dom";
import { Icon } from "@/components/ui/Icon";
import type { DjangoHistoryEvent } from "@/lib/django/types";
import { describeEvent, type Tone } from "./events";
import styles from "./django.module.css";

const SHOW_MS = 6000;
const noop = () => () => {};
const MAX = 4;

interface Toast {
  id: number;
  kind: string;
  title: string;
  detail: string | null;
  tone: Tone;
}

/**
 * Announces history events that arrive while the page is open (worker steps and other operators'
 * commands). Events already present on first render, and the viewer's own commands, are not repeated.
 */
export function LiveToasts({ events, me }: { events: DjangoHistoryEvent[]; me: string }) {
  const seen = useRef<number>(Math.max(0, ...events.map((e) => e.version)));
  const [toasts, setToasts] = useState<Toast[]>([]);

  useEffect(() => {
    const fresh = events.filter((e) => e.version > seen.current).sort((a, b) => a.version - b.version);
    if (!fresh.length) return;
    seen.current = Math.max(seen.current, ...fresh.map((e) => e.version));
    // One refresh can bring several minutes at once: keep only the latest of each kind, and a newer
    // toast of a kind replaces the one on screen (the minute counter updates in place).
    const latest = new Map<string, DjangoHistoryEvent>();
    for (const e of fresh) if (e.actor !== me) latest.set(e.type, e);
    const add = [...latest.values()].map((e) => ({ id: e.version, kind: e.type, ...describeEvent(e) }));
    if (!add.length) return;
    // Defer the state update out of the effect body (react-hooks/set-state-in-effect).
    const t = setTimeout(() => setToasts((cur) => [...cur.filter((x) => !add.some((a) => a.kind === x.kind)), ...add].slice(-MAX)), 0);
    return () => clearTimeout(t);
  }, [events, me]);

  useEffect(() => {
    if (!toasts.length) return;
    const oldest = toasts[0]!;
    const t = setTimeout(() => setToasts((cur) => cur.filter((x) => x.id !== oldest.id)), SHOW_MS);
    return () => clearTimeout(t);
  }, [toasts]);

  // Portal to <body>: the page's entrance animation transforms ancestors, which would pin "fixed" to them.
  const client = useSyncExternalStore(noop, () => true, () => false);
  if (!client) return null;
  return createPortal(
    <div className={styles.toasts} role="status" aria-live="polite" data-testid="dj-toasts">
      {toasts.map((t) => (
        <div key={t.id} className={`${styles.toast} ${styles[`toast_${t.tone}`]}`} data-testid="dj-toast">
          <span className={styles.toastIcon} aria-hidden="true">
            <Icon name={t.tone === "good" ? "check" : t.tone === "warn" ? "alert" : "pulse"} size={14} />
          </span>
          <span className={styles.toastBody}>
            <strong>{t.title}</strong>
            {t.detail ? <span>{t.detail}</span> : null}
          </span>
          <button type="button" className={styles.toastClose} aria-label="Dismiss" onClick={() => setToasts((cur) => cur.filter((x) => x.id !== t.id))}>
            <Icon name="x" size={12} />
          </button>
        </div>
      ))}
    </div>,
    document.body,
  );
}
