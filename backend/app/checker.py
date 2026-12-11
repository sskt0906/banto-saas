"""検品の純粋関数。外部通信を持たず、同じ入力では毎回同じ結果を返す。

AIは判定しない。判定するのはこの普通のプログラムである。
"""
from __future__ import annotations

import math
from datetime import date
from decimal import Decimal, InvalidOperation

VALID_TAX_RATES = (0, 8, 10)


def _dec(value) -> Decimal | None:
    try:
        result = Decimal(str(value))
    except (InvalidOperation, ValueError):
        return None
    # NaN / Infinity は数量として不正（比較や切り捨てで例外になる）
    return result if result.is_finite() else None


def _parse_date(value) -> date | None:
    try:
        return date.fromisoformat(value)
    except (TypeError, ValueError):
        return None


def check_invoice(lines, claimed_total_yen, terms, period_start: date, period_end: date,
                  existing_quantities=None, has_overlap=False):
    """明細を契約条件と照合する。

    lines: [{item_code, quantity(文字列), unit_price_yen, tax_rate}]
    terms: {items: [{item_code, unit_price_yen, quantity_limit, tax_rate,
                     valid_from, valid_to}], allow_discount: bool,
            discount_max_rate_percent: str | None, discount_max_yen: int | None}
    値引き明細（単価が負）は、値引きの定めがあり、率・金額の上限の
    範囲内なら品目登録がなくてもPASS。範囲外は契約条件の上限超過としてFAIL。
    existing_quantities: {item_code: Decimal} 同期間に既にある数量の累計
    戻り値: {verdict, reasons, subtotal_yen, tax_yen, total_yen, caught_yen}
    """
    existing_quantities = existing_quantities or {}
    term_items = {i["item_code"]: i for i in (terms or {}).get("items", [])}
    terms = terms or {}
    discount_max_rate = _dec(terms.get("discount_max_rate_percent")) \
        if terms.get("discount_max_rate_percent") is not None else None
    discount_max_yen = terms.get("discount_max_yen")
    if not isinstance(discount_max_yen, int) or isinstance(discount_max_yen, bool) \
            or discount_max_yen < 0:
        discount_max_yen = None
    allow_discount = bool(terms.get("allow_discount", False)) \
        or discount_max_rate is not None or discount_max_yen is not None
    reasons = []
    has_fail = False
    has_warn = False
    caught_yen = 0
    subtotal_by_rate: dict[int, int] = {}
    qty_by_code: dict[str, Decimal] = {}
    positive_subtotal = 0
    discount_subtotal = 0  # 税抜の値引き額（正の値）

    if has_overlap:
        has_warn = True
        reasons.append({"code": "period_overlap",
                        "message": "同じ取引先・品目で対象期間が重なる請求が既にあります"})

    for line in lines:
        code = line.get("item_code") or ""
        qty = _dec(line.get("quantity"))
        price = line.get("unit_price_yen")
        rate = line.get("tax_rate")
        if qty is None or qty <= 0:
            has_fail = True
            reasons.append({"code": "invalid_quantity", "item_code": code,
                            "message": "数量が不正です"})
            continue
        if not isinstance(price, int) or isinstance(price, bool):
            has_fail = True
            reasons.append({"code": "invalid_price", "item_code": code,
                            "message": "単価が不正です"})
            continue
        if rate not in VALID_TAX_RATES:
            has_fail = True
            reasons.append({"code": "invalid_tax_rate", "item_code": code,
                            "message": f"税率{rate}は0/8/10のいずれでもありません"})
            rate = 0
        # 明細小計は円未満切り捨て
        line_subtotal = math.floor(qty * price)
        subtotal_by_rate[rate] = subtotal_by_rate.get(rate, 0) + line_subtotal
        qty_by_code[code] = qty_by_code.get(code, Decimal(0)) + qty
        if line_subtotal >= 0:
            positive_subtotal += line_subtotal
        else:
            discount_subtotal += -line_subtotal

        if price < 0:
            if not allow_discount:
                has_warn = True
                reasons.append({"code": "discount_not_in_terms", "item_code": code,
                                "message": "契約条件に値引きの定めがありません"})
            # 定めがある値引きは品目登録がなくてもよい。率・金額の上限は
            # 全明細を見た後で判定する。登録済み品目でも税率だけは照合する。
            term = term_items.get(code)
            if term is not None and rate != term["tax_rate"]:
                has_fail = True
                reasons.append({"code": "tax_rate_mismatch", "item_code": code,
                                "message": f"税率{rate}%は契約の税率{term['tax_rate']}%と違います"})
            continue

        term = term_items.get(code)
        if term is None:
            has_warn = True
            reasons.append({"code": "unknown_item_code", "item_code": code,
                            "message": f"品目コード{code}は契約条件にありません"})
            continue

        if price != term["unit_price_yen"]:
            has_fail = True
            reasons.append({"code": "unit_price_mismatch", "item_code": code,
                            "message": f"単価{price}円は契約単価{term['unit_price_yen']}円と違います"})
            # 捕まえた金額は単価差から計算する（申告合計との差は使わない）
            diff = price - term["unit_price_yen"]
            if diff > 0:
                caught_yen += math.floor(diff * qty)
        if rate != term["tax_rate"]:
            has_fail = True
            reasons.append({"code": "tax_rate_mismatch", "item_code": code,
                            "message": f"税率{rate}%は契約の税率{term['tax_rate']}%と違います"})
        valid_from = _parse_date(term.get("valid_from")) if term.get("valid_from") else None
        valid_to = _parse_date(term.get("valid_to")) if term.get("valid_to") else None
        if term.get("valid_from") and valid_from is None or term.get("valid_to") and valid_to is None:
            has_warn = True
            reasons.append({"code": "invalid_terms_period", "item_code": code,
                            "message": "契約条件の有効期間が不正です"})
        if valid_from and period_start < valid_from:
            has_warn = True
            reasons.append({"code": "period_before_terms", "item_code": code,
                            "message": "対象期間が契約の有効期間より前です"})
        if valid_to and period_end > valid_to:
            has_warn = True
            reasons.append({"code": "period_after_terms", "item_code": code,
                            "message": "対象期間が契約の有効期間を超えています"})

    # 数量上限は対象期間の累計で判定する（分割請求の回避を防ぐ）
    for code, qty in qty_by_code.items():
        term = term_items.get(code)
        if term is None or term.get("quantity_limit") is None:
            continue
        limit = _dec(term["quantity_limit"])
        cumulative = qty + _dec(existing_quantities.get(code, 0))
        if limit is not None and cumulative > limit:
            has_warn = True
            reasons.append({"code": "quantity_limit_exceeded", "item_code": code,
                            "message": f"累計数量{cumulative}が上限{limit}を超えています"})

    subtotal = sum(subtotal_by_rate.values())
    tax = sum(math.floor(amount * rate / 100) for rate, amount in subtotal_by_rate.items())
    total = subtotal + tax

    if allow_discount and discount_subtotal > 0:
        if discount_max_yen is not None and discount_subtotal > discount_max_yen:
            has_fail = True
            reasons.append({"code": "discount_limit_exceeded",
                            "message": f"値引き額{discount_subtotal}円が上限{discount_max_yen}円を超えています"})
        if discount_max_rate is not None:
            if positive_subtotal <= 0 or Decimal(discount_subtotal) * 100 > discount_max_rate * positive_subtotal:
                has_fail = True
                reasons.append({"code": "discount_limit_exceeded",
                                "message": f"値引き率が上限{discount_max_rate}%を超えています"})

    if total <= 0:
        has_fail = True
        reasons.append({"code": "non_positive_total",
                        "message": "合計が0円以下の請求案は承認できません"})

    if claimed_total_yen != total:
        has_fail = True
        reasons.append({"code": "claimed_total_mismatch",
                        "message": f"申告合計{claimed_total_yen}円は再計算した合計{total}円と違います"})

    verdict = "FAIL" if has_fail else ("要確認" if has_warn else "PASS")
    return {"verdict": verdict, "reasons": reasons, "subtotal_yen": subtotal,
            "tax_yen": tax, "total_yen": total, "caught_yen": caught_yen}
