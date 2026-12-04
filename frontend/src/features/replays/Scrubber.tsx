"use client";

import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { Time } from "@/components/ui/Time";
import styles from "./replays.module.css";

/** Steps through a recorded run. Reads only: it changes the URL, never issues commands. */
export function Scrubber({ positions, current }: { positions: { seq: number; at: string; label: string }[]; current: number }) {
  const router = useRouter();
  const pathname = usePathname();
  const params = useSearchParams();
  const max = positions.at(-1)?.seq ?? 0;
  const go = (seq: number) => {
    const next = new URLSearchParams(params.toString());
    next.set("step", String(Math.max(1, Math.min(max, seq))));
    router.replace(`${pathname}?${next.toString()}`, { scroll: false });
  };
  const pos = positions.find((p) => p.seq === current) ?? positions.at(-1);
  return (
    <div className={styles.scrubber} data-testid="scrubber">
      <button type="button" className="btn btn-sm" onClick={() => go(1)} disabled={current <= 1}>Start</button>
      <button type="button" className="btn btn-sm" onClick={() => go(current - 1)} disabled={current <= 1}>← Previous event</button>
      <label htmlFor="scrub" className="visually-hidden">Playback position</label>
      <input id="scrub" type="range" min={1} max={max} value={current} onChange={(e) => go(Number(e.target.value))} aria-valuetext={`Event ${current} of ${max}: ${pos?.label ?? ""}`} />
      <button type="button" className="btn btn-sm" onClick={() => go(current + 1)} disabled={current >= max}>Next event →</button>
      <button type="button" className="btn btn-sm" onClick={() => go(max)} disabled={current >= max}>End</button>
      <span className="small" aria-live="polite">
        Event <strong>{current}</strong> of {max} · <code>{pos?.label}</code> · {pos ? <Time iso={pos.at} tz /> : null}
      </span>
    </div>
  );
}
