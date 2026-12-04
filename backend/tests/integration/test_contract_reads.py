"""Read paths of the suggested API. No database is needed."""


def first(client):
    return client.get("/api/datasets").json()["datasets"][0]


def test_services_lists_the_directory(client):
    body = client.get("/services", {"dataset": first(client)}).json()
    assert len(body["services"]) == 8
    assert sum(1 for s in body["services"] if s["edge_path"]) == 5
    assert body["edge_path"] and body["declared_emergency_pattern"]


def test_revisions_carry_author_message_and_times(client):
    body = client.get("/revisions", {"dataset": first(client)}).json()
    assert body["total"] == len(body["revisions"]) > 0
    times = [r["committed_at"] for r in body["revisions"]]
    assert all(times)
    for revision in body["revisions"]:
        assert revision["author"] and revision["message"] and revision["commit_sha"]
        assert "/" in revision["object"]


def test_revisions_filter_by_object(client):
    dataset = first(client)
    everything = client.get("/revisions", {"dataset": dataset}).json()["revisions"]
    target = everything[0]["object"]
    some = client.get("/revisions", {"dataset": dataset, "object": target}).json()["revisions"]
    assert some and all(r["object"] == target for r in some)
    assert client.get("/revisions", {"dataset": dataset, "object": "Nothing/none"}).json()["total"] == 0


def test_missing_dataset_is_a_400_naming_the_field(client):
    for path in ("/services", "/revisions"):
        response = client.get(path)
        assert response.status_code == 400
        assert response.json() == {**response.json(), "error": "invalid-field", "field": "dataset"}


def test_unknown_dataset_is_a_404(client):
    for path in ("/services", "/revisions"):
        response = client.get(path, {"dataset": "original/no-such"})
        assert response.status_code == 404
        assert response.json()["error"] == "not-found"


def test_slo_returns_the_policy_and_the_page_threshold(client):
    body = client.get("/slo").json()
    assert body["objective"] == 0.999
    assert [t["action"] for t in body["ladder"]] == ["page", "ticket", "ticket", "ticket"]
    assert body["page_threshold"] == 14.4
    assert {r["id"] for r in body["exclusions"]} == {"canary-route", "mesh-local-rate-limit", "retried-attempt"}
    assert body["evaluation"] is None


def test_slo_with_a_dataset_includes_the_evaluation(client):
    dataset = first(client)
    body = client.get("/slo", {"dataset": dataset, "objective": "0.99"}).json()
    assert body["objective"] == 0.99
    assert body["evaluation"]["dataset_id"] == dataset
    assert body["evaluation"]["ladder"]["alert"]["route"] in ("page", "ticket", "none")


def test_slo_rejects_a_bad_objective_naming_the_field(client):
    response = client.get("/slo", {"objective": "99.9"})
    assert response.status_code == 400
    assert response.json()["field"] == "objective"


def test_observations_counts_add_up_to_the_rows(client):
    body = client.get("/observations", {"dataset": first(client)}).json()
    assert sum(group["n"] for group in body["requests"]) == body["request_rows"] > 0
    assert body["metrics"] and body["logs"] and body["spans"]
    assert all("message" in line for line in body["logs"])


def test_observations_needs_a_known_dataset(client):
    assert client.get("/observations").status_code == 400
    assert client.get("/observations", {"dataset": "x/y"}).status_code == 404
