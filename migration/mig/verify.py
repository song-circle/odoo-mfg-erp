"""이관 결과 검증: 정제된 옛 데이터(기대값)와 Odoo에 실제로 들어간 값을 비교한다.

건수만 보지 않고 금액·수량을 키별로 맞춰 본다. 다른 것은 하나씩 목록으로 남긴다.
"""
import re
from collections import defaultdict


def _close(a, b, tol=0.005):
    return abs((a or 0) - (b or 0)) <= tol


def verify(odoo, data):
    checks, diffs = [], []

    def check(name, expected, actual, ok=None):
        ok = (expected == actual) if ok is None else ok
        checks.append((name, expected, actual, ok))

    # 거래처: 수, 여신 한도
    cust = odoo.ids_of("cust_")
    rows = {r["id"]: r for r in odoo.call("res.partner", "read", list(cust.values()), fields=["credit_limit", "vat", "name"])}
    check("거래처 수", len(data.customers), len(rows))
    bad = 0
    for code, c in data.customers.items():
        r = rows.get(cust.get(code))
        if not r:
            diffs.append(("거래처", code, "없음", "Odoo에 없음"))
            bad += 1
        elif not _close(r["credit_limit"], c["credit"]) or re.sub(r"\D", "", r["vat"] or "") != c["biz_no"]:
            diffs.append(("거래처", code, f"한도 {c['credit']:,} / {c['biz_no']}", f"한도 {r['credit_limit']:,.0f} / {r['vat']}"))
            bad += 1
    check("거래처 한도·사업자번호 불일치", 0, bad)

    # 품목: 수, 원가·판매가
    prod = odoo.ids_of("item_")
    rows = {r["id"]: r for r in odoo.call("product.product", "read", list(prod.values()),
                                          fields=["default_code", "standard_price", "list_price", "is_storable"])}
    check("품목 수", len(data.items), len(rows))
    bad = 0
    for code, it in data.items.items():
        r = rows.get(prod.get(code))
        if not r or not _close(r["standard_price"], it["cost"]) or not _close(r["list_price"], it["price"]) or not r["is_storable"]:
            diffs.append(("품목", code, f"원가 {it['cost']} 판매가 {it['price']}", str(r and (r['standard_price'], r['list_price']))))
            bad += 1
    check("품목 원가·판매가 불일치", 0, bad)

    # BOM: 부모별 (자식, 수량) 집합 비교
    boms = odoo.ids_of("bom_")
    code_of = {v: k for k, v in prod.items()}
    bad, lines_odoo = 0, 0
    for parent, lines in data.bom.items():
        bid = boms.get(parent)
        got = []
        if bid:
            line_ids = odoo.call("mrp.bom", "read", [bid], fields=["bom_line_ids"])[0]["bom_line_ids"]
            got = [(code_of.get(r["product_id"][0]), r["product_qty"])
                   for r in odoo.call("mrp.bom.line", "read", line_ids, fields=["product_id", "product_qty"])]
        lines_odoo += len(got)
        if sorted(got) != sorted((c, float(q)) for c, q in lines):
            diffs.append(("BOM", parent, str(sorted(lines)), str(sorted(got))))
            bad += 1
    check("BOM 줄 수", sum(len(v) for v in data.bom.values()), lines_odoo)
    check("BOM 구성 불일치", 0, bad)

    # 재고: 품목·위치별 수량
    loc_w02 = odoo.find("loc_W02")
    wh = odoo.call("stock.warehouse", "search_read", [], fields=["lot_stock_id"], limit=1)[0]
    loc_code = {wh["lot_stock_id"][0]: "W01", loc_w02: "W02"}
    quants = odoo.call("stock.quant", "search_read",
                       [("product_id", "in", list(prod.values())), ("location_id", "in", list(loc_code))],
                       fields=["product_id", "location_id", "quantity"])
    actual = defaultdict(float)
    for q in quants:
        actual[(code_of[q["product_id"][0]], loc_code[q["location_id"][0]])] += q["quantity"]
    expected = {k: float(v) for k, v in data.stock.items()}
    bad = 0
    for key in sorted(set(expected) | {k for k, v in actual.items() if v}):
        if not _close(expected.get(key, 0), actual.get(key, 0)):
            diffs.append(("재고", f"{key[0]}@{key[1]}", f"{expected.get(key, 0):g}", f"{actual.get(key, 0):g}"))
            bad += 1
    check("재고 총수량", sum(expected.values()), sum(actual.values()), _close(sum(expected.values()), sum(actual.values())))
    check("재고 품목·위치 불일치", 0, bad)

    # 매출채권: 거래처별 잔액
    moves = odoo.ids_of("ar_")
    rows = odoo.call("account.move", "read", list(moves.values()), fields=["partner_id", "amount_residual", "state"])
    code_of_partner = {v: k for k, v in cust.items()}
    actual = defaultdict(float)
    for r in rows:
        actual[code_of_partner.get(r["partner_id"][0])] += r["amount_residual"] if r["state"] == "posted" else 0
    expected = defaultdict(float)
    for a in data.ar.values():
        expected[a["cust"]] += a["residual"]
    check("채권 건수", len(data.ar), sum(1 for r in rows if r["state"] == "posted"))
    check("채권 잔액 합계", sum(expected.values()), sum(actual.values()), _close(sum(expected.values()), sum(actual.values())))
    bad = 0
    for code in sorted(set(expected) | set(actual)):
        if not _close(expected.get(code, 0), actual.get(code, 0)):
            diffs.append(("채권", code, f"{expected.get(code, 0):,.0f}", f"{actual.get(code, 0):,.0f}"))
            bad += 1
    check("거래처별 채권 잔액 불일치", 0, bad)
    return checks, diffs
