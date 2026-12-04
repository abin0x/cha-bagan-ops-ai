import Link from "next/link";

export default function NotFound() {
  return (
    <div className="callout callout-unknown" role="status" style={{ maxWidth: 640 }}>
      <strong>Page not found.</strong>
      <p className="small">
        <Link href="/incidents">Return to the incident queue</Link>.
      </p>
    </div>
  );
}
