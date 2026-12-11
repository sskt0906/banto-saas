"""取消と入金（FR-05、FR-06、BR-06、BR-08）。"""
import pytest

from .helpers import client, issue, line, make_owner, setup, submit_ok


def _pay(owner, invoice_id, amount, paid_date="2027-01-10", diff_reason=None):
    body = {"amount_yen": amount, "paid_date": paid_date}
    if diff_reason is not None:
        body["diff_reason"] = diff_reason
    return client.post(f"/api/invoices/{invoice_id}/payment",
                       json=body, headers=owner["headers"])


def _void(owner, invoice_id, reason="誤発行のため"):
    return client.post(f"/api/invoices/{invoice_id}/void",
                       json={"reason": reason}, headers=owner["headers"])


# ---------- 取消 ----------

def test_void_unpaid_issued_invoice():
    owner, cid, agent = setup()
    issued = issue(owner, agent, cid, "void-unpaid")
    r = _void(owner, issued["id"])
    assert r.status_code == 200 and r.json()["status"] == "voided"


def test_void_pending_invoice_is_422():
    owner, cid, agent = setup()
    inv = submit_ok(agent, cid, "void-pending")
    assert _void(owner, inv["id"]).status_code == 422


def test_void_returned_invoice_is_422():
    owner, cid, agent = setup()
    inv = submit_ok(agent, cid, "void-returned", lines=[line(price=5500)])
    assert _void(owner, inv["id"]).status_code == 422


def test_void_partially_paid_invoice_is_422():
    owner, cid, agent = setup()
    issued = issue(owner, agent, cid, "void-partial")
    _pay(owner, issued["id"], 10000)
    assert _void(owner, issued["id"]).status_code == 422


def test_void_paid_invoice_is_422():
    owner, cid, agent = setup()
    issued = issue(owner, agent, cid, "void-paid")
    _pay(owner, issued["id"], 55000)
    assert _void(owner, issued["id"]).status_code == 422


def test_void_already_voided_is_422():
    owner, cid, agent = setup()
    issued = issue(owner, agent, cid, "void-twice")
    assert _void(owner, issued["id"]).status_code == 200
    assert _void(owner, issued["id"]).status_code == 422


@pytest.mark.parametrize("body", [{}, {"reason": ""}])
def test_void_without_reason_is_422(body):
    owner, cid, agent = setup()
    issued = issue(owner, agent, cid, "void-no-reason")
    r = client.post(f"/api/invoices/{issued['id']}/void",
                    json=body, headers=owner["headers"])
    assert r.status_code == 422


def test_void_other_users_invoice_is_404():
    owner, cid, agent = setup()
    issued = issue(owner, agent, cid, "void-other")
    other = make_owner()
    assert _void(other, issued["id"]).status_code == 404


def test_void_nonexistent_invoice_is_404():
    owner = make_owner()
    assert _void(owner, 999999999).status_code == 404


# ---------- 入金 ----------

def test_payment_full_amount_completes():
    owner, cid, agent = setup()
    issued = issue(owner, agent, cid, "pay-full")
    r = _pay(owner, issued["id"], 55000)
    assert r.status_code == 200
    assert r.json()["payment_status"] == "paid"
    assert r.json()["paid_yen"] == 55000
    assert r.json()["payments"] == [{"amount_yen": 55000,
                                     "paid_date": "2027-01-10"}]


def test_payment_partial_then_remainder():
    owner, cid, agent = setup()
    issued = issue(owner, agent, cid, "pay-partial")
    r = _pay(owner, issued["id"], 20000, paid_date="2027-01-10")
    assert r.json()["payment_status"] == "partial"
    r = _pay(owner, issued["id"], 20000, paid_date="2027-01-15")
    assert r.json()["payment_status"] == "partial"
    assert r.json()["paid_yen"] == 40000
    r = _pay(owner, issued["id"], 15000, paid_date="2027-01-20")
    assert r.json()["payment_status"] == "paid"
    assert len(r.json()["payments"]) == 3


def test_payment_over_amount_needs_diff_review():
    owner, cid, agent = setup()
    issued = issue(owner, agent, cid, "pay-over")
    r = _pay(owner, issued["id"], 60000)
    assert r.json()["payment_status"] == "diff_review"
    assert r.json()["paid_yen"] == 60000


def test_payment_over_amount_with_diff_reason_completes():
    owner, cid, agent = setup()
    issued = issue(owner, agent, cid, "pay-over-reason")
    r = _pay(owner, issued["id"], 60000, diff_reason="振込手数料の相殺分")
    assert r.json()["payment_status"] == "paid"
    assert r.json()["diff_reason"] == "振込手数料の相殺分"


def test_payment_under_amount_with_diff_reason_completes():
    owner, cid, agent = setup()
    issued = issue(owner, agent, cid, "pay-under-reason")
    r = _pay(owner, issued["id"], 50000, diff_reason="値引き合意済み")
    assert r.json()["payment_status"] == "paid"
    assert r.json()["diff_reason"] == "値引き合意済み"


def test_diff_review_can_be_completed_by_later_payment_with_reason():
    owner, cid, agent = setup()
    issued = issue(owner, agent, cid, "pay-diff-later")
    r = _pay(owner, issued["id"], 60000)
    assert r.json()["payment_status"] == "diff_review"
    r = _pay(owner, issued["id"], 1, paid_date="2027-01-11",
             diff_reason="超過分は次回相殺")
    assert r.json()["payment_status"] == "paid"
    assert r.json()["diff_reason"] == "超過分は次回相殺"


@pytest.mark.parametrize("state", ["pending", "returned", "voided"])
def test_payment_on_not_issued_invoice_is_422(state):
    owner, cid, agent = setup()
    if state == "pending":
        inv = submit_ok(agent, cid, "pay-pending")
    elif state == "returned":
        inv = submit_ok(agent, cid, "pay-returned", lines=[line(price=5500)])
    else:
        inv = issue(owner, agent, cid, "pay-voided")
        _void(owner, inv["id"])
    assert _pay(owner, inv["id"], 55000).status_code == 422


@pytest.mark.parametrize("amount", [0, -1, -55000, 100_000_000])
def test_payment_invalid_amount_is_422(amount):
    owner, cid, agent = setup()
    issued = issue(owner, agent, cid, "pay-invalid-amount")
    assert _pay(owner, issued["id"], amount).status_code == 422


def test_payment_invalid_date_is_422():
    owner, cid, agent = setup()
    issued = issue(owner, agent, cid, "pay-invalid-date")
    assert _pay(owner, issued["id"], 55000,
                paid_date="not-a-date").status_code == 422


def test_payment_other_users_invoice_is_404():
    owner, cid, agent = setup()
    issued = issue(owner, agent, cid, "pay-other")
    other = make_owner()
    assert _pay(other, issued["id"], 55000).status_code == 404


def test_payment_nonexistent_invoice_is_404():
    owner = make_owner()
    assert _pay(owner, 999999999, 55000).status_code == 404


def test_payment_after_paid_is_rejected():
    owner, cid, agent = setup()
    issued = issue(owner, agent, cid, "pay-after-paid")
    _pay(owner, issued["id"], 55000)
    r = _pay(owner, issued["id"], 1000, paid_date="2027-01-11")
    assert r.status_code == 422


def test_payment_in_diff_review_is_allowed():
    owner, cid, agent = setup()
    issued = issue(owner, agent, cid, "pay-diff-review")
    r = _pay(owner, issued["id"], 60000)  # 超過で差額要確認
    assert r.json()["payment_status"] == "diff_review"
    r = _pay(owner, issued["id"], 1, paid_date="2027-01-11",
             diff_reason="超過分は次回相殺で合意")
    assert r.status_code == 200 and r.json()["payment_status"] == "paid"
