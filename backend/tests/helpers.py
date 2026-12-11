"""APIテスト用の共通ヘルパー。

持主・エージェント・取引先の用意と、請求案の提出を短く書くためのもの。
金額の自動計算は、検品と同じ規則（明細小計は円未満切り捨て、
税額は税率ごとにまとめて切り捨て）で申告合計を作る。
"""
import math
import uuid
from decimal import Decimal

from fastapi.testclient import TestClient

from app.main import app
from app.models import SessionLocal, User
from app.security import hash_password

client = TestClient(app)

PASSWORD = "test-password-123"
# 同じパスワードのハッシュを使い回し、テストごとの計算を省く
_PASSWORD_HASH = hash_password(PASSWORD)

DEFAULT_TERMS = {"items": [{"item_code": "WORK", "unit_price_yen": 5000,
                            "quantity_limit": "100", "tax_rate": 10,
                            "valid_from": None, "valid_to": None}],
                 "allow_discount": False}


def item(code="WORK", price=5000, limit="100", rate=10, valid_from=None, valid_to=None):
    return {"item_code": code, "unit_price_yen": price, "quantity_limit": limit,
            "tax_rate": rate, "valid_from": valid_from, "valid_to": valid_to}


def terms(items=None, allow_discount=False, discount_max_rate_percent=None,
          discount_max_yen=None):
    return {"items": items if items is not None else [item()],
            "allow_discount": allow_discount,
            "discount_max_rate_percent": discount_max_rate_percent,
            "discount_max_yen": discount_max_yen}


def make_owner(limit=100000):
    """持主を作ってログインし、認証ヘッダー等を返す。"""
    email = f"owner-{uuid.uuid4().hex[:12]}@example.com"
    db = SessionLocal()
    user = User(email=email, password_hash=_PASSWORD_HASH,
                approval_limit_yen=limit)
    db.add(user)
    db.commit()
    user_id = user.id
    db.close()
    r = client.post("/api/login", json={"email": email, "password": PASSWORD})
    assert r.status_code == 200, r.text
    # httpOnlyセッションクッキーとCSRFクッキーを取り出し、ブラウザ同様に送る
    cookies = {}
    for header in r.headers.get_list("set-cookie"):
        name, _, rest = header.partition("=")
        cookies[name.strip()] = rest.split(";")[0]
    token = cookies["banto_session"]
    csrf = cookies["banto_csrf"]
    client.cookies.clear()
    return {"id": user_id, "email": email, "password": PASSWORD, "token": token,
            "csrf": csrf,
            "headers": {"Cookie": f"banto_session={token}; banto_csrf={csrf}",
                        "X-CSRF-Token": csrf}}


def make_client(owner, client_terms=None, confirm=True, name="取引先"):
    """取引先を作り、必要なら契約条件の第1版を確定する。取引先idを返す。"""
    body = {"name": name}
    if client_terms is not None:
        body["terms"] = client_terms
    r = client.post("/api/clients", json=body, headers=owner["headers"])
    assert r.status_code == 201, r.text
    cid = r.json()["id"]
    if confirm and client_terms is not None:
        r = client.post(f"/api/clients/{cid}/confirm-terms",
                        json={"version": 1}, headers=owner["headers"])
        assert r.status_code == 200, r.text
    return cid


def make_agent(owner, name="エージェント"):
    r = client.post("/api/agents", json={"name": name}, headers=owner["headers"])
    assert r.status_code == 201, r.text
    data = r.json()
    return {"id": data["id"], "api_key": data["api_key"],
            "headers": {"X-API-Key": data["api_key"]}}


def setup(limit=100000, client_terms=None):
    """持主・確定済み取引先・エージェントを一式用意する。"""
    owner = make_owner(limit=limit)
    cid = make_client(owner, DEFAULT_TERMS if client_terms is None else client_terms)
    agent = make_agent(owner)
    return owner, cid, agent


def line(code="WORK", qty="10", price=5000, rate=10):
    return {"item_code": code, "quantity": qty,
            "unit_price_yen": price, "tax_rate": rate}


def claimed_for(lines):
    """検品と同じ規則で申告合計を計算する（明細小計・税額は切り捨て）。"""
    by_rate = {}
    for l in lines:
        subtotal = math.floor(Decimal(str(l["quantity"])) * l["unit_price_yen"])
        by_rate[l["tax_rate"]] = by_rate.get(l["tax_rate"], 0) + subtotal
    subtotal = sum(by_rate.values())
    tax = sum(math.floor(amount * rate / 100) for rate, amount in by_rate.items())
    return subtotal + tax


def submit(agent, cid, key, lines=None, claimed=None,
           period=("2026-12-01", "2026-12-31"), due="2027-01-31",
           group=None, replaces_id=None, extra=None):
    lines = lines if lines is not None else [line()]
    body = {"client_id": cid, "lines": lines,
            "claimed_total_yen": claimed_for(lines) if claimed is None else claimed,
            "period_start": period[0], "period_end": period[1],
            "due_date": due, "idempotency_key": key}
    if group:
        body["proposal_group_id"] = group
    if replaces_id is not None:
        body["replaces_id"] = replaces_id
    if extra:
        body.update(extra)
    return client.post("/api/agent/invoices", json=body, headers=agent["headers"])


def submit_ok(agent, cid, key, **kwargs):
    r = submit(agent, cid, key, **kwargs)
    assert r.status_code == 201, r.text
    return r.json()


def approve(owner, invoice_id, **body):
    return client.post(f"/api/invoices/{invoice_id}/approve",
                       json=body, headers=owner["headers"])


def issue(owner, agent, cid, key, **kwargs):
    """PASSの請求案を提出して判子を押し、発行済みの応答を返す。"""
    inv = submit_ok(agent, cid, key, **kwargs)
    assert inv["verdict"] == "PASS", inv
    r = approve(owner, inv["id"],
                **({"amount_input": inv["total_yen"]}
                   if inv["total_yen"] > 100000 else {}))
    assert r.status_code == 200, r.text
    return r.json()


def reason_codes(inv):
    return [r["code"] for r in inv["reasons"]]
