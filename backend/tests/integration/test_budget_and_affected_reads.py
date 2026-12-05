"""R1 and R3 through the read routes: the remaining error budget and the affected set.
No database is needed."""

A = "corrected/scenario-A"


def test_slo_evaluation_carries_the_remaining_budget_and_the_affected_set(client):
    body = client.get("/slo", {"dataset": A}).json()
    assert body["opening_budget_spent"] == 0
    evaluation = body["evaluation"]
    budget = evaluation["error_budget"]
    assert budget["status"] == "ok"
    assert budget["window"] == "30d"
    assert budget["observed"] == "5m"
    assert 0 < budget["spent"] < 1
    assert budget["remaining"] == round(1 - budget["spent"], 6)
    assert budget["time_left_text"].startswith("runs out in about ")
    affected = evaluation["affected"]
    assert affected["affected_services"] == ["payments-api"]
    assert sum(r["requests"] for r in affected["routes"]) == evaluation["indicator"]["valid"]


def test_a_lower_objective_leaves_more_budget_on_the_same_data(client):
    strict = client.get("/slo", {"dataset": A}).json()["evaluation"]["error_budget"]
    loose = client.get("/slo", {"dataset": A, "objective": "0.99"}).json()["evaluation"]["error_budget"]
    assert loose["remaining"] > strict["remaining"]
    assert loose["allowed_failures"] == strict["allowed_failures"] * 10


def test_an_objective_of_one_reports_no_budget_instead_of_dividing_by_zero(client):
    budget = client.get("/slo", {"dataset": A, "objective": "1"}).json()["evaluation"]["error_budget"]
    assert budget["status"] == "no_budget"
    assert budget["remaining"] is None
    assert "undefined" in budget["remaining_text"]


def test_the_diagnosis_shows_the_affected_set_and_the_budget(client):
    body = client.get(f"/api/datasets/{A}/diagnosis").json()
    assert body["severity"]["level"] == "SEV-1"
    assert any("threshold" in reason for reason in body["severity"]["reasons"])
    assert body["error_budget"]["remaining_text"].endswith("%")
    routes = body["affected"]["affected_routes"]
    assert routes and all(r["service"] == "payments-api" for r in routes)


def test_a_canary_failure_leaves_the_affected_set_empty(client):
    affected = client.get("/api/datasets/corrected/scenario-B/diagnosis").json()["affected"]
    assert affected["affected_routes"] == []
    assert all(r["excluded_errors"] > 0 for r in affected["routes"])


def test_the_indicator_page_shows_the_budget_left_and_the_affected_routes(client):
    page = client.get("/", {"dataset": A}).content.decode()
    assert 'data-testid="error-budget"' in page
    assert "error budget left" in page
    assert 'data-testid="affected-routes"' in page
    assert "/v1/payments/charge" in page
