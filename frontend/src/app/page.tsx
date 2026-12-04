import { redirect } from "next/navigation";
import { getSession } from "@/lib/api/server";

/** Land on the overview; while the backend serves no session, land on the SLO page it does serve. */
export default async function Home() {
  const session = await getSession();
  redirect(!session.ok && session.kind === "not-served" ? "/slo" : "/overview");
}
