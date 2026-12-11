"""ログイン（httpOnlyクッキー＋CSRF）、/api/me、承認上限の変更。"""
import base64
import json

import pytest

from app.security import make_token

from .helpers import PASSWORD, approve, client, make_owner, setup, submit_ok


def test_login_success_sets_httponly_session_and_csrf_cookies():
    owner = make_owner(limit=123456)
    client.cookies.clear()
    r = client.post("/api/login",
                    json={"email": owner["email"], "password": PASSWORD})
    assert r.status_code == 200
    assert r.json()["email"] == owner["email"]
    assert r.json()["approval_limit_yen"] == 123456
    assert "token" not in r.json()  # セッションは本文で返さない
    set_cookies = r.headers.get_list("set-cookie")
    session = [c for c in set_cookies if c.startswith("banto_session=")]
    csrf = [c for c in set_cookies if c.startswith("banto_csrf=")]
    assert len(session) == 1 and "HttpOnly" in session[0]
    assert "SameSite=lax" in session[0]
    assert len(csrf) == 1 and "HttpOnly" not in csrf[0]
    client.cookies.clear()


def test_login_wrong_password_is_401():
    owner = make_owner()
    r = client.post("/api/login",
                    json={"email": owner["email"], "password": "wrong-password"})
    assert r.status_code == 401
    assert "token" not in r.json()
    assert not any(c.startswith("banto_session=")
                   for c in r.headers.get_list("set-cookie"))


def test_login_unknown_email_is_401():
    r = client.post("/api/login",
                    json={"email": "nobody-here@example.com", "password": PASSWORD})
    assert r.status_code == 401


@pytest.mark.parametrize("body", [{}, {"email": "a@example.com"},
                                  {"password": PASSWORD},
                                  {"email": 123, "password": PASSWORD}])
def test_login_missing_or_invalid_fields_is_422(body):
    assert client.post("/api/login", json=body).status_code == 422


def test_me_returns_email_and_limit():
    owner = make_owner(limit=50000)
    r = client.get("/api/me", headers=owner["headers"])
    assert r.status_code == 200
    assert r.json() == {"email": owner["email"], "approval_limit_yen": 50000}


@pytest.mark.parametrize("headers", [{}, {"Cookie": ""},
                                     {"Cookie": "banto_session="},
                                     {"Cookie": "banto_session=garbage"},
                                     {"Authorization": "Bearer garbage"}])
def test_me_without_valid_session_cookie_is_401(headers):
    assert client.get("/api/me", headers=headers).status_code == 401


def test_me_with_tampered_signature_is_401():
    owner = make_owner()
    body, sig = owner["token"].rsplit(".", 1)
    tampered = body + "." + ("0" if sig[0] != "0" else "1") + sig[1:]
    r = client.get("/api/me", headers={"Cookie": f"banto_session={tampered}"})
    assert r.status_code == 401


def test_me_with_tampered_payload_is_401():
    owner = make_owner()
    _body, sig = owner["token"].rsplit(".", 1)
    forged = base64.urlsafe_b64encode(
        json.dumps({"uid": owner["id"], "exp": 9999999999}).encode()).decode()
    r = client.get("/api/me",
                   headers={"Cookie": f"banto_session={forged}.{sig}"})
    assert r.status_code == 401


def test_me_with_expired_session_is_401():
    owner = make_owner()
    expired = make_token(owner["id"], ttl_seconds=-60)
    r = client.get("/api/me", headers={"Cookie": f"banto_session={expired}"})
    assert r.status_code == 401


def test_me_with_session_of_deleted_or_unknown_user_is_401():
    token = make_token(999999999)
    r = client.get("/api/me", headers={"Cookie": f"banto_session={token}"})
    assert r.status_code == 401


def test_set_approval_limit_reflected_in_me_and_inbox():
    owner = make_owner(limit=100000)
    r = client.post("/api/settings/approval-limit",
                    json={"approval_limit_yen": 30000}, headers=owner["headers"])
    assert r.status_code == 200 and r.json()["approval_limit_yen"] == 30000
    assert client.get("/api/me", headers=owner["headers"]).json()[
        "approval_limit_yen"] == 30000
    assert client.get("/api/inbox", headers=owner["headers"]).json()[
        "approval_limit_yen"] == 30000


def test_set_approval_limit_zero_is_allowed():
    owner = make_owner()
    r = client.post("/api/settings/approval-limit",
                    json={"approval_limit_yen": 0}, headers=owner["headers"])
    assert r.status_code == 200 and r.json()["approval_limit_yen"] == 0


@pytest.mark.parametrize("value", [-1, -100000, 100_000_001, None, "abc"])
def test_set_approval_limit_invalid_is_422(value):
    owner = make_owner(limit=100000)
    r = client.post("/api/settings/approval-limit",
                    json={"approval_limit_yen": value}, headers=owner["headers"])
    assert r.status_code == 422
    # 変わっていないこと
    assert client.get("/api/me", headers=owner["headers"]).json()[
        "approval_limit_yen"] == 100000


def test_set_approval_limit_without_login_is_401():
    r = client.post("/api/settings/approval-limit",
                    json={"approval_limit_yen": 1})
    assert r.status_code == 401


def test_raised_limit_removes_amount_reconfirmation():
    owner, cid, agent = setup(limit=10000)
    inv = submit_ok(agent, cid, "limit-raise")  # 合計55,000円
    assert approve(owner, inv["id"]).status_code == 422
    client.post("/api/settings/approval-limit",
                json={"approval_limit_yen": 55000}, headers=owner["headers"])
    r = approve(owner, inv["id"])
    assert r.status_code == 200 and r.json()["status"] == "issued"


def test_lowered_limit_requires_amount_reconfirmation():
    owner, cid, agent = setup(limit=100000)
    inv = submit_ok(agent, cid, "limit-lower")
    client.post("/api/settings/approval-limit",
                json={"approval_limit_yen": 54999}, headers=owner["headers"])
    assert approve(owner, inv["id"]).status_code == 422
    assert approve(owner, inv["id"], amount_input=55000).status_code == 200


def test_mutating_owner_request_without_csrf_is_403():
    owner = make_owner()
    headers = {"Cookie": owner["headers"]["Cookie"]}  # CSRFヘッダーなし
    r = client.post("/api/settings/approval-limit",
                    json={"approval_limit_yen": 1}, headers=headers)
    assert r.status_code == 403


def test_mutating_owner_request_with_wrong_csrf_is_403():
    owner = make_owner()
    headers = {**owner["headers"], "X-CSRF-Token": "wrong-csrf"}
    r = client.post("/api/settings/approval-limit",
                    json={"approval_limit_yen": 1}, headers=headers)
    assert r.status_code == 403


def test_get_owner_request_needs_no_csrf_header():
    owner = make_owner()
    headers = {"Cookie": owner["headers"]["Cookie"]}
    assert client.get("/api/me", headers=headers).status_code == 200


def test_logout_clears_cookies():
    owner = make_owner()
    r = client.post("/api/logout", headers=owner["headers"])
    assert r.status_code == 200 and r.json()["logged_out"] is True
    cleared = r.headers.get_list("set-cookie")
    assert any(c.startswith("banto_session=") and "Max-Age=0" in c for c in cleared)
    assert any(c.startswith("banto_csrf=") and "Max-Age=0" in c for c in cleared)
