"use client";

import { useRouter } from "next/navigation";
import { useEffect, useMemo, useRef, useState } from "react";
import { Icon } from "@/components/ui/Icon";
import { NAV_ITEMS } from "@/config/navigation";
import styles from "./shell.module.css";

type Entry = { id: string; label: string; hint: string; group: string; href: string; icon: Parameters<typeof Icon>[0]["name"] };

/** ⌘K / Ctrl+K: jump to any page, or straight to an incident by its id. */
export function CommandPalette() {
  const router = useRouter();
  const dialog = useRef<HTMLDialogElement>(null);
  const input = useRef<HTMLInputElement>(null);
  const [q, setQ] = useState("");
  const [sel, setSel] = useState(0);

  const open = () => {
    setQ("");
    setSel(0);
    dialog.current?.showModal();
    requestAnimationFrame(() => input.current?.focus());
  };
  const close = () => dialog.current?.close();

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k") {
        e.preventDefault();
        if (dialog.current?.open) close();
        else open();
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  const entries = useMemo<Entry[]>(() => {
    const term = q.trim().toLowerCase();
    const pages: Entry[] = NAV_ITEMS.map((n) => ({ id: n.href, label: n.label, hint: n.hint, group: n.group, href: n.href, icon: n.icon }));
    const hits = term ? pages.filter((p) => `${p.label} ${p.hint} ${p.group}`.toLowerCase().includes(term)) : pages;
    const direct: Entry[] = /^[a-z]+-[\w-]+$/i.test(q.trim())
      ? [{ id: "open-id", label: `Open incident ${q.trim().toUpperCase()}`, hint: "Go straight to the incident workspace", group: "Jump", href: `/incidents/${encodeURIComponent(q.trim().toUpperCase())}`, icon: "arrow" }]
      : [];
    return [...direct, ...hits];
  }, [q]);

  const go = (e: Entry | undefined) => {
    if (!e) return;
    close();
    router.push(e.href);
  };

  return (
    <>
      <button type="button" className={styles.search} onClick={open} data-testid="command-open">
        <Icon name="search" size={14} />
        <span>Search or jump to…</span>
        <kbd className={styles.kbd}>Ctrl K</kbd>
      </button>
      <dialog ref={dialog} className={styles.palette} aria-label="Command palette" onClick={(e) => e.target === dialog.current && close()} data-testid="command-palette">
        <div className={styles.paletteInput}>
          <Icon name="search" size={16} />
          <input
            ref={input}
            value={q}
            placeholder="Search pages, or type an incident id"
            aria-label="Search"
            onChange={(e) => {
              setQ(e.target.value);
              setSel(0);
            }}
            onKeyDown={(e) => {
              if (e.key === "ArrowDown") {
                e.preventDefault();
                setSel((s) => Math.min(s + 1, entries.length - 1));
              } else if (e.key === "ArrowUp") {
                e.preventDefault();
                setSel((s) => Math.max(s - 1, 0));
              } else if (e.key === "Enter") {
                e.preventDefault();
                go(entries[sel]);
              }
            }}
          />
          <kbd className={styles.kbd}>Esc</kbd>
        </div>
        <ul className={styles.paletteList} role="listbox" aria-label="Results">
          {entries.length === 0 ? <li className={styles.paletteEmpty}>No match.</li> : null}
          {entries.map((e, i) => (
            <li key={e.id} role="option" aria-selected={i === sel}>
              <button type="button" className={i === sel ? styles.paletteOn : undefined} onMouseEnter={() => setSel(i)} onClick={() => go(e)}>
                <span className={styles.paletteIcon}><Icon name={e.icon} size={15} /></span>
                <span className={styles.paletteText}>
                  <strong>{e.label}</strong>
                  <span>{e.hint}</span>
                </span>
                <span className={styles.paletteGroup}>{e.group}</span>
              </button>
            </li>
          ))}
        </ul>
        <footer className={styles.paletteFoot}>
          <span><kbd className={styles.kbd}>↑</kbd><kbd className={styles.kbd}>↓</kbd> move</span>
          <span><kbd className={styles.kbd}>Enter</kbd> open</span>
        </footer>
      </dialog>
    </>
  );
}
