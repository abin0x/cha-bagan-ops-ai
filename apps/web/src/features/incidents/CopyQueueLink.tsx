'use client';

import { Link2 } from 'lucide-react';
import { useState } from 'react';
import styles from './IncidentQueue.module.css';

export function CopyQueueLink() {
  const [copied, setCopied] = useState('');

  async function copy() {
    try {
      await navigator.clipboard.writeText(window.location.href);
      setCopied('Link copied');
    } catch {
      setCopied('Copy the address from your browser');
    }
  }

  return <>
    <button className={styles.button} type="button" onClick={copy}><Link2 size={14} aria-hidden="true" />Copy link</button>
    {copied && <span className={styles.small} role="status">{copied}</span>}
  </>;
}
