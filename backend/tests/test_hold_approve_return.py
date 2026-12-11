"""保留と解除、判子（承認）、差し戻し（FR-04、FR-05）。"""
import pytest

from .helpers import (approve, client, issue, line, make_owner, setup, submit,
                      submit_ok)


def _make_hold(owner, cid, agent, key_prefix, final_lines=None):
    """FAILを繰り返して修正4回目で保留になった案を作る。"""
    inv = submit_ok(agent, cid, f"{key_prefix}-0", lines=[line(price=5500)])
    group = inv["proposal_group_id"]
    for i in range(1, 4):
        inv = submit_ok(agent, cid, f"{key_prefix}-{i}",
                        lines=[line(price=5500)], group=group)
    inv = submit_ok(agent, cid, f"{key_prefix}-4",
                    lines=final_lines or [line(price=5500)], group=group)
    assert inv["status"] == "hold" and inv["revision_count"] == 4
    return inv


# ---------- 保留と解除 ----------

def test_release_hold_fail_goes_to_returned():
    owner, cid, agent = setup()
    inv = _make_hold(owner, cid, agent, "hold-fail")
    r = client.post(f"/api/invoices/{inv['id']}/release-hold",
                    json={"reason": "内容を確認した"}, headers=owner["headers"])
    assert r.status_code == 200 and r.json()["status"] == "returned"


def test_release_hold_warn_goes_to_pending_then_approvable():
    owner, cid, agent = setup()
    inv = _make_hold(owner, cid, agent, "hold-warn",
                     final_lines=[line(code="UNKNOWN")])
    assert inv["verdict"] == "要確認"
    r = client.post(f"/api/invoices/{inv['id']}/release-hold",
                    json={"reason": "契約外だが合意済み"}, headers=owner["headers"])
    assert r.json()["status"] == "pending"
    r = approve(owner, inv["id"], reason="契約外だが合意済み")
    assert r.status_code == 200 and r.json()["status"] == "issued"


def test_release_hold_pass_goes_to_pending_then_approvable():
    owner, cid, agent = setup()
    inv = _make_hold(owner, cid, agent, "hold-pass", final_lines=[line()])
    assert inv["verdict"] == "PASS"
    r = client.post(f"/api/invoices/{inv['id']}/release-hold",
                    json={"reason": "確認した"}, headers=owner["headers"])
    assert r.json()["status"] == "pending"
    assert approve(owner, inv["id"]).status_code == 200


def test_hold_cannot_be_approved_directly():
    owner, cid, agent = setup()
    inv = _make_hold(owner, cid, agent, "hold-direct", final_lines=[line()])
    assert approve(owner, inv["id"]).status_code == 422


@pytest.mark.parametrize("state", ["pending", "returned", "issued"])
def test_release_hold_when_not_on_hold_is_422(state):
    owner, cid, agent = setup()
    if state == "pending":
        inv = submit_ok(agent, cid, "release-pending")
    elif state == "returned":
        inv = submit_ok(agent, cid, "release-returned", lines=[line(price=5500)])
    else:
        inv = issue(owner, agent, cid, "release-issued")
    r = client.post(f"/api/invoices/{inv['id']}/release-hold",
                    json={"reason": "解除する"}, headers=owner["headers"])
    assert r.status_code == 422


@pytest.mark.parametrize("body", [{}, {"reason": ""}])
def test_release_hold_without_reason_is_422(body):
    owner, cid, agent = setup()
    inv = _make_hold(owner, cid, agent, "hold-no-reason")
    r = client.post(f"/api/invoices/{inv['id']}/release-hold",
                    json=body, headers=owner["headers"])
    assert r.status_code == 422


def test_release_hold_of_other_users_invoice_is_404():
    owner, cid, agent = setup()
    inv = _make_hold(owner, cid, agent, "hold-other")
    other = make_owner()
    r = client.post(f"/api/invoices/{inv['id']}/release-hold",
                    json={"reason": "解除する"}, headers=other["headers"])
    assert r.status_code == 404


# ---------- 判子 ----------

def test_approve_at_exact_limit_needs_no_amount_input():
    owner, cid, agent = setup(limit=55000)
    inv = submit_ok(agent, cid, "approve-exact-limit")
    assert inv["total_yen"] == 55000
    assert approve(owner, inv["id"]).status_code == 200


def test_approve_over_limit_with_wrong_amount_input_is_422():
    owner, cid, agent = setup(limit=10000)
    inv = submit_ok(agent, cid, "approve-wrong-amount")
    assert approve(owner, inv["id"], amount_input=55001).status_code == 422
    assert approve(owner, inv["id"], amount_input=0).status_code == 422
    # まだ承認待ちのまま
    inbox = client.get("/api/inbox", headers=owner["headers"]).json()
    assert len(inbox["invoices"]) == 1
    assert approve(owner, inv["id"], amount_input=55000).status_code == 200


def test_approve_warn_with_blank_reason_is_422():
    _owner, cid, agent = setup()
    inv = submit_ok(agent, cid, "approve-warn-blank", lines=[line(code="UNKNOWN")])
    assert approve(_owner, inv["id"], reason="   ").status_code == 422
    assert approve(_owner, inv["id"], reason="合意済み").status_code == 200


def test_approve_warn_over_limit_needs_both_reason_and_amount():
    owner, cid, agent = setup(limit=10000)
    inv = submit_ok(agent, cid, "approve-warn-limit",
                    lines=[line(code="UNKNOWN")])
    assert approve(owner, inv["id"], reason="合意済み").status_code == 422
    assert approve(owner, inv["id"], amount_input=55000).status_code == 422
    r = approve(owner, inv["id"], reason="合意済み", amount_input=55000)
    assert r.status_code == 200


def test_double_approve_does_not_double_issue():
    owner, cid, agent = setup()
    inv = submit_ok(agent, cid, "approve-double")
    assert approve(owner, inv["id"]).status_code == 200
    assert approve(owner, inv["id"]).status_code == 422
    ledger = client.get("/api/ledger", headers=owner["headers"]).json()
    assert len(ledger["invoices"]) == 1
    assert ledger["monthly"][0]["issued_yen"] == 55000


def test_approve_returned_invoice_is_rejected():
    owner, cid, agent = setup()
    inv = submit_ok(agent, cid, "approve-returned")
    client.post(f"/api/invoices/{inv['id']}/return",
                json={"reason": "見直し"}, headers=owner["headers"])
    assert approve(owner, inv["id"]).status_code == 422


def test_approve_voided_invoice_is_rejected():
    owner, cid, agent = setup()
    issued = issue(owner, agent, cid, "approve-voided")
    client.post(f"/api/invoices/{issued['id']}/void",
                json={"reason": "誤発行"}, headers=owner["headers"])
    assert approve(owner, issued["id"]).status_code == 422


def test_approve_nonexistent_invoice_is_404():
    owner = make_owner()
    assert approve(owner, 999999999).status_code == 404


def test_approve_sets_issued_at_and_payment_status():
    owner, cid, agent = setup()
    issued = issue(owner, agent, cid, "approve-fields")
    assert issued["status"] == "issued"
    assert issued["payment_status"] == "unpaid"
    assert issued["issued_at"] is not None
    assert issued["paid_yen"] == 0


# ---------- 差し戻し ----------

def test_return_pending_invoice():
    owner, cid, agent = setup()
    inv = submit_ok(agent, cid, "return-pending")
    r = client.post(f"/api/invoices/{inv['id']}/return",
                    json={"reason": "数量が違う"}, headers=owner["headers"])
    assert r.status_code == 200 and r.json()["status"] == "returned"
    inbox = client.get("/api/inbox", headers=owner["headers"]).json()
    assert inbox["invoices"] == []


def test_return_hold_invoice():
    owner, cid, agent = setup()
    inv = _make_hold(owner, cid, agent, "return-hold", final_lines=[line()])
    r = client.post(f"/api/invoices/{inv['id']}/return",
                    json={"reason": "やはり差し戻す"}, headers=owner["headers"])
    assert r.status_code == 200 and r.json()["status"] == "returned"


@pytest.mark.parametrize("body", [{}, {"reason": ""}])
def test_return_without_reason_is_422(body):
    owner, cid, agent = setup()
    inv = submit_ok(agent, cid, "return-no-reason")
    r = client.post(f"/api/invoices/{inv['id']}/return",
                    json=body, headers=owner["headers"])
    assert r.status_code == 422


def test_return_issued_invoice_is_422():
    owner, cid, agent = setup()
    issued = issue(owner, agent, cid, "return-issued")
    r = client.post(f"/api/invoices/{issued['id']}/return",
                    json={"reason": "差し戻す"}, headers=owner["headers"])
    assert r.status_code == 422


def test_return_already_returned_invoice_is_422():
    owner, cid, agent = setup()
    inv = submit_ok(agent, cid, "return-twice", lines=[line(price=5500)])
    assert inv["status"] == "returned"
    r = client.post(f"/api/invoices/{inv['id']}/return",
                    json={"reason": "もう一度"}, headers=owner["headers"])
    assert r.status_code == 422


def test_return_other_users_invoice_is_404():
    _owner, cid, agent = setup()
    inv = submit_ok(agent, cid, "return-other")
    other = make_owner()
    r = client.post(f"/api/invoices/{inv['id']}/return",
                    json={"reason": "差し戻す"}, headers=other["headers"])
    assert r.status_code == 404


def test_return_nonexistent_invoice_is_404():
    owner = make_owner()
    r = client.post("/api/invoices/999999999/return",
                    json={"reason": "差し戻す"}, headers=owner["headers"])
    assert r.status_code == 404
