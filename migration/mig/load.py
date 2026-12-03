"""정제된 옛 데이터를 Odoo에 넣는다. 순서: 거래처 → 품목 → BOM → 재고 → 기초 매출채권.

다시 돌려도 안전하다: 마스터는 외부 ID로 찾아 덮어쓰고, 재고는 목표 수량으로 맞추고, 전기된 채권은 건너뛴다.
"""

def xid(kind, code):
    return f"{kind}_{code}".replace("-", "_")


def _ref(odoo, module, names):
    rows = odoo.call("ir.model.data", "search_read", [("module", "=", module), ("name", "in", names)], fields=["name", "res_id"])
    return {r["name"]: r["res_id"] for r in rows}


def load(odoo, data, log=print, cutover=None):
    stats = {}

    # 거래처 (국가를 한국으로 두면 kr_ui가 사업자등록번호를 000-00-00000으로 맞춘다)
    kr = _ref(odoo, "base", ["kr"])["kr"]
    made = 0
    for code, c in data.customers.items():
        _, new = odoo.upsert(xid("cust", code), "res.partner", {
            "name": c["name"], "ref": code, "vat": c["biz_no"], "country_id": kr, "is_company": True,
            "customer_rank": 1, "credit_limit": c["credit"],
        })
        made += new
    stats["customers"] = (len(data.customers), made)

    # 품목
    uom = _ref(odoo, "uom", ["product_uom_unit", "product_uom_meter"])
    uom_of = {"EA": uom["product_uom_unit"], "M": uom["product_uom_meter"]}
    made = 0
    for code, it in data.items.items():
        _, new = odoo.upsert(xid("item", code), "product.product", {
            "name": it["name"], "default_code": code, "type": "consu", "is_storable": True,
            "uom_id": uom_of[it["unit"]], "standard_price": it["cost"], "list_price": it["price"],
            "sale_ok": it["type"] == "F", "purchase_ok": it["type"] == "R",
        })
        made += new
    stats["items"] = (len(data.items), made)
    prod = odoo.ids_of("item_")

    # BOM: 부모 품목마다 하나. 다시 돌리면 줄을 지우고 새로 넣는다.
    tmpl = {r["id"]: r["product_tmpl_id"][0] for r in odoo.call(
        "product.product", "read", list(prod.values()), fields=["product_tmpl_id"])}
    made = 0
    for parent, lines in data.bom.items():
        _, new = odoo.upsert(xid("bom", parent), "mrp.bom", {
            "product_tmpl_id": tmpl[prod[parent]], "product_id": prod[parent], "product_qty": 1, "type": "normal",
            "code": f"이관 {parent}",
            "bom_line_ids": [(5, 0, 0)] + [(0, 0, {"product_id": prod[ch], "product_qty": q}) for ch, q in lines],
        })
        made += new
    stats["boms"] = (len(data.bom), made)

    # 재고: W01 = 기본 창고 재고 위치, W02 = 그 아래 '외주 창고' 위치
    wh = odoo.call("stock.warehouse", "search_read", [], fields=["lot_stock_id"], limit=1)[0]
    loc = {"W01": wh["lot_stock_id"][0]}
    loc["W02"], _ = odoo.upsert(xid("loc", "W02"), "stock.location", {
        "name": "W02 외주 창고", "location_id": loc["W01"], "usage": "internal"})
    quant_ids = []
    ctx = {"inventory_mode": True}
    for (code, w), qty in data.stock.items():
        pid, lid = prod[code], loc[w]
        found = odoo.call("stock.quant", "search", [("product_id", "=", pid), ("location_id", "=", lid)], context=ctx)
        if found:
            odoo.call("stock.quant", "write", found[:1], {"inventory_quantity": qty}, context=ctx)
            quant_ids.append(found[0])
        else:
            quant_ids.append(odoo.call("stock.quant", "create",
                                       {"product_id": pid, "location_id": lid, "inventory_quantity": qty}, context=ctx))
    if quant_ids:
        before = set(odoo.call("stock.move", "search", [("is_inventory", "=", True)]))
        odoo.call("stock.quant", "action_apply_inventory", quant_ids, context=ctx)
        if cutover:
            # 기초 재고 이동 날짜 = 이관 기준일. 실행한 날로 두면 기준일 뒤의 수불부 기초 재고가 0이 된다
            moves = [m for m in odoo.call("stock.move", "search", [("is_inventory", "=", True)]) if m not in before]
            when = f"{cutover} 00:00:00"
            odoo.call("stock.move", "write", moves, {"date": when})
            odoo.call("stock.move.line", "write", odoo.call("stock.move.line", "search", [("move_id", "in", moves)]),
                      {"date": when})
    stats["stock_rows"] = (len(data.stock), len(quant_ids))

    # 기초 매출채권: 옛 송장 하나당 Odoo 송장 하나, 금액 = 남은 금액, 만기 그대로
    cust = odoo.ids_of("cust_")
    made = 0
    for inv, a in data.ar.items():
        name = xid("ar", inv)
        if odoo.find(name):
            continue
        move_id, _ = odoo.upsert(name, "account.move", {
            "move_type": "out_invoice", "partner_id": cust[a["cust"]], "ref": inv,
            "invoice_date": a["inv_dt"], "invoice_payment_term_id": False, "invoice_date_due": a["due_dt"],
            "invoice_line_ids": [(0, 0, {"name": f"이관 기초 채권 {inv}", "quantity": 1,
                                         "price_unit": a["residual"], "tax_ids": [(6, 0, [])]})],
        })
        odoo.call("account.move", "action_post", [move_id])
        made += 1
    stats["ar"] = (len(data.ar), made)

    for k, (n, new) in stats.items():
        log(f"  {k}: 대상 {n}, {'수량 반영' if k == 'stock_rows' else '새로 만듦'} {new}")
    return stats
