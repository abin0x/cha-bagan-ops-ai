import Link from "next/link";
import { EmptyState } from "@/components/feedback/StateMessage";
import { Time } from "@/components/ui/Time";
import type { DjangoIncidentList } from "@/lib/django/types";
import { StatusTag } from "./StepBar";
import styles from "./django.module.css";

/** GET /incidents as the backend returns it, newest first; nothing is derived here. */
export function IncidentList({ list }: { list: DjangoIncidentList }) {
  if (!list.items.length) return <EmptyState title="No incidents yet" testId="dj-empty">An SRE starts one from a dataset.</EmptyState>;
  return (
    <>
      <p className="small muted" data-testid="dj-total">{list.total} incident{list.total === 1 ? "" : "s"}</p>
      <ul className={styles.list} data-testid="dj-incidents">
        {list.items.map((i) => (
          <li key={i.id} className={styles.item} data-testid="dj-incident">
            <div className={styles.itemMain}>
              <Link href={`/incidents/${i.id}`} className={styles.itemLink} data-testid="dj-incident-link">
                {i.merchant_readonly ? i.investigation_scope.merchant : i.dataset_id}
              </Link>
              {i.merchant_readonly ? <span className="tag tag-neutral">Read-only</span> : <StatusTag status={i.status} />}
              {!i.merchant_readonly && i.priority ? <span className={`tag ${i.priority === "P1" ? "tag-solid-red" : "tag-amber"}`} data-testid="dj-priority">{i.priority}</span> : null}
            </div>
            <span className={styles.mono} title={i.id}>{i.id.slice(0, 8)}</span>
            <div className={styles.itemMeta}>
              <span>Scope <b data-testid="dj-scope">{i.scope}</b></span>
              <span>Phase <b data-testid="dj-list-phase">{i.merchant_readonly ? i.state : i.phase}</b></span>
              <span>Failed <b className="num">{i.impact.failed}</b> of <b className="num">{i.impact.eligible}</b></span>
              <span>Cutoff <Time iso={i.cutoff} withDate /></span>
            </div>
          </li>
        ))}
      </ul>
    </>
  );
}
