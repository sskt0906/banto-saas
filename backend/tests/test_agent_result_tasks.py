"""エージェントの提出結果取得とタスク取得（自分のものだけ）。"""
from datetime import date, timedelta

from .helpers import (client, issue, line, make_agent, setup, submit_ok)


def _result(agent, group_id):
    return client.get(f"/api/agent/invoices/{group_id}", headers=agent["headers"])


def _tasks(agent):
    r = client.get("/api/agent/tasks", headers=agent["headers"])
    assert r.status_code == 200, r.text
    return r.json()


def test_agent_gets_own_result_with_reasons():
    _owner, cid, agent = setup()
    failed = submit_ok(agent, cid, "result-own", lines=[line(price=5500)])
    r = _result(agent, failed["proposal_group_id"])
    assert r.status_code == 200
    assert r.json()["id"] == failed["id"]
    assert r.json()["verdict"] == "FAIL"
    assert r.json()["reasons"]


def test_agent_result_returns_latest_version():
    _owner, cid, agent = setup()
    failed = submit_ok(agent, cid, "result-latest-1", lines=[line(price=5500)])
    revised = submit_ok(agent, cid, "result-latest-2",
                        group=failed["proposal_group_id"])
    r = _result(agent, failed["proposal_group_id"])
    assert r.json()["id"] == revised["id"] and r.json()["version"] == 2


def test_agent_result_of_other_agent_same_owner_is_404():
    owner, cid, agent = setup()
    inv = submit_ok(agent, cid, "result-other-agent")
    agent2 = make_agent(owner, name="別のエージェント")
    assert _result(agent2, inv["proposal_group_id"]).status_code == 404


def test_agent_result_of_other_owner_is_404():
    _owner, cid, agent = setup()
    inv = submit_ok(agent, cid, "result-other-owner")
    _other, _other_cid, other_agent = setup()
    assert _result(other_agent, inv["proposal_group_id"]).status_code == 404


def test_agent_result_nonexistent_group_is_404():
    _owner, _cid, agent = setup()
    assert _result(agent, "0" * 32).status_code == 404


def test_tasks_empty_when_nothing_issued():
    _owner, cid, agent = setup()
    submit_ok(agent, cid, "tasks-pending-only",
              due=str(date.today() - timedelta(days=30)))
    assert _tasks(agent) == []


def test_tasks_empty_when_due_far_future():
    owner, cid, agent = setup()
    issue(owner, agent, cid, "tasks-future",
          due=str(date.today() + timedelta(days=30)))
    assert _tasks(agent) == []


def test_task_appears_three_days_before_due():
    owner, cid, agent = setup()
    due = date.today() + timedelta(days=2)  # 3日前は昨日＝到来済み
    issued = issue(owner, agent, cid, "tasks-before-due", due=str(due))
    tasks = _tasks(agent)
    assert tasks == [{"type": "reminder", "invoice_id": issued["id"],
                      "scheduled_for": str(due - timedelta(days=3)),
                      "due_date": str(due)}]


def test_tasks_accumulate_after_due():
    owner, cid, agent = setup()
    due = date.today() - timedelta(days=11)  # -3日、+3日、+10日すべて到来
    issued = issue(owner, agent, cid, "tasks-overdue", due=str(due))
    scheduled = sorted(t["scheduled_for"] for t in _tasks(agent)
                       if t["invoice_id"] == issued["id"])
    assert scheduled == sorted(str(due + timedelta(days=o))
                               for o in (-3, 3, 10))


def test_existing_reminder_suppresses_its_task():
    owner, cid, agent = setup()
    due = date.today() - timedelta(days=11)
    issued = issue(owner, agent, cid, "tasks-suppress", due=str(due))
    first_date = str(due - timedelta(days=3))
    r = client.post("/api/agent/reminders",
                    json={"invoice_id": issued["id"], "body": "催促です",
                          "scheduled_for": first_date},
                    headers=agent["headers"])
    assert r.status_code == 201, r.text
    scheduled = [t["scheduled_for"] for t in _tasks(agent)]
    assert first_date not in scheduled
    assert len(scheduled) == 2


def test_no_tasks_for_paid_invoice():
    owner, cid, agent = setup()
    due = date.today() - timedelta(days=11)
    issued = issue(owner, agent, cid, "tasks-paid", due=str(due))
    client.post(f"/api/invoices/{issued['id']}/payment",
                json={"amount_yen": 55000, "paid_date": str(date.today())},
                headers=owner["headers"])
    assert _tasks(agent) == []


def test_no_tasks_for_voided_invoice():
    owner, cid, agent = setup()
    due = date.today() - timedelta(days=11)
    issued = issue(owner, agent, cid, "tasks-voided", due=str(due))
    client.post(f"/api/invoices/{issued['id']}/void",
                json={"reason": "誤発行"}, headers=owner["headers"])
    assert _tasks(agent) == []


def test_tasks_do_not_include_other_owners_invoices():
    owner, cid, agent = setup()
    due = date.today() - timedelta(days=11)
    issue(owner, agent, cid, "tasks-isolation", due=str(due))
    _other, _other_cid, other_agent = setup()
    assert _tasks(other_agent) == []


def test_tasks_with_extreme_due_date_do_not_error():
    owner, cid, agent = setup()
    issue(owner, agent, cid, "tasks-extreme-due", due="9999-12-31")
    assert _tasks(agent) == []
