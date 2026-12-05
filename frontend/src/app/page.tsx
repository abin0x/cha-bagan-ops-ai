import { redirect } from "next/navigation";
import { getSession } from "@/lib/api/server";
import { djangoMode, getDjangoOperator } from "@/lib/django/server";

/**
 * Land on the overview. On the Django backend the overview needs a named operator, so a signed-out
 * visitor lands on the investigation, which the backend serves to anyone. Without a console session
 * API at all (backend-only, not Django mode), land on the investigation as well.
 */
export default async function Home() {
  if (djangoMode()) {
    const operator = await getDjangoOperator();
    redirect(operator.signedIn ? "/overview" : "/diagnosis");
  }
  const session = await getSession();
  redirect(!session.ok && session.kind === "not-served" ? "/diagnosis" : "/overview");
}
