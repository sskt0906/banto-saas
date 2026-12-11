"""検品の純粋関数の追加テスト（税率・値引き・有効期間・不正入力など）。"""
from datetime import date
from decimal import Decimal

import pytest

from app.checker import check_invoice

START, END = date(2026, 12, 1), date(2026, 12, 31)


def term_item(code="WORK", price=5000, limit="100", rate=10,
              valid_from=None, valid_to=None):
    return {"item_code": code, "unit_price_yen": price,
            "quantity_limit": limit, "tax_rate": rate,
            "valid_from": valid_from, "valid_to": valid_to}


def make_terms(items=None, allow_discount=False, **kw):
    return {"items": items if items is not None else [term_item()],
            "allow_discount": allow_discount, **kw}


def line(code="WORK", qty="10", price=5000, rate=10):
    return {"item_code": code, "quantity": qty,
            "unit_price_yen": price, "tax_rate": rate}


def codes(result):
    return [r["code"] for r in result["reasons"]]


@pytest.mark.parametrize("rate,total", [(0, 50000), (8, 54000), (10, 55000)])
def test_each_tax_rate_passes(rate, total):
    result = check_invoice([line(rate=rate)], total,
                           make_terms([term_item(rate=rate)]), START, END)
    assert result["verdict"] == "PASS" and result["total_yen"] == total


def test_mixed_tax_rates():
    terms = make_terms([term_item(code="A", price=1000, rate=8),
                        term_item(code="B", price=2000, rate=10),
                        term_item(code="C", price=3000, rate=0)])
    lines = [line(code="A", qty="3", price=1000, rate=8),
             line(code="B", qty="2", price=2000, rate=10),
             line(code="C", qty="1", price=3000, rate=0)]
    result = check_invoice(lines, 10640, terms, START, END)
    assert result["verdict"] == "PASS"
    assert result["subtotal_yen"] == 10000 and result["tax_yen"] == 640


def test_tax_truncated_per_rate_group():
    terms = make_terms([term_item(code="A", price=19, rate=8, limit=None)])
    lines = [line(code="A", qty="1", price=19, rate=8),
             line(code="A", qty="1", price=19, rate=8)]
    result = check_invoice(lines, 41, terms, START, END)
    assert result["tax_yen"] == 3  # 38円の8% = 3.04円 → 3円


def test_discount_without_provision_is_warn():
    lines = [line(), line(code="DISC", qty="1", price=-1000)]
    result = check_invoice(lines, 53900, make_terms(), START, END)
    assert result["verdict"] == "要確認"
    assert "discount_not_in_terms" in codes(result)


def test_discount_with_provision_and_term_item_passes():
    terms = make_terms([term_item(),
                        term_item(code="DISC", price=-1000, limit=None)],
                       allow_discount=True)
    lines = [line(), line(code="DISC", qty="1", price=-1000)]
    result = check_invoice(lines, 53900, terms, START, END)
    assert result["verdict"] == "PASS" and result["total_yen"] == 53900


def test_valid_period_boundaries_pass():
    terms = make_terms([term_item(valid_from="2026-12-01",
                                  valid_to="2026-12-31")])
    result = check_invoice([line()], 55000, terms, START, END)
    assert result["verdict"] == "PASS"


def test_period_before_and_after_valid_range_is_warn():
    terms = make_terms([term_item(valid_from="2026-04-01",
                                  valid_to="2027-03-31")])
    before = check_invoice([line()], 55000, terms,
                           date(2026, 3, 1), date(2026, 3, 31))
    assert before["verdict"] == "要確認"
    assert "period_before_terms" in codes(before)
    after = check_invoice([line()], 55000, terms,
                          date(2027, 4, 1), date(2027, 4, 30))
    assert after["verdict"] == "要確認"
    assert "period_after_terms" in codes(after)


def test_invalid_terms_period_is_warn_not_exception():
    terms = make_terms([term_item(valid_from="garbage")])
    result = check_invoice([line()], 55000, terms, START, END)
    assert result["verdict"] == "要確認"
    assert "invalid_terms_period" in codes(result)


@pytest.mark.parametrize("qty", ["0", "-1", "abc", "", None, "NaN", "Infinity"])
def test_invalid_quantity_is_fail(qty):
    result = check_invoice([line(qty=qty)], 0, make_terms(), START, END)
    assert result["verdict"] == "FAIL"
    assert "invalid_quantity" in codes(result)


@pytest.mark.parametrize("price", [5000.0, "5000", True, None])
def test_invalid_price_is_fail(price):
    result = check_invoice([line(price=price)], 0, make_terms(), START, END)
    assert result["verdict"] == "FAIL"
    assert "invalid_price" in codes(result)


@pytest.mark.parametrize("rate", [5, -10, "10", None])
def test_invalid_tax_rate_is_fail(rate):
    result = check_invoice([line(rate=rate)], 50000, make_terms(), START, END)
    assert result["verdict"] == "FAIL"
    assert "invalid_tax_rate" in codes(result)


def test_cheaper_unit_price_caught_is_zero():
    result = check_invoice([line(price=4500)], 49500, make_terms(), START, END)
    assert result["verdict"] == "FAIL" and result["caught_yen"] == 0


def test_caught_truncated_with_decimal_quantity():
    # 単価差333円 × 数量1.5 = 499.5円 → 切り捨て499円
    terms = make_terms([term_item(price=4667)])
    result = check_invoice([line(qty="1.5", price=5000)], 8250,
                           terms, START, END)
    assert result["verdict"] == "FAIL" and result["caught_yen"] == 499


def test_fail_takes_precedence_over_warn():
    lines = [line(price=5500), line(code="UNKNOWN", qty="1")]
    result = check_invoice(lines, 66000, make_terms(), START, END)
    assert result["verdict"] == "FAIL"


def test_quantity_exactly_at_limit_passes():
    result = check_invoice([line(qty="100")], 550000, make_terms(), START, END)
    assert result["verdict"] == "PASS"


def test_quantity_over_limit_is_warn():
    result = check_invoice([line(qty="100.01")], 550055,
                           make_terms(), START, END)
    assert result["verdict"] == "要確認"
    assert "quantity_limit_exceeded" in codes(result)


def test_cumulative_quantity_exactly_at_limit_passes():
    result = check_invoice([line(qty="10")], 55000, make_terms(), START, END,
                           existing_quantities={"WORK": Decimal("90")})
    assert result["verdict"] == "PASS"


def test_no_terms_items_is_warn():
    result = check_invoice([line()], 55000, {"items": []}, START, END)
    assert result["verdict"] == "要確認"
    assert "unknown_item_code" in codes(result)


def test_none_terms_is_warn():
    result = check_invoice([line()], 55000, None, START, END)
    assert result["verdict"] == "要確認"


def test_empty_lines_claimed_zero_is_fail_at_checker_level():
    # 明細0件の拒否はAPI側（min_length=1）の担当。関数でも合計0はFAIL。
    result = check_invoice([], 0, make_terms(), START, END)
    assert result["total_yen"] == 0 and result["verdict"] == "FAIL"
    assert "non_positive_total" in codes(result)


def test_discount_provision_without_item_registration_passes():
    lines = [line(), line(code="DISC", qty="1", price=-1000)]
    result = check_invoice(lines, 53900, make_terms(allow_discount=True), START, END)
    assert result["verdict"] == "PASS"


def test_discount_over_limits_is_fail():
    lines = [line(), line(code="DISC", qty="1", price=-6000)]
    by_rate = check_invoice(lines, 48400,
                            make_terms(discount_max_rate_percent="10"), START, END)
    assert by_rate["verdict"] == "FAIL"
    assert "discount_limit_exceeded" in codes(by_rate)
    by_yen = check_invoice(lines, 48400,
                           make_terms(discount_max_yen=5000), START, END)
    assert by_yen["verdict"] == "FAIL"
    assert "discount_limit_exceeded" in codes(by_yen)


def test_non_positive_total_is_fail():
    lines = [line(code="DISC", qty="1", price=-1000)]
    result = check_invoice(lines, -1100, make_terms(allow_discount=True), START, END)
    assert result["verdict"] == "FAIL"
    assert "non_positive_total" in codes(result)
