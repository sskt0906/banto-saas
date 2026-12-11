"""デモ実行と health（FR-08）。"""
from .helpers import approve, client, make_owner


def test_health_without_auth():
    r = client.get("/api/health")
    assert r.status_code == 200 and r.json() == {"status": "ok"}


def test_demo_run_fail_then_pass_and_caught():
    owner = make_owner()
    r = client.post("/api/demo/run", headers=owner["headers"])
    assert r.status_code == 200, r.text
    body = r.json()
    assert "AIではありません" in body["note"]
    assert body["first"]["verdict"] == "FAIL"
    assert body["first"]["status"] == "returned"
    assert body["first"]["caught_yen"] == 5000
    assert body["second"]["verdict"] == "PASS"
    assert body["second"]["status"] == "pending"
    assert body["second"]["version"] == 2
    assert (body["first"]["proposal_group_id"]
            == body["second"]["proposal_group_id"])


def test_demo_run_again_creates_new_group_and_accumulates_caught():
    owner = make_owner()
    first_run = client.post("/api/demo/run", headers=owner["headers"]).json()
    second_run = client.post("/api/demo/run", headers=owner["headers"]).json()
    assert (first_run["second"]["proposal_group_id"]
            != second_run["second"]["proposal_group_id"])
    assert second_run["second"]["verdict"] == "PASS"
    inbox = client.get("/api/inbox", headers=owner["headers"]).json()
    assert len(inbox["invoices"]) == 2
    assert inbox["caught_yen"] == 10000


def test_demo_result_can_be_approved_into_ledger():
    owner = make_owner()
    body = client.post("/api/demo/run", headers=owner["headers"]).json()
    r = approve(owner, body["second"]["id"])
    assert r.status_code == 200 and r.json()["status"] == "issued"
    ledger = client.get("/api/ledger", headers=owner["headers"]).json()
    assert len(ledger["invoices"]) == 1
    assert ledger["caught_yen"] == 5000


def test_demo_run_without_login_is_401():
    assert client.post("/api/demo/run").status_code == 401


def test_demo_agent_listed_without_key_exposure():
    owner = make_owner()
    client.post("/api/demo/run", headers=owner["headers"])
    agents = client.get("/api/agents", headers=owner["headers"]).json()
    demo = [a for a in agents if a["is_demo"]]
    assert len(demo) == 1
    assert "api_key" not in demo[0] and "api_key_hash" not in demo[0]


def test_demo_reuses_same_client_without_accumulating():
    owner = make_owner()
    for _ in range(3):
        r = client.post("/api/demo/run", headers=owner["headers"])
        assert r.status_code == 200 and r.json()["second"]["verdict"] == "PASS"
    clients = client.get("/api/clients", headers=owner["headers"]).json()
    demo_clients = [c for c in clients if c["name"].startswith("デモ取引先")]
    assert len(demo_clients) == 1
