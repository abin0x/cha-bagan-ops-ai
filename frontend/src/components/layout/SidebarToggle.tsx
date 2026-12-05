"use client";

import { useState } from "react";
import { Icon } from "@/components/ui/Icon";
import styles from "./shell.module.css";

/** Collapses the sidebar to icons. The choice lives in a cookie so the server renders it on first paint. */
export function SidebarToggle({ initial }: { initial: boolean }) {
  const [collapsed, setCollapsed] = useState(initial);
  const flip = () => {
    const next = !collapsed;
    setCollapsed(next);
    document.cookie = `cb_sidebar=${next ? "collapsed" : "open"}; Path=/; Max-Age=31536000; SameSite=Lax`;
    document.querySelector("[data-sidebar]")?.setAttribute("data-sidebar", next ? "collapsed" : "open");
  };
  return (
    <button
      type="button"
      className={styles.collapse}
      onClick={flip}
      aria-pressed={collapsed}
      aria-label={collapsed ? "Expand sidebar" : "Collapse sidebar"}
      title={collapsed ? "Expand sidebar" : "Collapse sidebar"}
      data-testid="sidebar-toggle"
    >
      <Icon name={collapsed ? "chevronRight" : "chevronLeft"} size={12} />
    </button>
  );
}
