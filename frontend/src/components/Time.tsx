import { dateTimeDhaka, timeDhaka, TZ_LABEL } from "@/lib/format";

/** Renders a UTC timestamp in Dhaka time; the UTC value is in the title and dateTime. */
export function Time({ iso, withDate = false, seconds = true, tz = false }: { iso: string | null | undefined; withDate?: boolean; seconds?: boolean; tz?: boolean }) {
  if (!iso) return <span className="unknown">unknown</span>;
  const text = withDate ? dateTimeDhaka(iso, seconds) : timeDhaka(iso, seconds);
  return (
    <time dateTime={iso} title={`${iso} (UTC)`} className="num">
      {text}
      {tz ? ` ${TZ_LABEL}` : ""}
    </time>
  );
}
