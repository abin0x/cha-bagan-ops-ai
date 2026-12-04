import Link from "next/link";
import styles from "@/components/feedback/feedback.module.css";

export default function NotFound() {
  return (
    <main className={styles.center}>
      <div className={styles.card} role="status">
        <span className={styles.code}>404</span>
        <h1>Page not found</h1>
        <p>The page you asked for does not exist, or the link is out of date.</p>
        <div className={styles.actions}>
          <Link href="/overview" className="btn btn-primary">Go to overview</Link>
          <Link href="/incidents" className="btn">Incident queue</Link>
        </div>
      </div>
    </main>
  );
}
