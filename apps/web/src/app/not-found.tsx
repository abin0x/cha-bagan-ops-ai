import { RouteState } from "@/components/RouteState";

export default function NotFound() {
  return <RouteState title="Record not found" description="The requested incident or replay is unavailable at this address." href="/incidents" linkLabel="Open incidents" />;
}
