export type SearchParams = Promise<Record<string, string | string[] | undefined>>;

export function single(query: Awaited<SearchParams>, name: string) {
  const value = query[name];
  return typeof value === "string" ? value : undefined;
}

export function sourceMode(query: Awaited<SearchParams>) {
  return single(query, "mode") === "fixture" ? "fixture" : "live";
}
