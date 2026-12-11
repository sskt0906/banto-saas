"""境界値テスト。

下限-1・下限・下限+1・上限-1・上限・上限+1の形で見る。
既存テストにある観点（明細50/51件、修正4回目の保留、催促3回上限など）は
重ねず、足りない端点を埋める。
"""
import itertools
import uuid
from datetime import date, timedelta

import pytest

from .helpers import (approve, client, issue, item, line, make_agent,
                      make_client, make_owner, setup, submit, submit_ok, terms)

_period_counter = itertools.count()


def _unique_period():
    n = next(_period_counter)
    year, month = 2040 + n // 12, n % 12 + 1
    return (f"{year}-{month:02d}-01", f"{year}-{month:02d}-28")


def _key(prefix="b"):
    return f"{prefix}-{uuid.uuid4().hex[:10]}"


# ---------- 金額: 承認上限 ----------

@pytest.mark.parametrize("value,expected", [
    (-1, 422), (0, 200), (1, 200),
    (99_999_999, 200), (100_000_000, 200), (100_000_001, 422),
])
def test_approval_limit_boundaries(value, expected):
    owner = make_owner()
    r = client.post("/api/settings/approval-limit",
                    json={"approval_limit_yen": value}, headers=owner["headers"])
    assert r.status_code == expected
    if expected == 200:
        assert r.json()["approval_limit_yen"] == value


@pytest.mark.parametrize("total,needs_input", [
    (99_999, False), (100_000, False), (100_001, True),
])
def test_approve_at_limit_minus_one_exact_and_plus_one(total, needs_input):
    # 税率0・単価=合計にして、承認上限100,000円の前後を正確に作る
    owner, cid, agent = setup(limit=100_000,
                              client_terms=terms([item(price=total, rate=0,
                                                       limit=None)]))
    inv = submit_ok(agent, cid, _key("limit"), lines=[line(qty="1", price=total,
                                                           rate=0)])
    assert inv["total_yen"] == total and inv["verdict"] == "PASS"
    r = approve(owner, inv["id"])
    if needs_input:
        assert r.status_code == 422
        # 1円違う金額入力では通らない。ちょうどで通る
        assert approve(owner, inv["id"],
                       amount_input=total - 1).status_code == 422
        assert approve(owner, inv["id"],
                       amount_input=total + 1).status_code == 422
        assert approve(owner, inv["id"],
                       amount_input=total).status_code == 200
    else:
        assert r.status_code == 200


def test_approval_limit_zero_requires_input_for_any_positive_total():
    owner, cid, agent = setup(limit=0)
    inv = submit_ok(agent, cid, _key("limit0"))
    assert approve(owner, inv["id"]).status_code == 422
    assert approve(owner, inv["id"], amount_input=55000).status_code == 200


# ---------- 金額: 申告・単価・再計算（1億円境界） ----------

@pytest.mark.parametrize("claimed,expected", [
    (-100_000_000, 422), (-99_999_999, 201), (0, 201), (1, 201),
    (99_999_999, 201), (100_000_000, 422),
])
def test_claimed_total_boundaries(claimed, expected):
    _owner, cid, agent = setup()
    r = submit(agent, cid, _key("claimed"), claimed=claimed)
    assert r.status_code == expected
    if expected == 201 and claimed != 55000:
        assert r.json()["verdict"] == "FAIL"  # 申告合計の不一致


@pytest.mark.parametrize("price,expected", [
    (-100_000_000, 422), (-99_999_999, 201),
    (99_999_999, 201), (100_000_000, 422),
])
def test_terms_unit_price_boundaries(price, expected):
    owner = make_owner()
    r = client.post("/api/clients",
                    json={"name": "単価境界", "terms": terms([item(price=price)])},
                    headers=owner["headers"])
    assert r.status_code == expected


def test_recomputed_total_just_below_100m_passes_and_at_100m_is_422():
    # 税率10%: 単価90,909,090円 -> 合計99,999,999円（上限の1円下）
    owner, cid, agent = setup(client_terms=terms(
        [item(price=90_909_090, limit=None)]))
    inv = submit_ok(agent, cid, _key("recalc-under"),
                    lines=[line(qty="1", price=90_909_090)])
    assert inv["total_yen"] == 99_999_999 and inv["verdict"] == "PASS"
    # 単価90,909,091円 -> 再計算合計ちょうど100,000,000円で受け付けない
    r = submit(agent, cid, _key("recalc-at"),
               lines=[line(qty="1", price=90_909_091)], claimed=99_999_999)
    assert r.status_code == 422


def test_one_yen_invoice_passes_and_zero_yen_fails():
    _owner, cid, agent = setup(client_terms=terms([item(price=1, rate=0)]))
    inv = submit_ok(agent, cid, _key("one-yen"),
                    lines=[line(qty="1", price=1, rate=0)])
    assert inv["total_yen"] == 1 and inv["verdict"] == "PASS"

    _owner2, cid2, agent2 = setup(client_terms=terms([item(price=0, rate=0)]))
    inv2 = submit_ok(agent2, cid2, _key("zero-yen"),
                     lines=[line(qty="1", price=0, rate=0)])
    assert inv2["total_yen"] == 0 and inv2["verdict"] == "FAIL"


# ---------- 金額: 入金 ----------

@pytest.mark.parametrize("amount,expected_status", [
    (1, "partial"), (54_999, "partial"), (55_000, "paid"),
    (55_001, "diff_review"), (99_999_999, "diff_review"),
])
def test_payment_amount_boundaries(amount, expected_status):
    owner, cid, agent = setup()
    issued = issue(owner, agent, cid, _key("pay"))
    r = client.post(f"/api/invoices/{issued['id']}/payment",
                    json={"amount_yen": amount, "paid_date": "2027-02-01"},
                    headers=owner["headers"])
    assert r.status_code == 200
    assert r.json()["payment_status"] == expected_status
    assert r.json()["paid_yen"] == amount


def test_payment_amount_at_100m_is_422():
    owner, cid, agent = setup()
    issued = issue(owner, agent, cid, _key("pay-max"))
    r = client.post(f"/api/invoices/{issued['id']}/payment",
                    json={"amount_yen": 100_000_000, "paid_date": "2027-02-01"},
                    headers=owner["headers"])
    assert r.status_code == 422


def test_payment_remainder_one_yen_completes():
    owner, cid, agent = setup()
    issued = issue(owner, agent, cid, _key("pay-rem"))
    r = client.post(f"/api/invoices/{issued['id']}/payment",
                    json={"amount_yen": 54_999, "paid_date": "2027-02-01"},
                    headers=owner["headers"])
    assert r.json()["payment_status"] == "partial"
    r = client.post(f"/api/invoices/{issued['id']}/payment",
                    json={"amount_yen": 1, "paid_date": "2027-02-02"},
                    headers=owner["headers"])
    assert r.json()["payment_status"] == "paid" and r.json()["paid_yen"] == 55000


def test_repeated_huge_payments_do_not_overflow():
    owner, cid, agent = setup()
    issued = issue(owner, agent, cid, _key("pay-huge"))
    for _ in range(3):
        r = client.post(f"/api/invoices/{issued['id']}/payment",
                        json={"amount_yen": 99_999_999,
                              "paid_date": "2027-02-01"},
                        headers=owner["headers"])
        assert r.status_code == 200
    assert r.json()["paid_yen"] == 299_999_997
    assert r.json()["payment_status"] == "diff_review"


# ---------- 数量 ----------

@pytest.mark.parametrize("qty,expected", [
    ("0", 422), ("0.00", 422), ("0.01", 201), ("0.99", 201),
    ("1", 201), ("1.2", 201), ("1.20", 201), ("1.234", 422),
    ("0.001", 422), ("-0.01", 422),
])
def test_quantity_boundaries(qty, expected):
    _owner, cid, agent = setup()
    r = submit(agent, cid, _key("qty"), lines=[line(qty=qty)], claimed=None,
               period=_unique_period())
    assert r.status_code == expected, r.text


@pytest.mark.parametrize("qty,verdict", [
    ("99.99", "PASS"), ("100", "PASS"), ("100.01", "要確認"),
])
def test_quantity_limit_boundary(qty, verdict):
    # 契約の数量上限100の前後
    _owner, cid, agent = setup()
    inv = submit_ok(agent, cid, _key("qty-limit"), lines=[line(qty=qty)],
                    period=_unique_period())
    assert inv["verdict"] == verdict


def test_quantity_absolute_cap_boundary():
    # 数量の絶対上限は1億。単価0円なら合計0円のFAILとして受け付け、
    # 1億を超える数量は422
    _owner, cid, agent = setup(client_terms=terms([item(price=0, rate=0,
                                                        limit=None)]))
    inv = submit_ok(agent, cid, _key("qty-cap"),
                    lines=[line(qty="100000000", price=0, rate=0)],
                    period=_unique_period())
    assert inv["verdict"] == "FAIL"
    r = submit(agent, cid, _key("qty-cap-over"),
               lines=[line(qty="100000000.01", price=0, rate=0)],
               period=_unique_period())
    assert r.status_code == 422


def test_quantity_limit_zero_means_any_quantity_warns():
    _owner, cid, agent = setup(client_terms=terms([item(limit="0")]))
    inv = submit_ok(agent, cid, _key("qty-limit0"), lines=[line(qty="0.01")],
                    period=_unique_period())
    assert inv["verdict"] == "要確認"


# ---------- 税率 ----------

@pytest.mark.parametrize("rate,expected", [
    (-1, 422), (0, 201), (8, 201), (10, 201), (11, 422),
])
def test_terms_tax_rate_boundaries(rate, expected):
    owner = make_owner()
    r = client.post("/api/clients",
                    json={"name": "税率境界", "terms": terms([item(rate=rate)])},
                    headers=owner["headers"])
    assert r.status_code == expected


@pytest.mark.parametrize("rate", [-1, 7, 9, 11])
def test_submit_tax_rate_outside_set_is_fail(rate):
    _owner, cid, agent = setup()
    inv = submit_ok(agent, cid, _key("tax"), lines=[line(rate=rate)],
                    period=_unique_period())
    assert inv["verdict"] == "FAIL"


# ---------- 明細・品目・修正回数 ----------

@pytest.mark.parametrize("count,expected", [(49, 201), (50, 201), (51, 422)])
def test_line_count_boundaries(count, expected):
    _owner, cid, agent = setup()
    r = submit(agent, cid, _key("lines"),
               lines=[line(qty="1") for _ in range(count)],
               period=_unique_period())
    assert r.status_code == expected


@pytest.mark.parametrize("count,expected", [(99, 201), (100, 201), (101, 422)])
def test_terms_item_count_boundaries(count, expected):
    owner = make_owner()
    r = client.post(
        "/api/clients",
        json={"name": "品目数", "terms": terms([item(code=f"C{i}")
                                                for i in range(count)])},
        headers=owner["headers"])
    assert r.status_code == expected


def test_revision_count_three_still_returned_fourth_is_hold():
    _owner, cid, agent = setup()
    inv = submit_ok(agent, cid, _key("rev"), lines=[line(price=5500)],
                    period=_unique_period())
    assert inv["revision_count"] == 0 and inv["status"] == "returned"
    group = inv["proposal_group_id"]
    for count in (1, 2, 3):
        inv = submit_ok(agent, cid, _key("rev"), lines=[line(price=5500)],
                        group=group, period=_unique_period())
        assert inv["revision_count"] == count and inv["status"] == "returned"
    inv = submit_ok(agent, cid, _key("rev"), lines=[line(price=5500)],
                    group=group, period=_unique_period())
    assert inv["revision_count"] == 4 and inv["status"] == "hold"


# ---------- 値引きの定めの境界 ----------

def test_discount_rate_cap_exact_passes_one_yen_over_fails():
    # 税抜10,000円、値引き率上限10% -> 値引き1,000円ちょうどはPASS
    client_terms = terms([item(price=10000, rate=0, limit=None)],
                         allow_discount=True, discount_max_rate_percent="10")
    _owner, cid, agent = setup(client_terms=client_terms)
    lines = [line(qty="1", price=10000, rate=0),
             line(code="DISCOUNT", qty="1", price=-1000, rate=0)]
    inv = submit_ok(agent, cid, _key("disc-rate"), lines=lines,
                    period=_unique_period())
    assert inv["verdict"] == "PASS" and inv["total_yen"] == 9000
    lines[1] = line(code="DISCOUNT", qty="1", price=-1001, rate=0)
    inv = submit_ok(agent, cid, _key("disc-rate"), lines=lines,
                    period=_unique_period())
    assert inv["verdict"] == "FAIL"


def test_discount_yen_cap_exact_passes_one_yen_over_fails():
    client_terms = terms([item(price=10000, rate=0, limit=None)],
                         allow_discount=True, discount_max_yen=1000)
    _owner, cid, agent = setup(client_terms=client_terms)
    for discount, verdict in ((-999, "PASS"), (-1000, "PASS"), (-1001, "FAIL")):
        lines = [line(qty="1", price=10000, rate=0),
                 line(code="DISCOUNT", qty="1", price=discount, rate=0)]
        inv = submit_ok(agent, cid, _key("disc-yen"), lines=lines,
                        period=_unique_period())
        assert inv["verdict"] == verdict


@pytest.mark.parametrize("rate,expected", [
    ("0", 201), ("100", 201), ("100.01", 422),
])
def test_discount_rate_terms_boundaries(rate, expected):
    owner = make_owner()
    r = client.post("/api/clients",
                    json={"name": "値引き率",
                          "terms": terms(allow_discount=True,
                                         discount_max_rate_percent=rate)},
                    headers=owner["headers"])
    assert r.status_code == expected


@pytest.mark.parametrize("yen,expected", [
    (-1, 422), (0, 201), (99_999_999, 201), (100_000_000, 422),
])
def test_discount_yen_terms_boundaries(yen, expected):
    owner = make_owner()
    r = client.post("/api/clients",
                    json={"name": "値引き額",
                          "terms": terms(allow_discount=True,
                                         discount_max_yen=yen)},
                    headers=owner["headers"])
    assert r.status_code == expected


# ---------- 日付 ----------

@pytest.mark.parametrize("period,expected", [
    (("2028-02-29", "2028-02-29"), 201),   # うるう年の2/29、1日だけ
    (("2026-02-29", "2026-02-29"), 422),   # 平年の2/29はない
    (("2028-02-28", "2028-03-01"), 201),   # うるう日をまたぐ
    (("2026-01-31", "2026-02-01"), 201),   # 月末をまたぐ
    (("2026-12-31", "2027-01-01"), 201),   # 年をまたぐ
    (("2026-04-30", "2026-04-30"), 201),   # 30日の月の月末
    (("2026-04-31", "2026-04-31"), 422),   # 4/31はない
    (("0001-01-01", "0001-01-01"), 201),   # 日付の下限
    (("9999-12-31", "9999-12-31"), 201),   # 日付の上限
])
def test_period_date_boundaries(period, expected):
    _owner, cid, agent = setup()
    r = submit(agent, cid, _key("date"), period=period)
    assert r.status_code == expected, r.text


def test_due_date_before_period_end_is_accepted():
    # 期日が対象期間より前でも、規則がないので受け付ける（仕様として明記）
    _owner, cid, agent = setup()
    inv = submit_ok(agent, cid, _key("due-early"),
                    period=("2027-06-01", "2027-06-30"), due="2027-05-31")
    assert inv["status"] == "pending"


@pytest.mark.parametrize("due_offset,overdue", [(-1, True), (0, False),
                                                (1, False)])
def test_overdue_boundary_around_today(due_offset, overdue):
    owner, cid, agent = setup()
    due = str(date.today() + timedelta(days=due_offset))
    issued = issue(owner, agent, cid, _key("overdue"), due=due,
                   period=_unique_period())
    assert issued["overdue"] is overdue


@pytest.mark.parametrize("period,verdict", [
    (("2026-12-20", "2026-12-31"), "要確認"),  # 端点が一致すると重なる
    (("2026-12-21", "2026-12-31"), "PASS"),   # 1日空けば重ならない
    (("2026-11-20", "2026-12-10"), "要確認"),  # 前側の端点一致
    (("2026-11-20", "2026-12-09"), "PASS"),
    (("2026-12-15", "2026-12-15"), "要確認"),  # 期間内の1日
])
def test_period_overlap_endpoint_boundaries(period, verdict):
    _owner, cid, agent = setup()
    submit_ok(agent, cid, _key("overlap-first"),
              period=("2026-12-10", "2026-12-20"))
    inv = submit_ok(agent, cid, _key("overlap-second"), period=period)
    assert inv["verdict"] == verdict


def test_terms_valid_period_single_day_boundaries():
    client_terms = terms([item(valid_from="2026-12-15",
                               valid_to="2026-12-15")])
    _owner, cid, agent = setup(client_terms=client_terms)
    inv = submit_ok(agent, cid, _key("valid-exact"),
                    period=("2026-12-15", "2026-12-15"))
    assert inv["verdict"] == "PASS"
    inv = submit_ok(agent, cid, _key("valid-before"),
                    period=("2026-12-14", "2026-12-14"))
    assert inv["verdict"] == "要確認"
    inv = submit_ok(agent, cid, _key("valid-after"),
                    period=("2026-12-16", "2026-12-16"))
    assert inv["verdict"] == "要確認"


# ---------- 催促の間隔・回数 ----------

@pytest.mark.parametrize("scheduled_for,expected", [
    ("2027-01-27", 422), ("2027-01-28", 201), ("2027-01-29", 422),
    ("2027-01-31", 422),  # 期日当日は作れない
    ("2027-02-02", 422), ("2027-02-03", 201), ("2027-02-04", 422),
    ("2027-02-09", 422), ("2027-02-10", 201), ("2027-02-11", 422),
])
def test_reminder_schedule_boundaries(scheduled_for, expected):
    owner, cid, agent = setup()
    issued = issue(owner, agent, cid, _key("rem-sched"), due="2027-01-31",
                   period=_unique_period())
    r = client.post("/api/agent/reminders",
                    json={"invoice_id": issued["id"], "body": "催促です",
                          "scheduled_for": scheduled_for},
                    headers=agent["headers"])
    assert r.status_code == expected


def test_reminder_third_is_allowed_fourth_is_429():
    owner, cid, agent = setup()
    issued = issue(owner, agent, cid, _key("rem-count"), due="2027-01-31",
                   period=_unique_period())
    for scheduled_for in ("2027-01-28", "2027-02-03", "2027-02-10"):
        r = client.post("/api/agent/reminders",
                        json={"invoice_id": issued["id"], "body": "催促です",
                              "scheduled_for": scheduled_for},
                        headers=agent["headers"])
        assert r.status_code == 201
    r = client.post("/api/agent/reminders",
                    json={"invoice_id": issued["id"], "body": "催促です",
                          "scheduled_for": "2027-01-28"},
                    headers=agent["headers"])
    assert r.status_code == 429


# ---------- 文字列長 ----------

@pytest.mark.parametrize("length,expected", [(99, 201), (100, 201), (101, 422)])
def test_client_name_length_boundaries(length, expected):
    owner = make_owner()
    r = client.post("/api/clients", json={"name": "あ" * length},
                    headers=owner["headers"])
    assert r.status_code == expected


@pytest.mark.parametrize("length,expected", [(100, 201), (101, 422)])
def test_agent_name_length_boundaries(length, expected):
    owner = make_owner()
    r = client.post("/api/agents", json={"name": "あ" * length},
                    headers=owner["headers"])
    assert r.status_code == expected


@pytest.mark.parametrize("length,expected", [(63, 201), (64, 201), (65, 422)])
def test_terms_item_code_length_boundaries(length, expected):
    owner = make_owner()
    r = client.post("/api/clients",
                    json={"name": "品目長",
                          "terms": terms([item(code="A" * length)])},
                    headers=owner["headers"])
    assert r.status_code == expected


@pytest.mark.parametrize("length,expected", [(127, 201), (128, 201), (129, 422)])
def test_idempotency_key_length_boundaries(length, expected):
    _owner, cid, agent = setup()
    r = submit(agent, cid, "k" * length, period=_unique_period())
    assert r.status_code == expected


@pytest.mark.parametrize("length,expected", [(64, 404), (65, 422)])
def test_proposal_group_id_length_boundaries(length, expected):
    _owner, cid, agent = setup()
    r = submit(agent, cid, _key("group-len"), group="g" * length,
               period=_unique_period())
    assert r.status_code == expected


@pytest.mark.parametrize("length,expected", [(499, 200), (500, 200), (501, 422)])
def test_reason_length_boundaries(length, expected):
    owner, cid, agent = setup()
    inv = submit_ok(agent, cid, _key("reason-len"), period=_unique_period())
    r = client.post(f"/api/invoices/{inv['id']}/return",
                    json={"reason": "あ" * length}, headers=owner["headers"])
    assert r.status_code == expected


@pytest.mark.parametrize("length,expected", [(500, 200), (501, 422)])
def test_approve_and_diff_reason_length_boundaries(length, expected):
    owner, cid, agent = setup()
    inv = submit_ok(agent, cid, _key("approve-reason-len"),
                    period=_unique_period())
    r = client.post(f"/api/invoices/{inv['id']}/approve",
                    json={"reason": "あ" * length}, headers=owner["headers"])
    assert r.status_code == expected
    if expected == 200:
        r = client.post(f"/api/invoices/{inv['id']}/payment",
                        json={"amount_yen": 1, "paid_date": "2027-02-01",
                              "diff_reason": "あ" * length},
                        headers=owner["headers"])
        assert r.status_code == 200


@pytest.mark.parametrize("length,expected", [(1999, 201), (2000, 201),
                                             (2001, 422)])
def test_reminder_body_length_boundaries(length, expected):
    owner, cid, agent = setup()
    issued = issue(owner, agent, cid, _key("rem-len"), due="2027-01-31",
                   period=_unique_period())
    r = client.post("/api/agent/reminders",
                    json={"invoice_id": issued["id"], "body": "あ" * length,
                          "scheduled_for": "2027-01-28"},
                    headers=agent["headers"])
    assert r.status_code == expected


def test_login_email_and_password_length_boundaries():
    owner = make_owner()
    email_255 = "a" * 243 + "@example.com"
    assert len(email_255) == 255
    # 255文字は形式として受け付け、存在しないので401。256文字は422
    assert client.post("/api/login", json={"email": email_255,
                                           "password": "x"}).status_code == 401
    assert client.post("/api/login", json={"email": "a" + email_255,
                                           "password": "x"}).status_code == 422
    # パスワード1024文字は受け付け（誤りなので401）、1025文字は422
    assert client.post("/api/login", json={"email": owner["email"],
                                           "password": "x" * 1024}).status_code == 401
    assert client.post("/api/login", json={"email": owner["email"],
                                           "password": "x" * 1025}).status_code == 422
