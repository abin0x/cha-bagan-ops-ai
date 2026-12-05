import pytest

from tools.evaluate_retrieval import evaluate


def fixture():
    ranks, labels = [], []
    for split, family, strength in (("development", "pool", .93), ("heldout", "queue", .91)):
        for suffix, relevant, semantic in (("yes", ["b"], strength), ("no", [], .31)):
            key = family + suffix
            ranks.append({"lookup_id": key, "mode": "hybrid", "bank_digest": "frozen", "source_families": ["earlier"],
                          "ranker": "fts-cosine-rrf60-v2", "profile": "test-encoder",
                          "snapshot_digest": "original-evidence-" + key,
                          "ranks": {"a": {"exact": 1}, "b": {"vector": 1, "similarity": semantic}}})
            labels.append({"lookup_id": key, "split": split, "family": family, "relevant": relevant})
    return ranks, labels


def test_dev_cutoff_is_frozen_before_heldout_scoring():
    ranks, labels = fixture()
    first = evaluate(ranks, labels)
    assert first["cosine_threshold"] == .93
    assert first["development"]["hybrid"]["recall_at_3"] == 1
    assert first["heldout"]["hybrid"]["recall_at_3"] == 0
    ranks[2]["ranks"]["b"]["similarity"] = .99
    second = evaluate(ranks, labels)
    assert second["cosine_threshold"] == .93
    assert second["heldout"]["hybrid"]["recall_at_3"] == 1
    assert second["heldout"]["exact"]["false_suggestions"] == 1


def test_no_qualifying_cutoff_disables_vector_only_guidance():
    ranks, labels = fixture()
    ranks[1]["ranks"]["b"]["similarity"] = .99
    report = evaluate(ranks, labels)
    assert report["cosine_threshold"] is None
    assert not report["vector_only_guidance_enabled"]


@pytest.mark.parametrize("error", ["overlap", "source", "bank", "snapshot", "missing", "unmetered"])
def test_blind_score_rejects_contamination_and_unscorable_inputs(error):
    ranks, labels = fixture()
    if error == "overlap":
        labels[-1]["family"] = "pool"
    elif error == "source":
        ranks[0]["source_families"] = ["pool"]
    elif error == "bank":
        ranks[0]["bank_digest"] = "changed"
    elif error == "snapshot":
        ranks[0]["snapshot_digest"] = ranks[-1]["snapshot_digest"]
    elif error == "missing":
        ranks.pop()
    else:
        ranks[0]["mode"] = "text_only"
    with pytest.raises(ValueError):
        evaluate(ranks, labels)
