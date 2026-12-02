"""옛 ERP 원본을 읽고 정제 규칙을 적용한다. Odoo 없이 돌아간다(단위 테스트 대상).

clean()은 (이관 대상 데이터, 발견한 문제 목록)을 돌려준다. 문제마다 어떤 규칙에 걸렸고 어떻게 처리했는지 남긴다.
"""
import sqlite3
from dataclasses import dataclass, field

UNITS = {"EA": "EA", "M": "M"}


@dataclass
class Issue:
    rule: str
    table: str
    key: str
    detail: str
    action: str


@dataclass
class Clean:
    customers: dict = field(default_factory=dict)    # 대표 코드 -> {name, biz_no, credit}
    cust_map: dict = field(default_factory=dict)     # 원래 코드 -> 대표 코드
    items: dict = field(default_factory=dict)        # 코드 -> {name, type, unit, cost, price}
    bom: dict = field(default_factory=dict)          # 부모 코드 -> [(자식 코드, 수량)]
    stock: dict = field(default_factory=dict)        # (품목, 창고) -> 수량
    ar: dict = field(default_factory=dict)           # 송장 번호 -> {cust, inv_dt, due_dt, residual}
    raw_counts: dict = field(default_factory=dict)


def _rows(con, sql):
    con.row_factory = sqlite3.Row
    return [dict(r) for r in con.execute(sql)]


def _s(v):
    return (v or "").strip()


def clean(db_path):
    con = sqlite3.connect(db_path)
    out, issues = Clean(), []
    add = lambda *a: issues.append(Issue(*a))  # noqa: E731

    # 거래처: 사업자번호(숫자만)로 중복을 찾아 코드가 가장 빠른 것으로 합친다.
    custs = _rows(con, "SELECT * FROM TB_CUST ORDER BY CUST_CD")
    out.raw_counts["customers"] = len(custs)
    by_biz = {}
    for r in custs:
        code, name = _s(r["CUST_CD"]), _s(r["CUST_NM"])
        if name != r["CUST_NM"]:
            add("R1 공백", "TB_CUST", code, f"'{r['CUST_NM']}'", "앞뒤 공백 제거")
        biz = "".join(ch for ch in _s(r["BIZ_NO"]) if ch.isdigit())
        if biz in by_biz:
            keep = by_biz[biz]
            out.cust_map[code] = keep
            # 한도는 큰 쪽을 쓴다(보수적으로 줄이지 않음). 실제 이관이면 영업팀 확인 대상.
            out.customers[keep]["credit"] = max(out.customers[keep]["credit"], r["CREDIT_AMT"] or 0)
            add("R2 중복 거래처", "TB_CUST", code, f"사업자번호 {biz}가 {keep}와 같음 ({name})", f"{keep}로 병합")
            continue
        by_biz[biz] = code
        out.cust_map[code] = code
        out.customers[code] = {"name": name, "biz_no": biz, "credit": r["CREDIT_AMT"] or 0}

    # 품목
    items = _rows(con, "SELECT * FROM TB_ITEM ORDER BY ITEM_CD")
    out.raw_counts["items"] = len(items)
    for r in items:
        code, name = _s(r["ITEM_CD"]), _s(r["ITEM_NM"])
        if not name:
            name = code
            add("R3 품목명 없음", "TB_ITEM", code, "품목명이 비어 있음", "코드를 이름으로 사용, 담당자 확인 필요")
        unit = _s(r["UNIT"]).upper()
        if unit != r["UNIT"]:
            add("R4 단위 표기", "TB_ITEM", code, f"'{r['UNIT']}'", f"'{unit}'로 통일")
        if unit not in UNITS:
            add("R4 단위 표기", "TB_ITEM", code, f"알 수 없는 단위 '{unit}'", "EA로 이관")
            unit = "EA"
        out.items[code] = {"name": name, "type": r["ITEM_TP"], "unit": unit,
                           "cost": r["STD_COST"] or 0, "price": r["SALE_PRICE"] or 0}

    # BOM: 부모·자식이 품목 마스터에 없으면 그 줄은 뺀다.
    bom = _rows(con, "SELECT * FROM TB_BOM")
    out.raw_counts["bom_lines"] = len(bom)
    for r in bom:
        p, ch = _s(r["P_ITEM_CD"]), _s(r["C_ITEM_CD"])
        missing = [x for x in (p, ch) if x not in out.items]
        if missing:
            add("R5 BOM 참조 오류", "TB_BOM", f"{p}>{ch}", f"없는 품목 {', '.join(missing)}", "이 줄 제외")
            continue
        out.bom.setdefault(p, []).append((ch, r["QTY"]))

    # 재고: 같은 품목·창고가 여러 행이면 먼저 합친다. 합계가 마이너스면 이관하지 않는다(실사 대상).
    # (처음에는 행 단위로 마이너스를 걸러서, +900 행과 -120 행이 있는 품목이 900으로 들어갔다. 테스트로 발견.)
    stock = _rows(con, "SELECT * FROM TB_STOCK")
    out.raw_counts["stock_rows"] = len(stock)
    total, rows_of = {}, {}
    for r in stock:
        code, wh, qty = _s(r["ITEM_CD"]), _s(r["WH_CD"]), r["QTY"] or 0
        if code not in out.items:
            add("R6 재고 참조 오류", "TB_STOCK", f"{code}@{wh}", "없는 품목", "제외")
            continue
        total[(code, wh)] = total.get((code, wh), 0) + qty
        rows_of.setdefault((code, wh), []).append(qty)
    for key, qty in total.items():
        label = f"{key[0]}@{key[1]}"
        if len(rows_of[key]) > 1:
            add("R6 재고 중복 행", "TB_STOCK", label, " + ".join(f"{q:g}" for q in rows_of[key]), f"합계 {qty:g}로 이관")
        if qty < 0:
            add("R6 마이너스 재고", "TB_STOCK", label, f"수량 {qty:g}", "제외, 현장 실사 필요")
            continue
        if qty:
            out.stock[key] = qty

    # 매출채권: 남은 금액만 기초 채권으로 옮긴다.
    ar = _rows(con, "SELECT * FROM TB_AR ORDER BY INV_NO")
    out.raw_counts["ar_rows"] = len(ar)
    for r in ar:
        inv, cust = _s(r["INV_NO"]), _s(r["CUST_CD"])
        residual = (r["AMT"] or 0) - (r["PAID_AMT"] or 0)
        if cust not in out.cust_map:
            add("R7 채권 거래처 없음", "TB_AR", inv, f"거래처 {cust} 없음, 잔액 {residual:,}", "제외, 회계팀 확인 필요")
            continue
        if residual < 0:
            add("R8 과입금", "TB_AR", inv, f"청구 {r['AMT']:,} < 입금 {r['PAID_AMT']:,}", "제외, 환불·선수금 처리 확인")
            continue
        if residual == 0:
            continue
        out.ar[inv] = {"cust": out.cust_map[cust], "inv_dt": r["INV_DT"], "due_dt": r["DUE_DT"], "residual": residual}
    con.close()
    return out, issues
