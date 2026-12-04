import { redirect } from "next/navigation";

export default async function Home({ searchParams }: { searchParams: Promise<{ mode?: string }> }) {
  const { mode } = await searchParams;
  redirect(mode === "fixture" ? "/incidents?mode=fixture" : "/incidents");
}
