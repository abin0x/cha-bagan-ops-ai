"""Blind replay of candidate rankings. Label files are read only by this offline program."""
import argparse
import json
import math
from pathlib import Path


def load_records(path):
    with Path(path).open(encoding="utf-8-sig") as stream:
        return [json.loads(line) for line in stream if line.strip()]


def index(records):
    result = {}
    for item in records:
        key = item["lookup_id"]
        if key in result:
            raise ValueError(f"duplicate lookup_id {key}")
        result[key] = item
    return result


def choose(ranks, arm, cutoff):
    scored = []
    for key, item in ranks.items():
        text = item.get("text")
        vector = item.get("vector")
        semantic = vector is not None and cutoff is not None and item["similarity"] >= cutoff
        if arm == "hybrid" and (text or semantic):
            score = (1 / (60 + text) if text else 0) + (1 / (60 + vector) if vector else 0)
        elif arm == "vector" and semantic:
            score = -vector
        elif arm in ("exact", "text") and item.get(arm):
            score = -item[arm]
        else:
            continue
        scored.append((-score, key))
    return [key for _, key in sorted(scored)[:3]]


def score(examples, arm, cutoff):
    relevant = recovered = false_positives = negatives = vector_only_hits = positives = returned = 0
    for ranks, gold in examples:
        picked = choose(ranks, arm, cutoff)
        returned += len(picked)
        if gold:
            positives += 1
            relevant += len(gold)
            hits = set(picked) & gold
            recovered += len(hits)
            vector_only_hits += sum("text" not in ranks[key] and "vector" in ranks[key] for key in hits)
        else:
            negatives += 1
            false_positives += bool(picked)
    return {"positive_queries": positives, "relevant_versions": relevant, "retrieved_relevant_at_3": recovered,
            "recall_at_3": recovered / relevant if relevant else None, "no_match_queries": negatives,
            "false_suggestions": false_positives,
            "false_suggestion_rate": false_positives / negatives if negatives else None,
            "returned_versions": returned, "precision_among_returned": recovered / returned if returned else None,
            "vector_only_hits": vector_only_hits}


def evaluate(rank_records, labels):
    by_id = index(rank_records)
    labels_by_id = index(labels)
    families = {"development": set(), "heldout": set()}
    snapshots = {split: set() for split in families}
    examples = {split: [] for split in families}
    group_rows = {}
    banks = set()
    profiles = set()
    for key, label in labels_by_id.items():
        split, family = label["split"], label["family"]
        if split not in families or not isinstance(family, str) or not family:
            raise ValueError("each independent label needs a split and case family")
        if key not in by_id:
            raise ValueError(f"no captured ranking for {key}")
        row = by_id[key]
        if not row.get("bank_digest") or row.get("mode") != "hybrid":
            raise ValueError("all four arms require hybrid captures from a frozen lesson bank")
        if row.get("ranker") != "fts-cosine-rrf60-v2" or not row.get("profile"):
            raise ValueError("use captures from the current ranker with an identified encoder")
        if not row.get("snapshot_digest"):
            raise ValueError("capture must identify the original evidence snapshot")
        snapshots[split].add(row["snapshot_digest"])
        profiles.add(row["profile"])
        if family in row["source_families"]:
            raise ValueError(f"evaluation family {family} is present in lesson sources")
        gold = label["relevant"]
        if not isinstance(gold, list) or any(not isinstance(item, str) or not item for item in gold):
            raise ValueError("relevant must contain lesson-version IDs, or be [] for a no-match")
        gold = {item.removeprefix("lesson:") for item in gold}
        if any(("vector" in rank and not math.isfinite(rank["similarity"])) for rank in row["ranks"].values()):
            raise ValueError("non-finite cosine similarity")
        banks.add(row["bank_digest"])
        families[split].add(family)
        sample = row["ranks"], gold
        examples[split].append(sample)
        group_rows.setdefault((split, family), []).append(sample)
    if len(banks) != 1 or len(profiles) != 1 or families["development"] & families["heldout"]:
        raise ValueError("use one frozen bank and disjoint development and held-out families")
    if snapshots["development"] & snapshots["heldout"]:
        raise ValueError("the same incident evidence snapshot occurs in both splits")
    for split, group in examples.items():
        if not any(gold for _, gold in group) or not any(not gold for _, gold in group):
            raise ValueError(f"{split} needs independently labelled positive and no-match queries")

    dev = examples["development"]
    thresholds = {max(-1., min(1., rank["similarity"])) for ranks, _ in dev for rank in ranks.values() if "vector" in rank}
    qualified = []
    for threshold in thresholds:
        metrics = score(dev, "hybrid", threshold)
        if metrics["false_suggestions"] == 0 and metrics["vector_only_hits"] > 0:
            qualified.append((metrics["recall_at_3"], threshold))
    threshold = max(qualified)[1] if qualified else None
    def all_arms(rows):
        return {arm: score(rows, arm, threshold) for arm in ("exact", "text", "vector", "hybrid")}
    return {"bank_digest": next(iter(banks)), "ranker": "fts-cosine-rrf60-v2", "profile": next(iter(profiles)),
            "cosine_threshold": threshold,
            "vector_only_guidance_enabled": threshold is not None,
            "development": all_arms(dev), "heldout": all_arms(examples["heldout"]),
            "families": {split: {family: all_arms(group_rows[split, family]) for family in sorted(names)}
                         for split, names in families.items()}}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ranks", type=Path, required=True)
    parser.add_argument("--labels", type=Path, required=True)
    args = parser.parse_args()
    print(json.dumps(evaluate(load_records(args.ranks), load_records(args.labels)), indent=2))


if __name__ == "__main__":
    main()
