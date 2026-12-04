"use client";

import { useId } from "react";
import { useRouter } from "next/navigation";
import { X } from "lucide-react";
import { Modal } from "@/components/Modal";
import { dhakaTime, type ReplayRecord } from "./model";
import styles from "./Replays.module.css";

export function InspectionDialog({ record, returnTo, triggerKey = record.id }: {
  record: ReplayRecord;
  returnTo: string;
  triggerKey?: string;
}) {
  const labelId = useId();
  const router = useRouter();

  const dismiss = () => router.replace(returnTo, { scroll: false });

  return (
    <Modal className={styles.drawer} labelledBy={labelId} onDismiss={dismiss} returnFocusKey={triggerKey}>
      <div className={styles.drawerBody}>
        <header className={styles.drawerHeader}>
          <div>
            <span className={styles.subtleLabel}>Source record</span>
            <h2 id={labelId}>{record.type}</h2>
          </div>
          <button type="button" className={styles.iconButton} aria-label="Close source record" onClick={dismiss}>
            <X size={19} />
          </button>
        </header>
        {record.untrusted && <p className={styles.notice} data-tone="amber">Untrusted source text</p>}
        <dl className={styles.drawerMeta}>
          <div><dt>Evidence ID</dt><dd className={styles.mono}>{record.id}</dd></div>
          <div><dt>Service</dt><dd>{record.service}</dd></div>
          <div><dt>Reporter</dt><dd>{record.reporter}</dd></div>
          <div><dt>Window start</dt><dd>{dhakaTime(record.from)}</dd></div>
          <div><dt>Window end</dt><dd>{dhakaTime(record.until)}</dd></div>
        </dl>
        <section>
          <h3>Stored query</h3>
          <pre className={styles.codeBlock}>{record.query}</pre>
        </section>
        <section>
          <h3>Observed result</h3>
          <p className={styles.recordText}>{record.result}</p>
        </section>
        <section>
          <h3>Coverage and gaps</h3>
          <p className={styles.recordText}>{record.gaps}</p>
        </section>
        {record.sourceUrl?.startsWith("https://") && <a className={styles.textLink} href={record.sourceUrl}>Open original source</a>}
      </div>
    </Modal>
  );
}
