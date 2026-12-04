"use client";

import { Icon } from "@/components/ui/Icon";
import styles from "@/components/feedback/feedback.module.css";

export default function RouteError({ error, reset }: { error: Error & { digest?: string }; reset: () => void }) {
  return (
    <div className={styles.inline}>
      <div className={styles.card} role="alert">
        <span className={`${styles.icon} ${styles.iconRed}`}><Icon name="alert" size={22} /></span>
        <h1>This view failed to render</h1>
        <p>Nothing was sent: no command leaves the console when a page fails. Try again, or open another page from the sidebar.</p>
        {error.digest ? <span className={styles.ref}>ref {error.digest}</span> : null}
        <div className={styles.actions}>
          <button type="button" className="btn btn-primary" onClick={reset}>
            <Icon name="refresh" size={14} /> Try again
          </button>
        </div>
      </div>
    </div>
  );
}
