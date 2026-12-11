from datetime import date

from app.checker import check_invoice

TERMS = {"items": [{"item_code": "WORK", "unit_price_yen": 5000,
                    "quantity_limit": "100", "tax_rate": 10,
                    "valid_from": None, "valid_to": None}],
         "allow_discount": False}
START, END = date(2026, 12, 1), date(2026, 12, 31)


def line(price=5000, qty="10", code="WORK", rate=10):
    return {"item_code": code, "quantity": qty, "unit_price_yen": price, "tax_rate": rate}


def test_pass():
    r = check_invoice([line()], 55000, TERMS, START, END)
    assert r["verdict"] == "PASS" and r["total_yen"] == 55000 and r["caught_yen"] == 0


def test_unit_price_fail_and_caught_from_price_diff():
    r = check_invoice([line(price=5500)], 60500, TERMS, START, END)
    assert r["verdict"] == "FAIL" and r["caught_yen"] == 5000


def test_caught_not_inflated_by_claimed_total():
    r = check_invoice([line(price=5500)], 999999, TERMS, START, END)
    assert r["verdict"] == "FAIL" and r["caught_yen"] == 5000


def test_unknown_code_is_warn():
    r = check_invoice([line(code="UNKNOWN")], 55000, TERMS, START, END)
    assert r["verdict"] == "要確認"


def test_claimed_total_mismatch_fail():
    r = check_invoice([line()], 54000, TERMS, START, END)
    assert r["verdict"] == "FAIL"


def test_tax_truncation_and_decimal_quantity():
    # 数量1.25 × 5000 = 6250、税625、合計6875
    r = check_invoice([line(qty="1.25")], 6875, TERMS, START, END)
    assert r["verdict"] == "PASS" and r["subtotal_yen"] == 6250 and r["tax_yen"] == 625
    # 小計の円未満切り捨て: 0.01 × 5000 = 50
    r2 = check_invoice([line(qty="0.01")], 55, TERMS, START, END)
    assert r2["subtotal_yen"] == 50 and r2["total_yen"] == 55


def test_cumulative_quantity_limit_is_warn():
    from decimal import Decimal
    r = check_invoice([line(qty="10")], 55000, TERMS, START, END,
                      existing_quantities={"WORK": Decimal("95")})
    assert r["verdict"] == "要確認"


def test_overlap_is_warn():
    r = check_invoice([line()], 55000, TERMS, START, END, has_overlap=True)
    assert r["verdict"] == "要確認"


def test_tax_rate_mismatch_fail():
    r = check_invoice([line(rate=8)], 54000, TERMS, START, END)
    assert r["verdict"] == "FAIL"
