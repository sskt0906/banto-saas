"""催促の下書き・承認・差し戻し・送信済み記録（FR-06、BR-09）。

期日は2027-01-31。催促できるのは3日前（01-28）、超過後3日（02-03）、
超過後10日（02-10）の最大3回。
"""
import pytest

from .helpers import client, issue, line, make_owner, setup, submit_ok

DUE = "2027-01-31"
ALLOWED = ["2027-01-28", "2027-02-03", "2027-02-10"]


def _remind(agent, invoice_id, scheduled_for, body="お支払いのご確認です"):
    return client.post("/api/agent/reminders",
                       json={"invoice_id": invoice_id, "body": body,
                             "scheduled_for": scheduled_for},
                       headers=agent["headers"])


def _issued(owner, cid, agent, key):
    return issue(owner, agent, cid, key, due=DUE)


@pytest.mark.parametrize("scheduled_for", ALLOWED)
def test_reminder_on_allowed_dates(scheduled_for):
    owner, cid, agent = setup()
    issued = _issued(owner, cid, agent, f"rem-allowed-{scheduled_for}")
    r = _remind(agent, issued["id"], scheduled_for)
    assert r.status_code == 201, r.text
    assert r.json()["status"] == "pending"
    assert r.json()["scheduled_for"] == scheduled_for


@pytest.mark.parametrize("scheduled_for", ["2027-01-27", "2027-01-29",
                                           "2027-01-31", "2027-02-01",
                                           "2027-02-04", "2027-02-11"])
def test_reminder_on_other_dates_is_422(scheduled_for):
    owner, cid, agent = setup()
    issued = _issued(owner, cid, agent, f"rem-date-{scheduled_for}")
    assert _remind(agent, issued["id"], scheduled_for).status_code == 422


def test_reminder_invalid_date_is_422():
    owner, cid, agent = setup()
    issued = _issued(owner, cid, agent, "rem-invalid-date")
    assert _remind(agent, issued["id"], "not-a-date").status_code == 422


def test_reminder_empty_body_is_422():
    owner, cid, agent = setup()
    issued = _issued(owner, cid, agent, "rem-empty-body")
    assert _remind(agent, issued["id"], ALLOWED[0], body="").status_code == 422


def test_reminder_duplicate_same_date_is_409():
    owner, cid, agent = setup()
    issued = _issued(owner, cid, agent, "rem-dup")
    assert _remind(agent, issued["id"], ALLOWED[0]).status_code == 201
    assert _remind(agent, issued["id"], ALLOWED[0]).status_code == 409


def test_reminder_max_three_per_invoice_is_429():
    owner, cid, agent = setup()
    issued = _issued(owner, cid, agent, "rem-max")
    for scheduled_for in ALLOWED:
        assert _remind(agent, issued["id"], scheduled_for).status_code == 201
    # 4件目は、許容日でも回数上限で429
    assert _remind(agent, issued["id"], ALLOWED[0]).status_code == 429


@pytest.mark.parametrize("state", ["pending", "returned", "voided"])
def test_reminder_on_not_issued_invoice_is_422(state):
    owner, cid, agent = setup()
    if state == "pending":
        inv = submit_ok(agent, cid, "rem-pending", due=DUE)
    elif state == "returned":
        inv = submit_ok(agent, cid, "rem-returned", lines=[line(price=5500)],
                        due=DUE)
    else:
        inv = _issued(owner, cid, agent, "rem-voided")
        client.post(f"/api/invoices/{inv['id']}/void",
                    json={"reason": "誤発行"}, headers=owner["headers"])
    assert _remind(agent, inv["id"], ALLOWED[0]).status_code == 422


def test_reminder_on_nonexistent_invoice_is_404():
    _owner, _cid, agent = setup()
    assert _remind(agent, 999999999, ALLOWED[0]).status_code == 404


def test_reminder_on_other_owners_invoice_is_404():
    owner, cid, agent = setup()
    issued = _issued(owner, cid, agent, "rem-other-owner")
    _other, _other_cid, other_agent = setup()
    assert _remind(other_agent, issued["id"], ALLOWED[0]).status_code == 404


def test_reminder_approve_then_sent():
    owner, cid, agent = setup()
    issued = _issued(owner, cid, agent, "rem-flow")
    rid = _remind(agent, issued["id"], ALLOWED[0]).json()["id"]
    # 承認前は送信済みにできない
    assert client.post(f"/api/reminders/{rid}/sent",
                       headers=owner["headers"]).status_code == 422
    r = client.post(f"/api/reminders/{rid}/approve", headers=owner["headers"])
    assert r.json()["status"] == "approved"
    # 二重承認はできない
    assert client.post(f"/api/reminders/{rid}/approve",
                       headers=owner["headers"]).status_code == 422
    r = client.post(f"/api/reminders/{rid}/sent", headers=owner["headers"])
    assert r.json()["status"] == "sent"
    # 送信済みをもう一度送信済みにはできない
    assert client.post(f"/api/reminders/{rid}/sent",
                       headers=owner["headers"]).status_code == 422


def test_reminder_return_pending_and_approved():
    owner, cid, agent = setup()
    issued = _issued(owner, cid, agent, "rem-return")
    rid1 = _remind(agent, issued["id"], ALLOWED[0]).json()["id"]
    r = client.post(f"/api/reminders/{rid1}/return",
                    json={"reason": "文面を見直して"}, headers=owner["headers"])
    assert r.json()["status"] == "returned"
    # 差し戻し済みは承認も送信済みもできない
    assert client.post(f"/api/reminders/{rid1}/approve",
                       headers=owner["headers"]).status_code == 422
    assert client.post(f"/api/reminders/{rid1}/sent",
                       headers=owner["headers"]).status_code == 422
    rid2 = _remind(agent, issued["id"], ALLOWED[1]).json()["id"]
    client.post(f"/api/reminders/{rid2}/approve", headers=owner["headers"])
    r = client.post(f"/api/reminders/{rid2}/return",
                    json={"reason": "やはり送らない"}, headers=owner["headers"])
    assert r.json()["status"] == "returned"


def test_reminder_return_sent_is_422():
    owner, cid, agent = setup()
    issued = _issued(owner, cid, agent, "rem-return-sent")
    rid = _remind(agent, issued["id"], ALLOWED[0]).json()["id"]
    client.post(f"/api/reminders/{rid}/approve", headers=owner["headers"])
    client.post(f"/api/reminders/{rid}/sent", headers=owner["headers"])
    r = client.post(f"/api/reminders/{rid}/return",
                    json={"reason": "差し戻す"}, headers=owner["headers"])
    assert r.status_code == 422


@pytest.mark.parametrize("body", [{}, {"reason": ""}])
def test_reminder_return_without_reason_is_422(body):
    owner, cid, agent = setup()
    issued = _issued(owner, cid, agent, "rem-return-no-reason")
    rid = _remind(agent, issued["id"], ALLOWED[0]).json()["id"]
    r = client.post(f"/api/reminders/{rid}/return", json=body,
                    headers=owner["headers"])
    assert r.status_code == 422


@pytest.mark.parametrize("action", ["approve", "sent"])
def test_reminder_actions_on_other_owners_reminder_are_404(action):
    owner, cid, agent = setup()
    issued = _issued(owner, cid, agent, f"rem-other-{action}")
    rid = _remind(agent, issued["id"], ALLOWED[0]).json()["id"]
    other = make_owner()
    r = client.post(f"/api/reminders/{rid}/{action}", headers=other["headers"])
    assert r.status_code == 404


def test_reminder_return_on_other_owners_reminder_is_404():
    owner, cid, agent = setup()
    issued = _issued(owner, cid, agent, "rem-other-return")
    rid = _remind(agent, issued["id"], ALLOWED[0]).json()["id"]
    other = make_owner()
    r = client.post(f"/api/reminders/{rid}/return",
                    json={"reason": "差し戻す"}, headers=other["headers"])
    assert r.status_code == 404


@pytest.mark.parametrize("action", ["approve", "sent"])
def test_reminder_actions_on_nonexistent_reminder_are_404(action):
    owner = make_owner()
    r = client.post(f"/api/reminders/999999999/{action}",
                    headers=owner["headers"])
    assert r.status_code == 404


def test_reminder_appears_in_inbox_until_sent():
    owner, cid, agent = setup()
    issued = _issued(owner, cid, agent, "rem-inbox")
    rid = _remind(agent, issued["id"], ALLOWED[0]).json()["id"]
    inbox = client.get("/api/inbox", headers=owner["headers"]).json()
    assert [r["id"] for r in inbox["reminders"]] == [rid]
    client.post(f"/api/reminders/{rid}/approve", headers=owner["headers"])
    inbox = client.get("/api/inbox", headers=owner["headers"]).json()
    assert [r["status"] for r in inbox["reminders"]] == ["approved"]
    client.post(f"/api/reminders/{rid}/sent", headers=owner["headers"])
    inbox = client.get("/api/inbox", headers=owner["headers"]).json()
    assert inbox["reminders"] == []


def test_reminder_after_paid_is_rejected():
    owner, cid, agent = setup()
    issued = _issued(owner, cid, agent, "rem-paid")
    client.post(f"/api/invoices/{issued['id']}/payment",
                json={"amount_yen": 55000, "paid_date": "2027-01-10"},
                headers=owner["headers"])
    assert _remind(agent, issued["id"], ALLOWED[0]).status_code == 422
