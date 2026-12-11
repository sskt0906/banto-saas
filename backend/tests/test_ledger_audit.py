"""帳簿集計・期限超過の導出・承認箱・監査ログ（FR-06、FR-07）。"""
from datetime import date, timedelta

from .helpers import (PASSWORD, approve, client, issue, line, make_owner,
                      setup, submit_ok)


def _ledger(owner):
    r = client.get("/api/ledger", headers=owner["headers"])
    assert r.status_code == 200, r.text
    return r.json()


def _inbox(owner):
    r = client.get("/api/inbox", headers=owner["headers"])
    assert r.status_code == 200, r.text
    return r.json()


def _audit(owner):
    r = client.get("/api/audit-logs", headers=owner["headers"])
    assert r.status_code == 200, r.text
    return r.json()


def test_ledger_monthly_issued_in_issue_month_paid_in_payment_month():
    owner, cid, agent = setup()
    issued = issue(owner, agent, cid, "ledger-monthly")
    issue_month = date.today().strftime("%Y-%m")
    client.post(f"/api/invoices/{issued['id']}/payment",
                json={"amount_yen": 20000, "paid_date": "2027-02-10"},
                headers=owner["headers"])
    client.post(f"/api/invoices/{issued['id']}/payment",
                json={"amount_yen": 35000, "paid_date": "2027-03-05"},
                headers=owner["headers"])
    monthly = {m["month"]: m for m in _ledger(owner)["monthly"]}
    assert monthly[issue_month]["issued_yen"] == 55000
    assert monthly["2027-02"]["paid_yen"] == 20000
    assert monthly["2027-02"]["issued_yen"] == 0
    assert monthly["2027-03"]["paid_yen"] == 35000


def test_ledger_excludes_voided_from_issued_yen_but_lists_it():
    owner, cid, agent = setup()
    issued = issue(owner, agent, cid, "ledger-voided-1")
    other = issue(owner, agent, cid, "ledger-voided-2",
                  period=("2027-01-01", "2027-01-31"))
    client.post(f"/api/invoices/{other['id']}/void",
                json={"reason": "誤発行"}, headers=owner["headers"])
    ledger = _ledger(owner)
    assert sum(m["issued_yen"] for m in ledger["monthly"]) == 55000
    statuses = {i["id"]: i["status"] for i in ledger["invoices"]}
    assert statuses[issued["id"]] == "issued"
    assert statuses[other["id"]] == "voided"


def test_ledger_and_inbox_caught_yen():
    owner, cid, agent = setup()
    submit_ok(agent, cid, "ledger-caught", lines=[line(price=5500)])
    assert _ledger(owner)["caught_yen"] == 5000
    assert _inbox(owner)["caught_yen"] == 5000


def test_ledger_does_not_list_pending_or_returned():
    owner, cid, agent = setup()
    submit_ok(agent, cid, "ledger-pending")
    submit_ok(agent, cid, "ledger-returned", lines=[line(price=5500)],
              period=("2027-01-01", "2027-01-31"))
    assert _ledger(owner)["invoices"] == []


def test_overdue_derived_from_due_date():
    owner, cid, agent = setup()
    yesterday = str(date.today() - timedelta(days=1))
    issued = issue(owner, agent, cid, "overdue-1", due=yesterday)
    row = _ledger(owner)["invoices"][0]
    assert row["id"] == issued["id"] and row["overdue"] is True


def test_due_today_is_not_overdue():
    owner, cid, agent = setup()
    issue(owner, agent, cid, "overdue-today", due=str(date.today()))
    assert _ledger(owner)["invoices"][0]["overdue"] is False


def test_partially_paid_can_be_overdue():
    owner, cid, agent = setup()
    yesterday = str(date.today() - timedelta(days=1))
    issued = issue(owner, agent, cid, "overdue-partial", due=yesterday)
    client.post(f"/api/invoices/{issued['id']}/payment",
                json={"amount_yen": 10000, "paid_date": str(date.today())},
                headers=owner["headers"])
    row = _ledger(owner)["invoices"][0]
    assert row["payment_status"] == "partial" and row["overdue"] is True


def test_paid_is_not_overdue():
    owner, cid, agent = setup()
    yesterday = str(date.today() - timedelta(days=1))
    issued = issue(owner, agent, cid, "overdue-paid", due=yesterday)
    client.post(f"/api/invoices/{issued['id']}/payment",
                json={"amount_yen": 55000, "paid_date": str(date.today())},
                headers=owner["headers"])
    row = _ledger(owner)["invoices"][0]
    assert row["payment_status"] == "paid" and row["overdue"] is False


def test_inbox_lists_pending_and_hold_not_issued_or_returned():
    owner, cid, agent = setup()
    submit_ok(agent, cid, "inbox-pending")
    submit_ok(agent, cid, "inbox-returned", lines=[line(price=5500)],
              period=("2027-01-01", "2027-01-31"))
    issue(owner, agent, cid, "inbox-issued", period=("2027-02-01", "2027-02-28"))
    inbox = _inbox(owner)
    assert len(inbox["invoices"]) == 1
    assert inbox["invoices"][0]["status"] == "pending"
    assert inbox["fail_count"] == 1


def test_inbox_streak_counts_approvals_since_last_return():
    owner, cid, agent = setup()
    first = issue(owner, agent, cid, "streak-1")
    assert _inbox(owner)["streak"] == 1
    inv = submit_ok(agent, cid, "streak-2", period=("2027-01-01", "2027-01-31"))
    client.post(f"/api/invoices/{inv['id']}/return",
                json={"reason": "見直し"}, headers=owner["headers"])
    assert _inbox(owner)["streak"] == 0
    issue(owner, agent, cid, "streak-3", period=("2027-02-01", "2027-02-28"))
    issue(owner, agent, cid, "streak-4", period=("2027-03-01", "2027-03-31"))
    assert _inbox(owner)["streak"] == 2
    assert first["status"] == "issued"


def test_audit_log_distinguishes_ai_program_human():
    owner, cid, agent = setup()
    inv = submit_ok(agent, cid, "audit-actors")
    approve(owner, inv["id"])
    client.post(f"/api/invoices/{inv['id']}/payment",
                json={"amount_yen": 55000, "paid_date": "2027-01-10"},
                headers=owner["headers"])
    by_action = {}
    for row in _audit(owner):
        by_action.setdefault(row["action"], row["actor_type"])
    assert by_action["submit_invoice"] == "ai"
    assert by_action["check_invoice"] == "program"
    assert by_action["approve_invoice"] == "human"
    assert by_action["record_payment"] == "human"
    assert by_action["create_client"] == "human"
    assert by_action["confirm_terms"] == "human"
    assert by_action["create_agent"] == "human"


def test_audit_log_records_major_actions():
    owner, cid, agent = setup()
    failed = submit_ok(agent, cid, "audit-major-1", lines=[line(price=5500)])
    revised = submit_ok(agent, cid, "audit-major-2",
                        group=failed["proposal_group_id"])
    approve(owner, revised["id"])
    client.post(f"/api/invoices/{revised['id']}/void",
                json={"reason": "誤発行"}, headers=owner["headers"])
    client.post("/api/settings/approval-limit",
                json={"approval_limit_yen": 200000}, headers=owner["headers"])
    client.post(f"/api/agents/{agent['id']}/revoke", headers=owner["headers"])
    actions = {row["action"] for row in _audit(owner)}
    assert {"submit_invoice", "check_invoice", "approve_invoice",
            "void_invoice", "set_approval_limit", "revoke_agent",
            "create_client", "confirm_terms", "create_agent"} <= actions


def test_audit_log_contains_no_secrets():
    owner, cid, agent = setup()
    inv = submit_ok(agent, cid, "audit-secrets")
    approve(owner, inv["id"])
    r = client.get("/api/audit-logs", headers=owner["headers"])
    assert agent["api_key"] not in r.text
    assert agent["api_key"].split(".", 1)[1] not in r.text
    assert PASSWORD not in r.text


def test_audit_log_is_isolated_per_user():
    owner, cid, agent = setup()
    submit_ok(agent, cid, "audit-isolation")
    other = make_owner()
    assert _audit(other) == []
    assert _ledger(other)["invoices"] == []
    assert _inbox(other)["invoices"] == []
    assert _inbox(other)["caught_yen"] == 0
