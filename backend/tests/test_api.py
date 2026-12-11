import os
import tempfile

os.environ["DATABASE_URL"] = f"sqlite:///{tempfile.mkdtemp()}/test.db"
os.environ["BANTO_SECRET"] = "test-secret"

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.models import SessionLocal, User, init_db
from app.security import hash_password

init_db()
client = TestClient(app)

TERMS = {"items": [{"item_code": "WORK", "unit_price_yen": 5000,
                    "quantity_limit": "100", "tax_rate": 10,
                    "valid_from": None, "valid_to": None}],
         "allow_discount": False}
_counter = [0]


def make_owner(limit=100000):
    _counter[0] += 1
    email = f"owner{_counter[0]}@example.com"
    db = SessionLocal()
    db.add(User(email=email, password_hash=hash_password("test-password-123"),
                approval_limit_yen=limit))
    db.commit()
    db.close()
    r = client.post("/api/login", json={"email": email, "password": "test-password-123"})
    assert r.status_code == 200, r.text
    cookies = {}
    for header in r.headers.get_list("set-cookie"):
        name, _, rest = header.partition("=")
        cookies[name.strip()] = rest.split(";")[0]
    client.cookies.clear()
    return {"Cookie": f"banto_session={cookies['banto_session']}; "
                      f"banto_csrf={cookies['banto_csrf']}",
            "X-CSRF-Token": cookies["banto_csrf"]}


def make_client_and_agent(headers):
    r = client.post("/api/clients", json={"name": "取引先", "terms": TERMS}, headers=headers)
    assert r.status_code == 201, r.text
    cid = r.json()["id"]
    r = client.post(f"/api/clients/{cid}/confirm-terms", json={"version": 1}, headers=headers)
    assert r.status_code == 200, r.text
    r = client.post("/api/agents", json={"name": "エージェント"}, headers=headers)
    assert r.status_code == 201, r.text
    return cid, r.json()["id"], {"X-API-Key": r.json()["api_key"]}


def submit(agent_headers, cid, key, price=5000, qty="10", group=None,
           period=("2026-12-01", "2026-12-31"), code="WORK"):
    subtotal = int(price * float(qty))
    total = subtotal + subtotal // 10
    body = {"client_id": cid,
            "lines": [{"item_code": code, "quantity": qty,
                       "unit_price_yen": price, "tax_rate": 10}],
            "claimed_total_yen": total, "period_start": period[0],
            "period_end": period[1], "due_date": "2027-01-31",
            "idempotency_key": key}
    if group:
        body["proposal_group_id"] = group
    return client.post("/api/agent/invoices", json=body, headers=agent_headers)


def test_submit_pass_and_approve_and_payment():
    h = make_owner()
    cid, _aid, ah = make_client_and_agent(h)
    r = submit(ah, cid, "k1")
    assert r.status_code == 201 and r.json()["verdict"] == "PASS"
    inv_id = r.json()["id"]
    r = client.post(f"/api/invoices/{inv_id}/approve", json={}, headers=h)
    assert r.status_code == 200 and r.json()["status"] == "issued"
    # 二重押しは拒否
    r = client.post(f"/api/invoices/{inv_id}/approve", json={}, headers=h)
    assert r.status_code == 422
    # 入金を重ねて記録
    r = client.post(f"/api/invoices/{inv_id}/payment",
                    json={"amount_yen": 20000, "paid_date": "2027-01-10"}, headers=h)
    assert r.json()["payment_status"] == "partial" and r.json()["paid_yen"] == 20000
    r = client.post(f"/api/invoices/{inv_id}/payment",
                    json={"amount_yen": 35000, "paid_date": "2027-01-20"}, headers=h)
    assert r.json()["payment_status"] == "paid" and len(r.json()["payments"]) == 2


def test_idempotency_replay_and_409():
    h = make_owner()
    cid, _aid, ah = make_client_and_agent(h)
    r1 = submit(ah, cid, "same-key")
    r2 = submit(ah, cid, "same-key")
    assert r1.json()["id"] == r2.json()["id"] and r2.json()["replayed"] is True
    r3 = submit(ah, cid, "same-key", qty="11")
    assert r3.status_code == 409


def test_fail_auto_return_and_cannot_approve():
    h = make_owner()
    cid, _aid, ah = make_client_and_agent(h)
    r = submit(ah, cid, "fail1", price=5500)
    assert r.json()["verdict"] == "FAIL" and r.json()["status"] == "returned"
    assert r.json()["caught_yen"] == 5000
    r = client.post(f"/api/invoices/{r.json()['id']}/approve", json={}, headers=h)
    assert r.status_code == 422


def test_old_version_cannot_approve():
    h = make_owner()
    cid, _aid, ah = make_client_and_agent(h)
    r = submit(ah, cid, "v1", price=5500)
    group = r.json()["proposal_group_id"]
    old_id = r.json()["id"]
    r = submit(ah, cid, "v2", group=group)
    assert r.json()["verdict"] == "PASS" and r.json()["version"] == 2
    r = client.post(f"/api/invoices/{old_id}/approve", json={}, headers=h)
    assert r.status_code == 409


def test_hold_after_fourth_revision():
    h = make_owner()
    cid, _aid, ah = make_client_and_agent(h)
    r = submit(ah, cid, "h0", price=5500)
    group = r.json()["proposal_group_id"]
    for i in range(1, 5):
        r = submit(ah, cid, f"h{i}", price=5500, group=group)
    assert r.json()["status"] == "hold" and r.json()["revision_count"] == 4
    r = client.post(f"/api/invoices/{r.json()['id']}/release-hold",
                    json={"reason": "確認した"}, headers=h)
    assert r.json()["status"] == "returned"  # FAILなので差し戻しへ


def test_approval_limit_requires_amount_input():
    h = make_owner(limit=10000)
    cid, _aid, ah = make_client_and_agent(h)
    r = submit(ah, cid, "limit1")  # 合計55000 > 上限10000
    inv_id = r.json()["id"]
    r = client.post(f"/api/invoices/{inv_id}/approve", json={}, headers=h)
    assert r.status_code == 422
    r = client.post(f"/api/invoices/{inv_id}/approve",
                    json={"amount_input": 55000}, headers=h)
    assert r.status_code == 200


def test_warn_requires_reason():
    h = make_owner()
    cid, _aid, ah = make_client_and_agent(h)
    r = submit(ah, cid, "warn1", code="UNKNOWN")
    assert r.json()["verdict"] == "要確認"
    inv_id = r.json()["id"]
    r = client.post(f"/api/invoices/{inv_id}/approve", json={}, headers=h)
    assert r.status_code == 422
    r = client.post(f"/api/invoices/{inv_id}/approve",
                    json={"reason": "契約外だが合意済み"}, headers=h)
    assert r.status_code == 200


def test_revoked_key_rejected():
    h = make_owner()
    cid, aid, ah = make_client_and_agent(h)
    r = client.post(f"/api/agents/{aid}/revoke", headers=h)
    assert r.status_code == 200
    r = submit(ah, cid, "revoked1")
    assert r.status_code == 401


def test_other_users_invoice_is_404():
    h1 = make_owner()
    cid, _aid, ah = make_client_and_agent(h1)
    r = submit(ah, cid, "iso1")
    inv_id = r.json()["id"]
    h2 = make_owner()
    r = client.post(f"/api/invoices/{inv_id}/approve", json={}, headers=h2)
    assert r.status_code == 404
    r = client.get("/api/inbox", headers=h2)
    assert r.json()["invoices"] == []


def test_period_overlap_is_warn():
    h = make_owner()
    cid, _aid, ah = make_client_and_agent(h)
    submit(ah, cid, "ov1")
    r = submit(ah, cid, "ov2")  # 同じ期間・同じ品目
    assert r.json()["verdict"] == "要確認"


def test_split_invoice_cumulative_limit():
    h = make_owner()
    cid, _aid, ah = make_client_and_agent(h)
    submit(ah, cid, "sp1", qty="60")
    r = submit(ah, cid, "sp2", qty="60")  # 累計120 > 上限100
    assert r.json()["verdict"] == "要確認"


def test_agent_has_no_approve_route():
    h = make_owner()
    cid, _aid, ah = make_client_and_agent(h)
    r = submit(ah, cid, "route1")
    inv_id = r.json()["id"]
    # エージェントキーでは持主APIを使えない
    r = client.post(f"/api/invoices/{inv_id}/approve", json={},
                    headers={"Cookie": f"banto_session={ah['X-API-Key']}"})
    assert r.status_code == 401


def test_demo_run():
    h = make_owner()
    r = client.post("/api/demo/run", headers=h)
    assert r.status_code == 200, r.text
    assert "AIではありません" in r.json()["note"]
    assert r.json()["first"]["verdict"] == "FAIL"
    assert r.json()["first"]["caught_yen"] == 5000
    assert r.json()["second"]["verdict"] == "PASS"
    r = client.get("/api/inbox", headers=h)
    assert r.json()["caught_yen"] == 5000 and len(r.json()["invoices"]) == 1


def test_reminder_flow():
    h = make_owner()
    cid, _aid, ah = make_client_and_agent(h)
    r = submit(ah, cid, "rem1")
    inv_id = r.json()["id"]
    client.post(f"/api/invoices/{inv_id}/approve", json={}, headers=h)
    # 期日2027-01-31の3日前
    r = client.post("/api/agent/reminders",
                    json={"invoice_id": inv_id, "body": "お支払いのご確認です",
                          "scheduled_for": "2027-01-28"}, headers=ah)
    assert r.status_code == 201, r.text
    rid = r.json()["id"]
    r = client.post(f"/api/reminders/{rid}/sent", headers=h)
    assert r.status_code == 422  # 承認前は送信済みにできない
    client.post(f"/api/reminders/{rid}/approve", headers=h)
    r = client.post(f"/api/reminders/{rid}/sent", headers=h)
    assert r.json()["status"] == "sent"
