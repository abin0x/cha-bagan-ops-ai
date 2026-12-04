"use client";

import { useState } from "react";
import { Icon, type IconName } from "@/components/ui/Icon";
import styles from "./shell.module.css";

export type ThemePref = "light" | "dark" | "system";
const OPTIONS: { id: ThemePref; label: string; icon: IconName }[] = [
  { id: "light", label: "Light", icon: "sun" },
  { id: "dark", label: "Dark", icon: "moon" },
  { id: "system", label: "System", icon: "monitor" },
];

function applyTheme(p: ThemePref) {
  document.cookie = `cb_theme=${p}; Path=/; Max-Age=31536000; SameSite=Lax`;
  const root = document.documentElement;
  if (p === "system") root.removeAttribute("data-theme");
  else root.setAttribute("data-theme", p);
}

/** Theme preference lives in a cookie so the server renders the right theme on first paint (no flash). */
export function ThemeToggle({ initial }: { initial: ThemePref }) {
  const [pref, setPref] = useState<ThemePref>(initial);
  const choose = (p: ThemePref) => {
    setPref(p);
    applyTheme(p);
  };
  return (
    <div className={styles.theme} role="group" aria-label="Colour theme">
      {OPTIONS.map((o) => (
        <button key={o.id} type="button" aria-pressed={pref === o.id} title={`${o.label} theme`} onClick={() => choose(o.id)} data-testid={`theme-${o.id}`}>
          <Icon name={o.icon} size={14} />
          <span className="visually-hidden">{o.label}</span>
        </button>
      ))}
    </div>
  );
}
