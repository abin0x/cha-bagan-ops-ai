"use client";

import { useEffect, useTransition } from "react";
import { useRouter } from "next/navigation";
import { RefreshCw } from "lucide-react";
import styles from "./PlatformHealth.module.css";

export function ConnectionRefresh() {
  const router = useRouter();
  const [pending, startTransition] = useTransition();

  useEffect(() => {
    const refresh = () => router.refresh();
    window.addEventListener("online", refresh);
    return () => window.removeEventListener("online", refresh);
  }, [router]);

  return (
    <button type="button" className={styles.refreshButton} disabled={pending} onClick={() => startTransition(() => router.refresh())}>
      <RefreshCw size={16} aria-hidden="true" /> {pending ? "Refreshing…" : "Refresh checks"}
    </button>
  );
}
