"""エージェント登録・一覧・失効と、APIキーの検査。"""
import pytest
from sqlalchemy import select

from app.models import Agent, SessionLocal

from .helpers import (client, make_agent, make_owner, setup, submit, submit_ok)


def test_create_agent_returns_plain_key_once():
    owner = make_owner()
    r = client.post("/api/agents", json={"name": "実エージェント"},
                    headers=owner["headers"])
    assert r.status_code == 201
    assert r.json()["name"] == "実エージェント"
    assert "." in r.json()["api_key"]  # key_id と秘密部の形


def test_list_agents_never_exposes_plain_key_or_hash():
    owner, _cid, agent = setup()
    db = SessionLocal()
    stored = db.scalar(select(Agent).where(Agent.id == agent["id"]))
    stored_hash = stored.api_key_hash
    db.close()
    r = client.get("/api/agents", headers=owner["headers"])
    assert r.status_code == 200
    assert agent["api_key"] not in r.text
    assert agent["api_key"].split(".", 1)[1] not in r.text  # 秘密部
    assert stored_hash not in r.text
    row = r.json()[0]
    assert "api_key" not in row and "api_key_hash" not in row
    assert row["revoked"] is False and row["is_demo"] is False


def test_list_agents_shows_only_own():
    owner = make_owner()
    make_agent(owner, name="自分のエージェント")
    other = make_owner()
    make_agent(other, name="他人のエージェント")
    names = [a["name"] for a in
             client.get("/api/agents", headers=owner["headers"]).json()]
    assert names == ["自分のエージェント"]


def test_revoke_agent_marks_revoked_and_blocks_key():
    owner, cid, agent = setup()
    assert submit_ok(agent, cid, "before-revoke")["verdict"] == "PASS"
    r = client.post(f"/api/agents/{agent['id']}/revoke", headers=owner["headers"])
    assert r.status_code == 200 and r.json()["revoked"] is True
    listed = client.get("/api/agents", headers=owner["headers"]).json()
    assert listed[0]["revoked"] is True
    assert submit(agent, cid, "after-revoke").status_code == 401


def test_revoke_other_users_agent_is_404():
    owner, _cid, agent = setup()
    other = make_owner()
    r = client.post(f"/api/agents/{agent['id']}/revoke", headers=other["headers"])
    assert r.status_code == 404
    # 失効されていないこと
    assert submit_ok(agent, _cid, "still-alive")["verdict"] == "PASS"


def test_revoke_nonexistent_agent_is_404():
    owner = make_owner()
    r = client.post("/api/agents/999999999/revoke", headers=owner["headers"])
    assert r.status_code == 404


@pytest.mark.parametrize("key", ["", "garbage", "key_abc", ".secret",
                                 "key_000000000000.wrong-secret"])
def test_malformed_or_unknown_api_key_is_401(key):
    _owner, cid, _agent = setup()
    r = client.post("/api/agent/invoices", json={
        "client_id": cid,
        "lines": [{"item_code": "WORK", "quantity": "10",
                   "unit_price_yen": 5000, "tax_rate": 10}],
        "claimed_total_yen": 55000, "period_start": "2026-12-01",
        "period_end": "2026-12-31", "due_date": "2027-01-31",
        "idempotency_key": "bad-key"},
        headers={"X-API-Key": key} if key else {})
    assert r.status_code == 401


def test_api_key_with_wrong_secret_is_401():
    _owner, cid, agent = setup()
    key_id = agent["api_key"].split(".", 1)[0]
    forged = {"id": agent["id"], "api_key": f"{key_id}.wrong-secret",
              "headers": {"X-API-Key": f"{key_id}.wrong-secret"}}
    assert submit(forged, cid, "wrong-secret").status_code == 401


def test_agent_key_cannot_use_owner_apis():
    owner, cid, agent = setup()
    inv = submit_ok(agent, cid, "agent-scope")
    key_headers = agent["headers"]
    assert client.get("/api/inbox", headers=key_headers).status_code == 401
    assert client.get("/api/ledger", headers=key_headers).status_code == 401
    assert client.get("/api/clients", headers=key_headers).status_code == 401
    assert client.get("/api/agents", headers=key_headers).status_code == 401
    assert client.get("/api/me", headers=key_headers).status_code == 401
    assert client.get("/api/audit-logs", headers=key_headers).status_code == 401
    assert client.post(f"/api/invoices/{inv['id']}/approve", json={},
                       headers=key_headers).status_code == 401
    assert client.post("/api/demo/run", headers=key_headers).status_code == 401
    assert client.post("/api/settings/approval-limit",
                       json={"approval_limit_yen": 1},
                       headers=key_headers).status_code == 401
    assert client.post("/api/agents", json={"name": "勝手な登録"},
                       headers=key_headers).status_code == 401
    # APIキーをBearerトークンとして使っても持主にはなれない
    bearer = {"Authorization": f"Bearer {agent['api_key']}"}
    assert client.get("/api/inbox", headers=bearer).status_code == 401
    assert client.post(f"/api/invoices/{inv['id']}/approve", json={},
                       headers=bearer).status_code == 401


def test_owner_token_cannot_use_agent_apis():
    owner, cid, _agent = setup()
    r = client.post("/api/agent/invoices", json={
        "client_id": cid,
        "lines": [{"item_code": "WORK", "quantity": "10",
                   "unit_price_yen": 5000, "tax_rate": 10}],
        "claimed_total_yen": 55000, "period_start": "2026-12-01",
        "period_end": "2026-12-31", "due_date": "2027-01-31",
        "idempotency_key": "owner-as-agent"}, headers=owner["headers"])
    assert r.status_code == 401
    assert client.get("/api/agent/tasks",
                      headers=owner["headers"]).status_code == 401
