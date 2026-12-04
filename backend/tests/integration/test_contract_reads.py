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
