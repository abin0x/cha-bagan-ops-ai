"use client";

import { useRouter } from "next/navigation";
import { useEffect } from "react";

/** Bounded read-only refresh of a server-rendered view while the tab is visible. */
export function AutoRefresh({ everyMs = 10000 }: { everyMs?: number }) {
  const router = useRouter();
  useEffect(() => {
    let t: ReturnType<typeof setInterval> | null = null;
    const start = () => {
      if (!t && document.visibilityState === "visible") t = setInterval(() => router.refresh(), everyMs);
    };
    const stop = () => {
      if (t) clearInterval(t);
      t = null;
    };
    const onVis = () => (document.visibilityState === "visible" ? (router.refresh(), start()) : stop());
    start();
    document.addEventListener("visibilitychange", onVis);
    return () => {
      stop();
      document.removeEventListener("visibilitychange", onVis);
    };
  }, [router, everyMs]);
  return null;
}
