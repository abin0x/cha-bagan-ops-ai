import { RouteState } from "@/components/RouteState";

export default function Loading() {
  return <RouteState title="Loading workspace" description="Reading the selected projection." loading />;
}
