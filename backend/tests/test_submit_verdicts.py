"""請求案の提出と検品の全判定（FR-03）。

税率、端数、数量、未知コード、単価・税率・申告合計の違い、値引き、
有効期間、数量上限と累計、期間の重なり、明細数、金額上限など。
"""
import pytest

from .helpers import (item, line, make_client, make_owner, make_agent,
                      reason_codes, setup, submit, submit_ok, terms)


# ---------- 税率と端数 ----------

@pytest.mark.parametrize("rate,expected_tax,expected_total", [
    (0, 0, 50000), (8, 4000, 54000), (10, 5000, 55000)])
def test_pass_for_each_tax_rate(rate, expected_tax, expected_total):
    owner, cid, agent = setup(client_terms=terms([item(rate=rate)]))
    inv = submit_ok(agent, cid, f"tax-{rate}", lines=[line(rate=rate)])
    assert inv["verdict"] == "PASS"
    assert inv["subtotal_yen"] == 50000
    assert inv["tax_yen"] == expected_tax
    assert inv["total_yen"] == expected_total


def test_mixed_tax_rates_pass_and_tax_grouped_by_rate():
    client_terms = terms([item(code="A", price=1000, rate=8),
                          item(code="B", price=2000, rate=10),
                          item(code="C", price=3000, rate=0)])
    _owner, cid, agent = setup(client_terms=client_terms)
    lines = [line(code="A", qty="3", price=1000, rate=8),    # 3,000 + 税240
             line(code="B", qty="2", price=2000, rate=10),   # 4,000 + 税400
             line(code="C", qty="1", price=3000, rate=0)]    # 3,000 + 税0
    inv = submit_ok(agent, cid, "mixed-tax", lines=lines)
    assert inv["verdict"] == "PASS"
    assert inv["subtotal_yen"] == 10000
    assert inv["tax_yen"] == 640
    assert inv["total_yen"] == 10640


def test_tax_truncated_per_rate_not_per_line():
    # 税率8%の明細が2件、各小計15円。明細ごとだと税1円+1円=2円、
    # 税率ごとにまとめると小計30円の8% = 2.4円 → 切り捨て2円（同じ）。
    # 小計19円×2件なら明細ごと1+1=2円、まとめて38円の8%=3.04→3円で差が出る。
    client_terms = terms([item(code="A", price=19, rate=8, limit=None)])
    _owner, cid, agent = setup(client_terms=client_terms)
    lines = [line(code="A", qty="1", price=19, rate=8),
             line(code="A", qty="1", price=19, rate=8)]
    inv = submit_ok(agent, cid, "tax-grouping", lines=lines)
    assert inv["verdict"] == "PASS"
    assert inv["subtotal_yen"] == 38 and inv["tax_yen"] == 3
    assert inv["total_yen"] == 41


def test_line_subtotal_truncated_below_one_yen():
    client_terms = terms([item(price=333, limit=None)])
    _owner, cid, agent = setup(client_terms=client_terms)
    # 1.5 × 333 = 499.5 → 小計499円、税49円、合計548円
    inv = submit_ok(agent, cid, "truncate-line",
                    lines=[line(qty="1.5", price=333)])
    assert inv["verdict"] == "PASS"
    assert inv["subtotal_yen"] == 499 and inv["tax_yen"] == 49
    assert inv["total_yen"] == 548


def test_decimal_quantity_two_places_passes():
    _owner, cid, agent = setup()
    inv = submit_ok(agent, cid, "qty-decimal", lines=[line(qty="0.01")])
    assert inv["verdict"] == "PASS" and inv["total_yen"] == 55


# ---------- 数量の不正入力 ----------

@pytest.mark.parametrize("qty", ["0", "0.00", "-1", "-0.5", "1.234", "0.001",
                                 "abc", "", "1,000", "NaN", "Infinity",
                                 "-Infinity"])
def test_invalid_quantity_is_422(qty):
    _owner, cid, agent = setup()
    r = submit(agent, cid, f"qty-{qty!r}", lines=[line(qty=qty)], claimed=55000)
    assert r.status_code == 422, r.text


def test_quantity_as_number_not_string_is_422():
    _owner, cid, agent = setup()
    body_line = {"item_code": "WORK", "quantity": 10,
                 "unit_price_yen": 5000, "tax_rate": 10}
    r = submit(agent, cid, "qty-number", lines=[body_line], claimed=55000)
    assert r.status_code == 422


# ---------- FAILになる違い ----------

def test_unit_price_higher_is_fail_and_caught():
    _owner, cid, agent = setup()
    inv = submit_ok(agent, cid, "price-high", lines=[line(price=5500)])
    assert inv["verdict"] == "FAIL" and inv["status"] == "returned"
    assert inv["caught_yen"] == 5000  # (5,500-5,000) × 10
    assert "unit_price_mismatch" in reason_codes(inv)


def test_unit_price_lower_is_fail_but_caught_zero():
    _owner, cid, agent = setup()
    inv = submit_ok(agent, cid, "price-low", lines=[line(price=4500)])
    assert inv["verdict"] == "FAIL"
    assert inv["caught_yen"] == 0
    assert "unit_price_mismatch" in reason_codes(inv)


def test_tax_rate_mismatch_is_fail():
    _owner, cid, agent = setup()  # 契約は10%
    inv = submit_ok(agent, cid, "rate-mismatch", lines=[line(rate=8)])
    assert inv["verdict"] == "FAIL"
    assert "tax_rate_mismatch" in reason_codes(inv)


@pytest.mark.parametrize("rate", [5, -10, 100])
def test_invalid_tax_rate_is_fail(rate):
    _owner, cid, agent = setup()
    inv = submit_ok(agent, cid, f"rate-invalid-{rate}",
                    lines=[line(rate=rate)], claimed=50000)
    assert inv["verdict"] == "FAIL"
    assert "invalid_tax_rate" in reason_codes(inv)


def test_claimed_total_mismatch_is_fail():
    _owner, cid, agent = setup()
    inv = submit_ok(agent, cid, "claimed-mismatch", claimed=54999)
    assert inv["verdict"] == "FAIL"
    assert "claimed_total_mismatch" in reason_codes(inv)
    assert inv["total_yen"] == 55000 and inv["claimed_total_yen"] == 54999


def test_claimed_total_inflated_does_not_inflate_caught():
    _owner, cid, agent = setup()
    inv = submit_ok(agent, cid, "claimed-inflated",
                    lines=[line(price=5500)], claimed=9_999_999)
    assert inv["verdict"] == "FAIL" and inv["caught_yen"] == 5000


# ---------- 要確認になるもの ----------

def test_unknown_item_code_is_warn():
    _owner, cid, agent = setup()
    inv = submit_ok(agent, cid, "unknown-code", lines=[line(code="NOPE")])
    assert inv["verdict"] == "要確認" and inv["status"] == "pending"
    assert "unknown_item_code" in reason_codes(inv)


def test_empty_item_code_is_warn():
    _owner, cid, agent = setup()
    inv = submit_ok(agent, cid, "empty-code", lines=[line(code="")])
    assert inv["verdict"] == "要確認"


def test_no_confirmed_terms_at_all_is_warn():
    owner = make_owner()
    cid = make_client(owner, None)  # 契約条件なし
    agent = make_agent(owner)
    inv = submit_ok(agent, cid, "no-terms")
    assert inv["verdict"] == "要確認"


def test_discount_without_terms_provision_is_warn():
    _owner, cid, agent = setup()  # allow_discount=False
    lines = [line(), line(code="DISC", qty="1", price=-1000)]
    inv = submit_ok(agent, cid, "discount-no-provision", lines=lines)
    assert inv["verdict"] == "要確認"
    assert "discount_not_in_terms" in reason_codes(inv)


def test_discount_with_terms_provision_passes():
    client_terms = terms([item(), item(code="DISC", price=-1000, limit=None)],
                         allow_discount=True)
    _owner, cid, agent = setup(client_terms=client_terms)
    lines = [line(), line(code="DISC", qty="1", price=-1000)]
    inv = submit_ok(agent, cid, "discount-with-provision", lines=lines)
    assert inv["verdict"] == "PASS"
    assert inv["subtotal_yen"] == 49000 and inv["total_yen"] == 53900


def test_discount_provision_unknown_discount_code_passes():
    # 値引きの定めがあれば、値引き品目の登録がなくてもPASS
    client_terms = terms([item()], allow_discount=True)
    _owner, cid, agent = setup(client_terms=client_terms)
    lines = [line(), line(code="DISC", qty="1", price=-1000)]
    inv = submit_ok(agent, cid, "discount-unknown-code", lines=lines)
    assert inv["verdict"] == "PASS"
    assert "unknown_item_code" not in reason_codes(inv)


def test_discount_within_rate_and_yen_limits_passes():
    client_terms = terms([item()], discount_max_rate_percent="10",
                         discount_max_yen=5000)
    _owner, cid, agent = setup(client_terms=client_terms)
    lines = [line(), line(code="DISC", qty="1", price=-5000)]  # 税抜の10%
    inv = submit_ok(agent, cid, "discount-within-limits", lines=lines)
    assert inv["verdict"] == "PASS"


def test_discount_over_rate_limit_is_fail():
    client_terms = terms([item()], discount_max_rate_percent="5")
    _owner, cid, agent = setup(client_terms=client_terms)
    lines = [line(), line(code="DISC", qty="1", price=-5000)]  # 10% > 5%
    inv = submit_ok(agent, cid, "discount-over-rate", lines=lines)
    assert inv["verdict"] == "FAIL" and inv["status"] == "returned"
    assert "discount_limit_exceeded" in reason_codes(inv)


def test_discount_over_yen_limit_is_fail():
    client_terms = terms([item()], discount_max_yen=999)
    _owner, cid, agent = setup(client_terms=client_terms)
    lines = [line(), line(code="DISC", qty="1", price=-1000)]
    inv = submit_ok(agent, cid, "discount-over-yen", lines=lines)
    assert inv["verdict"] == "FAIL"
    assert "discount_limit_exceeded" in reason_codes(inv)


def test_negative_only_total_is_fail_and_not_approvable():
    client_terms = terms([item()], allow_discount=True)
    owner, cid, agent = setup(client_terms=client_terms)
    lines = [line(code="DISC", qty="1", price=-1000)]
    inv = submit_ok(agent, cid, "negative-only", lines=lines)
    assert inv["verdict"] == "FAIL" and inv["total_yen"] < 0
    assert "non_positive_total" in reason_codes(inv)
    from .helpers import approve
    assert approve(owner, inv["id"]).status_code == 422


def test_zero_total_is_fail():
    _owner, cid, agent = setup(client_terms=terms([item(price=0)]))
    inv = submit_ok(agent, cid, "zero-total", lines=[line(price=0)])
    assert inv["verdict"] == "FAIL" and inv["total_yen"] == 0
    assert "non_positive_total" in reason_codes(inv)


# ---------- 有効期間 ----------

def _setup_with_valid_period():
    client_terms = terms([item(valid_from="2026-04-01", valid_to="2027-03-31")])
    return setup(client_terms=client_terms)


def test_period_inside_valid_range_passes():
    _owner, cid, agent = _setup_with_valid_period()
    inv = submit_ok(agent, cid, "valid-inside",
                    period=("2026-12-01", "2026-12-31"))
    assert inv["verdict"] == "PASS"


def test_period_exactly_on_valid_boundaries_passes():
    _owner, cid, agent = _setup_with_valid_period()
    inv = submit_ok(agent, cid, "valid-boundary",
                    period=("2026-04-01", "2027-03-31"))
    assert inv["verdict"] == "PASS"


def test_period_before_valid_from_is_warn():
    _owner, cid, agent = _setup_with_valid_period()
    inv = submit_ok(agent, cid, "valid-before",
                    period=("2026-03-01", "2026-03-31"))
    assert inv["verdict"] == "要確認"
    assert "period_before_terms" in reason_codes(inv)


def test_period_starting_day_before_valid_from_is_warn():
    _owner, cid, agent = _setup_with_valid_period()
    inv = submit_ok(agent, cid, "valid-before-1day",
                    period=("2026-03-31", "2026-04-30"))
    assert inv["verdict"] == "要確認"
    assert "period_before_terms" in reason_codes(inv)


def test_period_after_valid_to_is_warn():
    _owner, cid, agent = _setup_with_valid_period()
    inv = submit_ok(agent, cid, "valid-after",
                    period=("2027-04-01", "2027-04-30"))
    assert inv["verdict"] == "要確認"
    assert "period_after_terms" in reason_codes(inv)


def test_period_ending_day_after_valid_to_is_warn():
    _owner, cid, agent = _setup_with_valid_period()
    inv = submit_ok(agent, cid, "valid-after-1day",
                    period=("2027-03-01", "2027-04-01"))
    assert inv["verdict"] == "要確認"
    assert "period_after_terms" in reason_codes(inv)


# ---------- 数量上限・累計・分割・重なり ----------

def test_quantity_exactly_at_limit_passes():
    _owner, cid, agent = setup()  # 上限100
    inv = submit_ok(agent, cid, "qty-at-limit", lines=[line(qty="100")])
    assert inv["verdict"] == "PASS"


def test_quantity_over_limit_is_warn():
    _owner, cid, agent = setup()
    inv = submit_ok(agent, cid, "qty-over-limit", lines=[line(qty="100.01")])
    assert inv["verdict"] == "要確認"
    assert "quantity_limit_exceeded" in reason_codes(inv)


def test_quantity_limit_sums_lines_in_one_invoice():
    _owner, cid, agent = setup()
    lines = [line(qty="60"), line(qty="41")]
    inv = submit_ok(agent, cid, "qty-sum-lines", lines=lines)
    assert inv["verdict"] == "要確認"
    assert "quantity_limit_exceeded" in reason_codes(inv)


def test_no_quantity_limit_means_unlimited():
    _owner, cid, agent = setup(client_terms=terms([item(limit=None)]))
    inv = submit_ok(agent, cid, "qty-unlimited", lines=[line(qty="10000")])
    # 合計は上限内（5,000×10,000=5,000万円、税込み5,500万円）
    assert inv["verdict"] == "PASS"


def test_split_invoices_cumulative_exactly_at_limit_no_limit_reason():
    _owner, cid, agent = setup()
    submit_ok(agent, cid, "split-1", lines=[line(qty="60")])
    inv = submit_ok(agent, cid, "split-2", lines=[line(qty="40")])
    # 期間が重なるので要確認にはなるが、上限超過の理由は付かない
    assert inv["verdict"] == "要確認"
    assert "period_overlap" in reason_codes(inv)
    assert "quantity_limit_exceeded" not in reason_codes(inv)


def test_split_invoices_cumulative_over_limit_is_warn():
    _owner, cid, agent = setup()
    submit_ok(agent, cid, "split-over-1", lines=[line(qty="60")])
    inv = submit_ok(agent, cid, "split-over-2", lines=[line(qty="40.01")])
    assert inv["verdict"] == "要確認"
    assert "quantity_limit_exceeded" in reason_codes(inv)


def test_period_overlap_same_item_is_warn():
    _owner, cid, agent = setup()
    submit_ok(agent, cid, "overlap-1", period=("2026-12-01", "2026-12-31"))
    inv = submit_ok(agent, cid, "overlap-2", period=("2026-12-15", "2027-01-15"))
    assert inv["verdict"] == "要確認"
    assert "period_overlap" in reason_codes(inv)


def test_adjacent_periods_do_not_overlap():
    _owner, cid, agent = setup()
    submit_ok(agent, cid, "adjacent-1", period=("2026-11-01", "2026-11-30"))
    inv = submit_ok(agent, cid, "adjacent-2", period=("2026-12-01", "2026-12-31"))
    assert inv["verdict"] == "PASS"


def test_same_period_different_item_does_not_overlap():
    client_terms = terms([item(code="A"), item(code="B")])
    _owner, cid, agent = setup(client_terms=client_terms)
    submit_ok(agent, cid, "diff-item-1", lines=[line(code="A")])
    inv = submit_ok(agent, cid, "diff-item-2", lines=[line(code="B")])
    assert inv["verdict"] == "PASS"


def test_returned_fail_does_not_cause_overlap():
    _owner, cid, agent = setup()
    failed = submit_ok(agent, cid, "returned-1", lines=[line(price=5500)])
    assert failed["status"] == "returned"
    inv = submit_ok(agent, cid, "returned-2")
    assert inv["verdict"] == "PASS"


def test_other_client_same_period_does_not_overlap():
    owner, cid, agent = setup()
    submit_ok(agent, cid, "other-client-1")
    cid2 = make_client(owner, terms(), name="別の取引先")
    inv = submit_ok(agent, cid2, "other-client-2")
    assert inv["verdict"] == "PASS"


# ---------- 明細数・金額上限・期間・取引先 ----------

def test_zero_lines_is_422():
    _owner, cid, agent = setup()
    r = submit(agent, cid, "zero-lines", lines=[], claimed=0)
    assert r.status_code == 422


def test_fifty_lines_passes():
    _owner, cid, agent = setup()
    lines = [line(qty="1") for _ in range(50)]  # 合計数量50 ≤ 上限100
    inv = submit_ok(agent, cid, "fifty-lines", lines=lines)
    assert inv["verdict"] == "PASS" and inv["total_yen"] == 275000


def test_fifty_one_lines_is_422():
    _owner, cid, agent = setup()
    lines = [line(qty="1") for _ in range(51)]
    r = submit(agent, cid, "fifty-one-lines", lines=lines)
    assert r.status_code == 422


@pytest.mark.parametrize("claimed", [100_000_000, 100_000_001, -100_000_000])
def test_claimed_total_at_or_over_limit_is_422(claimed):
    _owner, cid, agent = setup()
    assert submit(agent, cid, f"claimed-limit-{claimed}",
                  claimed=claimed).status_code == 422


@pytest.mark.parametrize("price", [100_000_000, -100_000_000])
def test_unit_price_at_or_over_limit_is_422(price):
    _owner, cid, agent = setup()
    r = submit(agent, cid, f"price-limit-{price}",
               lines=[line(price=price)], claimed=0)
    assert r.status_code == 422


def test_computed_total_over_limit_is_422():
    # 単価と申告は上限内でも、数量が大きく再計算合計が1億円以上なら受け付けない
    _owner, cid, agent = setup(client_terms=terms([item(limit=None)]))
    r = submit(agent, cid, "computed-over", lines=[line(qty="20000")],
               claimed=55000)
    assert r.status_code == 422


def test_huge_quantity_is_422_not_500():
    _owner, cid, agent = setup(client_terms=terms([item(limit=None)]))
    r = submit(agent, cid, "huge-qty",
               lines=[line(qty="99999999999999999999")], claimed=55000)
    assert r.status_code == 422


def test_reversed_period_is_422():
    _owner, cid, agent = setup()
    r = submit(agent, cid, "reversed-period",
               period=("2026-12-31", "2026-12-01"))
    assert r.status_code == 422


def test_same_day_period_passes():
    _owner, cid, agent = setup()
    inv = submit_ok(agent, cid, "same-day-period",
                    period=("2026-12-01", "2026-12-01"))
    assert inv["verdict"] == "PASS"


def test_nonexistent_client_is_404():
    _owner, _cid, agent = setup()
    assert submit(agent, 999999999, "no-client").status_code == 404


def test_other_users_client_is_404():
    _owner, _cid, agent = setup()
    other = make_owner()
    other_cid = make_client(other, terms())
    assert submit(agent, other_cid, "other-users-client").status_code == 404


@pytest.mark.parametrize("extra_body", [
    {"period_start": "2026-13-01"},
    {"due_date": "not-a-date"},
    {"idempotency_key": ""},
    {"claimed_total_yen": "not-a-number"},
])
def test_malformed_submit_body_is_422(extra_body):
    _owner, cid, agent = setup()
    from .helpers import client
    body = {"client_id": cid, "lines": [line()], "claimed_total_yen": 55000,
            "period_start": "2026-12-01", "period_end": "2026-12-31",
            "due_date": "2027-01-31", "idempotency_key": "malformed"}
    body.update(extra_body)
    r = client.post("/api/agent/invoices", json=body, headers=agent["headers"])
    assert r.status_code == 422
