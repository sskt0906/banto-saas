"""非機能テスト: 性能スモーク・同時実行・セキュリティ・可用性。

性能の上限は実測（検品50明細 中央値約0.09ms、提出API中央値約9ms、
承認箱API中央値約11ms）に十分な余裕を持たせたスモークであり、
SLAの保証ではない。同時実行はスレッドごとに別TestClientを使う。
SQLiteはWALとbusy_timeoutで書き込み待ちを吸収する。
"""
import itertools
import statistics
import threading
import time
import uuid
from datetime import date

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from app.checker import check_invoice
from app.main import app
from app.models import Agent, AuditLog, Invoice, Reminder, SessionLocal
from .helpers import (PASSWORD, client, issue, line, make_agent, make_client,
                      make_owner, setup, submit, submit_ok, terms)

_period_counter = itertools.count()


def _unique_period():
    n = next(_period_counter)
    year, month = 2060 + n // 12, n % 12 + 1
    return (f"{year}-{month:02d}-01", f"{year}-{month:02d}-28")


def _key(prefix="nf"):
    return f"{prefix}-{uuid.uuid4().hex[:10]}"


def _median_ms(samples):
    return statistics.median(samples) * 1000


# ---------- 性能スモーク ----------

def test_checker_performance_50_lines():
    lines = [line(qty="1") for _ in range(50)]
    client_terms = terms()
    start, end = date(2026, 12, 1), date(2026, 12, 31)
    check_invoice(lines, 275000, client_terms, start, end)  # ウォームアップ
    samples = []
    for _ in range(200):
        t0 = time.perf_counter()
        result = check_invoice(lines, 275000, client_terms, start, end)
        samples.append(time.perf_counter() - t0)
    assert result["verdict"] == "PASS"
    median = _median_ms(samples)
    print(f"\n検品50明細: 中央値{median:.3f}ms 最大{max(samples) * 1000:.3f}ms")
    assert median < 2.0


def test_checker_is_deterministic():
    lines = [line(), line(code="UNKNOWN", qty="0.01", price=123, rate=8)]
    results = [check_invoice(lines, 1, terms(), date(2026, 12, 1),
                             date(2026, 12, 31)) for _ in range(100)]
    assert all(r == results[0] for r in results)


def test_submit_api_performance():
    _owner, cid, agent = setup()
    samples = []
    for _ in range(20):
        t0 = time.perf_counter()
        r = submit(agent, cid, _key("perf"), period=_unique_period())
        samples.append(time.perf_counter() - t0)
        assert r.status_code == 201, r.text
    median = _median_ms(samples)
    print(f"\n提出API: 中央値{median:.1f}ms 最大{max(samples) * 1000:.1f}ms")
    assert median < 500


def test_inbox_api_performance_with_30_pending():
    owner, cid, agent = setup()
    for _ in range(30):
        submit_ok(agent, cid, _key("perf-inbox"), period=_unique_period())
    samples = []
    for _ in range(20):
        t0 = time.perf_counter()
        r = client.get("/api/inbox", headers=owner["headers"])
        samples.append(time.perf_counter() - t0)
        assert r.status_code == 200
    assert len(r.json()["invoices"]) == 30
    median = _median_ms(samples)
    print(f"\n承認箱API(30件): 中央値{median:.1f}ms 最大{max(samples) * 1000:.1f}ms")
    assert median < 500


# ---------- 同時実行 ----------

def _run_concurrently(workers):
    """workers: 引数なし関数の列。バリアで同時に開始させる。"""
    barrier = threading.Barrier(len(workers))
    results = [None] * len(workers)
    errors = []

    def run(index, fn):
        try:
            barrier.wait(timeout=10)
            results[index] = fn()
        except Exception as exc:  # 失敗を握り潰さずテスト側で見る
            errors.append(exc)

    threads = [threading.Thread(target=run, args=(i, fn))
               for i, fn in enumerate(workers)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)
    assert not any(t.is_alive() for t in threads)
    assert not errors, errors
    return results


def _db_count(model, *conditions):
    db = SessionLocal()
    try:
        return db.scalar(select(func.count(model.id)).where(*conditions))
    finally:
        db.close()


def test_concurrent_submit_same_idempotency_key_creates_one():
    owner, cid, agent = setup()
    body = {"client_id": cid, "lines": [line()], "claimed_total_yen": 55000,
            "period_start": "2026-12-01", "period_end": "2026-12-31",
            "due_date": "2027-01-31", "idempotency_key": "concurrent-same"}

    def work():
        c = TestClient(app, raise_server_exceptions=False)
        r = c.post("/api/agent/invoices", json=body, headers=agent["headers"])
        return r.status_code, r.json()

    results = _run_concurrently([work] * 8)
    assert all(status == 201 for status, _ in results), results
    assert len({inv["id"] for _, inv in results}) == 1
    assert sum(1 for _, inv in results if not inv["replayed"]) == 1
    assert _db_count(Invoice, Invoice.user_id == owner["id"]) == 1


def test_concurrent_submit_same_key_different_body_one_wins():
    owner, cid, agent = setup()

    def make_work(claimed):
        body = {"client_id": cid, "lines": [line()],
                "claimed_total_yen": claimed,
                "period_start": "2026-12-01", "period_end": "2026-12-31",
                "due_date": "2027-01-31", "idempotency_key": "concurrent-diff"}

        def work():
            c = TestClient(app, raise_server_exceptions=False)
            r = c.post("/api/agent/invoices", json=body,
                       headers=agent["headers"])
            return r.status_code
        return work

    results = _run_concurrently([make_work(55000), make_work(56000)] * 4)
    assert results.count(201) == 4  # 勝った本文の4件（うち3件は再送）
    assert results.count(409) == 4
    assert _db_count(Invoice, Invoice.user_id == owner["id"]) == 1


def test_concurrent_approve_issues_exactly_once():
    owner, cid, agent = setup()
    inv = submit_ok(agent, cid, _key("conc-approve"))

    def work():
        c = TestClient(app, raise_server_exceptions=False)
        r = c.post(f"/api/invoices/{inv['id']}/approve", json={},
                   headers=owner["headers"])
        return r.status_code

    results = _run_concurrently([work] * 8)
    assert results.count(200) == 1, results
    # 敗者は、条件付き更新で負ければ409、発行済みを読めば422
    assert all(s in (409, 422) for s in results if s != 200)
    assert _db_count(AuditLog, AuditLog.user_id == owner["id"],
                     AuditLog.action == "approve_invoice") == 1
    ledger = client.get("/api/ledger", headers=owner["headers"]).json()
    assert [i["id"] for i in ledger["invoices"]] == [inv["id"]]


def test_concurrent_approve_and_return_exactly_one_wins():
    owner, cid, agent = setup()
    inv = submit_ok(agent, cid, _key("conc-approve-return"))

    def approve_work():
        c = TestClient(app, raise_server_exceptions=False)
        return c.post(f"/api/invoices/{inv['id']}/approve", json={},
                      headers=owner["headers"]).status_code

    def return_work():
        c = TestClient(app, raise_server_exceptions=False)
        return c.post(f"/api/invoices/{inv['id']}/return",
                      json={"reason": "見直し"},
                      headers=owner["headers"]).status_code

    results = _run_concurrently([approve_work, return_work] * 4)
    assert results.count(200) == 1, results
    assert all(s in (409, 422) for s in results if s != 200)


def test_concurrent_reminder_same_date_creates_one():
    owner, cid, agent = setup()
    issued = issue(owner, agent, cid, _key("conc-rem"), due="2027-01-31")

    def work():
        c = TestClient(app, raise_server_exceptions=False)
        r = c.post("/api/agent/reminders",
                   json={"invoice_id": issued["id"], "body": "催促です",
                         "scheduled_for": "2027-01-28"},
                   headers=agent["headers"])
        return r.status_code

    results = _run_concurrently([work] * 6)
    assert results.count(201) == 1, results
    assert results.count(409) == 5
    assert _db_count(Reminder, Reminder.invoice_id == issued["id"]) == 1


def test_concurrent_payment_records_once():
    owner, cid, agent = setup()
    issued = issue(owner, agent, cid, _key("conc-pay"))

    def work():
        c = TestClient(app, raise_server_exceptions=False)
        r = c.post(f"/api/invoices/{issued['id']}/payment",
                   json={"amount_yen": 55000, "paid_date": "2027-02-01"},
                   headers=owner["headers"])
        return r.status_code

    results = _run_concurrently([work] * 6)
    assert results.count(200) == 1, results
    assert all(s in (409, 422) for s in results if s != 200)
    ledger = client.get("/api/ledger", headers=owner["headers"]).json()
    row = next(i for i in ledger["invoices"] if i["id"] == issued["id"])
    assert row["paid_yen"] == 55000 and len(row["payments"]) == 1


# ---------- セキュリティ: CSRF・クッキー・CORS・ヘッダー ----------

def test_csrf_required_on_all_mutating_owner_endpoints():
    owner, cid, agent = setup()
    inv = submit_ok(agent, cid, _key("csrf"))
    issued = issue(owner, agent, cid, _key("csrf-issued"),
                   period=_unique_period())
    rem = client.post("/api/agent/reminders",
                      json={"invoice_id": issued["id"], "body": "催促です",
                            "scheduled_for": "2027-01-28"},
                      headers=agent["headers"]).json()
    endpoints = [
        ("/api/logout", None),
        ("/api/settings/approval-limit", {"approval_limit_yen": 1}),
        ("/api/clients", {"name": "x"}),
        (f"/api/clients/{cid}/terms", terms()),
        (f"/api/clients/{cid}/confirm-terms", {"version": 1}),
        ("/api/agents", {"name": "x"}),
        (f"/api/agents/{agent['id']}/revoke", None),
        (f"/api/invoices/{inv['id']}/approve", {}),
        (f"/api/invoices/{inv['id']}/return", {"reason": "x"}),
        (f"/api/invoices/{inv['id']}/release-hold", {"reason": "x"}),
        (f"/api/invoices/{issued['id']}/void", {"reason": "x"}),
        (f"/api/invoices/{issued['id']}/payment",
         {"amount_yen": 1, "paid_date": "2027-02-01"}),
        (f"/api/reminders/{rem['id']}/approve", None),
        (f"/api/reminders/{rem['id']}/return", {"reason": "x"}),
        (f"/api/reminders/{rem['id']}/sent", None),
        ("/api/demo/run", None),
    ]
    cookie_only = {"Cookie": owner["headers"]["Cookie"]}
    wrong = {**owner["headers"], "X-CSRF-Token": "wrong-token"}
    header_only = {"X-CSRF-Token": owner["csrf"]}
    for path, body in endpoints:
        for headers in (cookie_only, wrong, header_only):
            r = client.post(path, json=body, headers=headers) \
                if body is not None else client.post(path, headers=headers)
            assert r.status_code in (401, 403), (path, r.status_code)
    # 状態が変わっていないこと
    inbox = client.get("/api/inbox", headers=owner["headers"]).json()
    assert any(i["id"] == inv["id"] and i["status"] == "pending"
               for i in inbox["invoices"])
    assert client.get("/api/me", headers=owner["headers"]).status_code == 200


def test_agent_api_needs_no_csrf_but_needs_key():
    _owner, cid, agent = setup()
    # APIキー認証のエージェントAPIはCSRF対象外（クッキーを使わない）
    r = submit(agent, cid, _key("agent-no-csrf"), period=_unique_period())
    assert r.status_code == 201
    r = client.post("/api/agent/invoices", json={})
    assert r.status_code == 401


def _set_cookie_map(response):
    cookies = {}
    for header in response.headers.get_list("set-cookie"):
        name, _, rest = header.partition("=")
        cookies[name.strip()] = rest
    return cookies


def test_cookie_attributes(monkeypatch):
    monkeypatch.delenv("BANTO_COOKIE_SECURE", raising=False)
    owner = make_owner()
    r = client.post("/api/login", json={"email": owner["email"],
                                        "password": PASSWORD})
    cookies = _set_cookie_map(r)
    session, csrf = cookies["banto_session"], cookies["banto_csrf"]
    assert "HttpOnly" in session
    assert "HttpOnly" not in csrf  # 二重送信のためJSが読む
    for value in (session, csrf):
        assert "SameSite=lax" in value
        assert "Path=/" in value
        assert "Max-Age=43200" in value
        assert "Secure" not in value


def test_cookie_secure_attribute_with_env(monkeypatch):
    monkeypatch.setenv("BANTO_COOKIE_SECURE", "1")
    owner = make_owner()
    r = client.post("/api/login", json={"email": owner["email"],
                                        "password": PASSWORD})
    cookies = _set_cookie_map(r)
    assert "Secure" in cookies["banto_session"]
    assert "Secure" in cookies["banto_csrf"]


def test_cors_only_allows_local_frontend():
    owner = make_owner()
    r = client.get("/api/me", headers={**owner["headers"],
                                       "Origin": "https://evil.example"})
    assert r.headers.get("access-control-allow-origin") is None
    r = client.options("/api/clients", headers={
        "Origin": "https://evil.example",
        "Access-Control-Request-Method": "POST"})
    assert r.headers.get("access-control-allow-origin") is None
    r = client.options("/api/clients", headers={
        "Origin": "http://localhost:5173",
        "Access-Control-Request-Method": "POST"})
    assert r.headers.get("access-control-allow-origin") == \
        "http://localhost:5173"


def test_security_headers_and_no_store_on_api():
    r = client.get("/api/health")
    assert r.headers["x-content-type-options"] == "nosniff"
    assert r.headers["x-frame-options"] == "DENY"
    assert r.headers["cache-control"] == "no-store"
    assert r.headers["content-type"].startswith("application/json")


def test_login_rate_limit_after_repeated_failures():
    owner = make_owner()
    for _ in range(10):
        r = client.post("/api/login", json={"email": owner["email"],
                                            "password": "wrong"})
        assert r.status_code == 401
    # 11回目は、正しいパスワードでも一時的に429
    r = client.post("/api/login", json={"email": owner["email"],
                                        "password": PASSWORD})
    assert r.status_code == 429


def test_secrets_never_appear_in_responses_or_audit():
    owner, cid, agent = setup()
    inv = submit_ok(agent, cid, _key("secrets"))
    client.post(f"/api/invoices/{inv['id']}/approve", json={},
                headers=owner["headers"])
    db = SessionLocal()
    try:
        stored_hash = db.get(Agent, agent["id"]).api_key_hash
    finally:
        db.close()
    responses = [
        client.get("/api/me", headers=owner["headers"]),
        client.get("/api/clients", headers=owner["headers"]),
        client.get("/api/agents", headers=owner["headers"]),
        client.get("/api/inbox", headers=owner["headers"]),
        client.get("/api/ledger", headers=owner["headers"]),
        client.get("/api/audit-logs", headers=owner["headers"]),
        client.get(f"/api/agent/invoices/{inv['proposal_group_id']}",
                   headers=agent["headers"]),
        client.post("/api/login", json={"email": owner["email"],
                                        "password": "wrong"}),
    ]
    secrets = [PASSWORD, agent["api_key"], agent["api_key"].split(".", 1)[1],
               stored_hash, owner["token"]]
    for response in responses:
        for secret in secrets:
            assert secret not in response.text


# ---------- セキュリティ: 他人のid・巨大id ----------

def test_other_users_ids_are_404_across_endpoints():
    owner, cid, agent = setup()
    other = make_owner()
    inv = submit_ok(agent, cid, _key("other-id"))
    issued = issue(owner, agent, cid, _key("other-id-issued"),
                   period=_unique_period())
    rem = client.post("/api/agent/reminders",
                      json={"invoice_id": issued["id"], "body": "催促です",
                            "scheduled_for": "2027-01-28"},
                      headers=agent["headers"]).json()
    endpoints = [
        (f"/api/clients/{cid}/terms", terms()),
        (f"/api/clients/{cid}/confirm-terms", {"version": 1}),
        (f"/api/agents/{agent['id']}/revoke", None),
        (f"/api/invoices/{inv['id']}/approve", {}),
        (f"/api/invoices/{inv['id']}/return", {"reason": "x"}),
        (f"/api/invoices/{inv['id']}/release-hold", {"reason": "x"}),
        (f"/api/invoices/{issued['id']}/void", {"reason": "x"}),
        (f"/api/invoices/{issued['id']}/payment",
         {"amount_yen": 1, "paid_date": "2027-02-01"}),
        (f"/api/reminders/{rem['id']}/approve", None),
        (f"/api/reminders/{rem['id']}/return", {"reason": "x"}),
        (f"/api/reminders/{rem['id']}/sent", None),
    ]
    for path, body in endpoints:
        r = client.post(path, json=body, headers=other["headers"]) \
            if body is not None else client.post(path, headers=other["headers"])
        assert r.status_code == 404, (path, r.status_code, r.text)


@pytest.mark.parametrize("bad_id", ["abc", "1.5", " 1", "1 ", "１", "1e3",
                                    "-1", "0", str(10**30), "9" * 100])
def test_malformed_path_id_is_not_500(bad_id):
    owner, _cid, _agent = setup()
    for path in (f"/api/invoices/{bad_id}/approve",
                 f"/api/clients/{bad_id}/confirm-terms",
                 f"/api/agents/{bad_id}/revoke",
                 f"/api/reminders/{bad_id}/approve"):
        body = {} if "approve" in path and "invoices" in path else \
            {"version": 1} if "confirm" in path else None
        r = client.post(path, json=body, headers=owner["headers"]) \
            if body is not None else client.post(path, headers=owner["headers"])
        assert r.status_code in (404, 422), (path, r.status_code)


# ---------- 可用性 ----------

def test_unknown_route_404_and_wrong_method_405():
    owner = make_owner()
    assert client.get("/api/no-such-route",
                      headers=owner["headers"]).status_code == 404
    assert client.delete("/api/clients",
                         headers=owner["headers"]).status_code == 405
    assert client.put("/api/inbox",
                      headers=owner["headers"]).status_code == 405
    assert client.get("/api/login").status_code == 405


def test_invalid_json_and_empty_body_are_422():
    owner = make_owner()
    r = client.post("/api/clients", content=b"{not json",
                    headers={**owner["headers"],
                             "Content-Type": "application/json"})
    assert r.status_code == 422
    r = client.post("/api/clients", content=b"",
                    headers={**owner["headers"],
                             "Content-Type": "application/json"})
    assert r.status_code == 422
    r = client.post("/api/clients", content=b'{"name": "x"}',
                    headers={**owner["headers"],
                             "Content-Type": "text/plain"})
    assert r.status_code == 422


def test_oversized_body_is_413():
    owner = make_owner()
    r = client.post("/api/clients",
                    content=b'{"name": "' + b"a" * 1_100_000 + b'"}',
                    headers={**owner["headers"],
                             "Content-Type": "application/json"})
    assert r.status_code == 413


def test_owner_can_work_without_any_agent():
    # エージェントが一人もいなくても承認箱・帳簿は使える
    owner = make_owner()
    make_client(owner, terms())
    inbox = client.get("/api/inbox", headers=owner["headers"])
    assert inbox.status_code == 200 and inbox.json()["invoices"] == []
    ledger = client.get("/api/ledger", headers=owner["headers"])
    assert ledger.status_code == 200 and ledger.json()["invoices"] == []


def test_owner_can_approve_after_agent_revoked():
    # エージェントが失効しても、届いた提案への判子・帳簿は止まらない
    owner, cid, agent = setup()
    inv = submit_ok(agent, cid, _key("revoked-approve"))
    r = client.post(f"/api/agents/{agent['id']}/revoke",
                    headers=owner["headers"])
    assert r.status_code == 200
    assert submit(agent, cid, _key("revoked-submit")).status_code == 401
    r = client.post(f"/api/invoices/{inv['id']}/approve", json={},
                    headers=owner["headers"])
    assert r.status_code == 200 and r.json()["status"] == "issued"
    assert client.get("/api/ledger",
                      headers=owner["headers"]).status_code == 200


def test_health_and_demo_do_not_depend_on_agents():
    assert client.get("/api/health").json() == {"status": "ok"}
    owner = make_owner()
    r = client.post("/api/demo/run", headers=owner["headers"])
    assert r.status_code == 200
