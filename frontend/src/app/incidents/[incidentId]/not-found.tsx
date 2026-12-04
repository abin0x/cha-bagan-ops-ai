import Link from "next/link";

export default function IncidentNotFound() {
  return (
    <div className="callout callout-unknown" role="status" style={{ maxWidth: 640 }} data-testid="incident-missing">
      <strong>Incident not found.</strong>
      <p className="small">
        The API has no incident with this ID in your scope. <Link href="/incidents">Return to the queue</Link>.
      </p>
    </div>
  );
}
