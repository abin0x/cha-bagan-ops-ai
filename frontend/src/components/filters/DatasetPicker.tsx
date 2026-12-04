import { ui } from "@/components/ui/Page";
import { getBackendDatasets } from "@/lib/api/server";

export type DatasetChoice = { ids: string[]; dataset: string; listed: boolean };

/**
 * Resolves the dataset a page shows. The id in the URL is used as given: an
 * unknown id is sent to the backend and its 404 is shown, never swapped for a
 * valid one. Without an id the first listed dataset is shown.
 */
export async function chooseDataset(sp: Record<string, string | string[] | undefined>): Promise<DatasetChoice> {
  const list = await getBackendDatasets();
  const ids = list.ok ? list.data.datasets : [];
  const wanted = typeof sp.dataset === "string" ? sp.dataset.trim() : "";
  const dataset = wanted || ids[0] || "";
  return { ids, dataset, listed: list.ok };
}

/** A GET form: works without JavaScript; other query values ride along as hidden fields. */
export function DatasetPicker({ action, choice, keep = {}, children }: { action: string; choice: DatasetChoice; keep?: Record<string, string | undefined>; children?: React.ReactNode }) {
  const groups = new Map<string, string[]>();
  for (const id of choice.ids) {
    const set = id.split("/")[0] ?? id;
    groups.set(set, [...(groups.get(set) ?? []), id]);
  }
  const known = choice.ids.includes(choice.dataset);
  return (
    <form className={ui.toolbar} method="get" action={action} aria-label="Dataset" data-testid="dataset-picker">
      <label>
        Dataset
        <select className="select" name="dataset" defaultValue={choice.dataset} data-testid="dataset-select">
          {!known && choice.dataset ? <option value={choice.dataset}>{choice.dataset} (not listed)</option> : null}
          {[...groups.entries()].map(([set, ids]) => (
            <optgroup key={set} label={set}>
              {ids.map((id) => (
                <option key={id} value={id}>
                  {id}
                </option>
              ))}
            </optgroup>
          ))}
        </select>
      </label>
      {Object.entries(keep).map(([k, v]) => (v ? <input key={k} type="hidden" name={k} value={v} /> : null))}
      {children}
      <button type="submit" className="btn" data-testid="dataset-apply">
        Show
      </button>
    </form>
  );
}
