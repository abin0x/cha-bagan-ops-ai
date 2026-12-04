import { AlertCircle, LoaderCircle } from "lucide-react";
import Link from "next/link";
import styles from "./RouteState.module.css";

export function RouteState({ title, description, href, linkLabel, loading = false }: {
  title: string;
  description: string;
  href?: string;
  linkLabel?: string;
  loading?: boolean;
}) {
  const Icon = loading ? LoaderCircle : AlertCircle;
  return (
    <section className={styles.panel} aria-live="polite" aria-busy={loading || undefined}>
      <span className={styles.icon}><Icon size={21} aria-hidden="true" /></span>
      <h1>{title}</h1>
      <p>{description}</p>
      {href && linkLabel && <Link href={href} prefetch={false}>{linkLabel}</Link>}
    </section>
  );
}

export function ReadUnavailable({ label, status, message, fixtureHref }: { label: string; status: number; message: string; fixtureHref?: string }) {
  const title = status === 401 ? "Operator session required" : status === 403 ? "Insufficient permission" : `${label} unavailable`;
  return <RouteState title={title} description={message} href={fixtureHref} linkLabel="Open fixture demo" />;
}
