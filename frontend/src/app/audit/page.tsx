import type { Metadata } from "next";
import Link from "next/link";
import { Icon } from "@/components/Icon";
import { ReadFailure } from "@/components/StateMessage";
import { Card, PageHeader, ui } from "@/components/ui/Page";
import { AuditControls } from "@/features/audit/AuditControls";
import styles from "@/features/audit/audit.module.css";
import { getEntityHistory, getHistory } from "@/lib/api/server";
import { dateTimeDhaka } from "@/lib/format";
import type { HistoryItem } from "@/lib/api/types";

export const metadata: Metadata = { title: "Audit trail" };

const OUTCOME: Record<string, string> = { accepted: "tag-green", refused: "tag-red", replayed: "tag-neutral", held: "tag-amber", escalated: "tag-red", info: "tag-neutral" };

function Feed({ items }: { items: HistoryItem[] }) {
  if (!items.length) return <p className={ui.empty}>No decisions recorded for this filter.</p>;
  return (
    <ol className={styles.feed} data-testid="audit-feed">
      {items.map((e) => (
        <li key={`${e.incident_id}-${e.id}`} className={styles.item} data-type={e.type}>
          <span className={styles.when}>
            <span>{dateTimeDhaka(e.at)}</span>
            {e.incident_id ? <Link href={`/incidents/${e.incident_id}`} className="mono">{e.incident_id}</Link> : <span className="mono">config</span>}
          </span>
          <span className={`${styles.who} ${e.actor.kind === "human" ? styles.whoHuman : e.actor.kind === "agent" ? styles.whoAgent : ""}`} aria-hidden="true">
            <Icon name={e.actor.kind === "human" ? "user" : e.actor.kind === "agent" ? "bot" : "dot"} size={14} />
          </span>
          <div style={{ minWidth: 0 }}>
            <div className={styles.head}>
              <strong>{e.actor.name}</strong>
              <span className={styles.type}>{e.type}</span>
              {e.outcome && e.outcome !== "info" ? <span className={`tag ${OUTCOME[e.outcome]}`}>{e.outcome}</span> : null}
              {e.effect_id ? <span className="xs mono muted">{e.effect_id}</span> : null}
            </div>
            <p className={styles.text}>{e.rationale}</p>
          </div>
        </li>
      ))}
    </ol>
  );
}

export default async function AuditPage({ searchParams }: { searchParams: Promise<Record<string, string | string[] | undefined>> }) {
  const sp = await searchParams;
  const entity = typeof sp.entity === "string" ? sp.entity.trim() : "";
  const type = typeof sp.type === "string" ? sp.type : "";
  const actor = typeof sp.actor === "string" ? sp.actor : "";
  const feed = await getHistory({ type, actor });
  const one = entity ? await getEntityHistory(entity) : null;
  return (
    <div className="stack" data-testid="audit-page">
      <PageHeader
        title="Audit trail"
        description="Every decision with its actor, time and reason: attributions, approvals, executions, refusals, replays, closures and configuration changes. History is append-only; nothing is rewritten when state moves on."
        endpoints={["GET /history", "GET /history/{entity_id}"]}
      />
      <AuditControls types={feed.ok ? feed.data.types : []} />
      {one ? (
        one.ok ? (
          <Card title={`History of ${one.data.entity_id}`} subtitle={`${one.data.items.length} events, oldest first`} flush testId="entity-history">
            <Feed items={one.data.items} />
          </Card>
        ) : (
          <ReadFailure result={one} what={`history for ${entity}`} />
        )
      ) : feed.ok ? (
        <Card title="All decisions" subtitle={`${feed.data.items.length} of ${feed.data.total} shown, newest first`} flush>
          <Feed items={feed.data.items} />
        </Card>
      ) : (
        <ReadFailure result={feed} what="audit trail" />
      )}
    </div>
  );
}
