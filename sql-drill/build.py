"""ERP SQL 연습용 샘플 DB(erp.db)를 만든다. 전자부품 제조사를 흉내 낸 가짜 데이터.
기준일은 2026-11-30. 실행: python -X utf8 build.py
"""
import os
import sqlite3
from datetime import date, timedelta

DB = os.path.join(os.path.dirname(os.path.abspath(__file__)), "erp.db")
if os.path.exists(DB):
    os.remove(DB)
con = sqlite3.connect(DB)
c = con.cursor()

c.executescript("""
CREATE TABLE customers (id TEXT PRIMARY KEY, name TEXT NOT NULL, credit_limit INTEGER NOT NULL, terms_days INTEGER NOT NULL);
CREATE TABLE suppliers (id TEXT PRIMARY KEY, name TEXT NOT NULL, biz_no TEXT NOT NULL);
CREATE TABLE items (id TEXT PRIMARY KEY, name TEXT NOT NULL, type TEXT NOT NULL CHECK (type IN ('RAW','SEMI','FG')), std_cost INTEGER, list_price INTEGER);
CREATE TABLE bom (parent_id TEXT NOT NULL REFERENCES items(id), child_id TEXT NOT NULL REFERENCES items(id), qty INTEGER NOT NULL, PRIMARY KEY (parent_id, child_id));

CREATE TABLE sales_orders (id TEXT PRIMARY KEY, customer_id TEXT NOT NULL REFERENCES customers(id), order_date TEXT NOT NULL, due_date TEXT NOT NULL);
CREATE TABLE so_lines (so_id TEXT NOT NULL REFERENCES sales_orders(id), line_no INTEGER NOT NULL, item_id TEXT NOT NULL REFERENCES items(id), qty INTEGER NOT NULL, unit_price INTEGER NOT NULL, PRIMARY KEY (so_id, line_no));
CREATE TABLE shipments (id INTEGER PRIMARY KEY, so_id TEXT NOT NULL, line_no INTEGER NOT NULL, qty INTEGER NOT NULL, ship_date TEXT NOT NULL);

CREATE TABLE purchase_orders (id TEXT PRIMARY KEY, supplier_id TEXT NOT NULL REFERENCES suppliers(id), order_date TEXT NOT NULL);
CREATE TABLE po_lines (po_id TEXT NOT NULL REFERENCES purchase_orders(id), line_no INTEGER NOT NULL, item_id TEXT NOT NULL REFERENCES items(id), qty INTEGER NOT NULL, unit_price INTEGER NOT NULL, PRIMARY KEY (po_id, line_no));
CREATE TABLE receipts (id INTEGER PRIMARY KEY, po_id TEXT NOT NULL, line_no INTEGER NOT NULL, qty INTEGER NOT NULL, receipt_date TEXT NOT NULL);

CREATE TABLE production (id INTEGER PRIMARY KEY, item_id TEXT NOT NULL REFERENCES items(id), qty INTEGER NOT NULL, done_date TEXT NOT NULL);
-- 재고 원장: 들어오면 +, 나가면 -. ref_type: OPEN(기초) / RCV(입고) / PROD(생산 완료) / CONS(생산 투입) / SHIP(출하)
CREATE TABLE stock_moves (id INTEGER PRIMARY KEY, item_id TEXT NOT NULL REFERENCES items(id), qty INTEGER NOT NULL, move_date TEXT NOT NULL, ref_type TEXT NOT NULL, ref_id TEXT);

CREATE TABLE invoices (id INTEGER PRIMARY KEY, customer_id TEXT NOT NULL REFERENCES customers(id), shipment_id INTEGER NOT NULL REFERENCES shipments(id), invoice_date TEXT NOT NULL, due_date TEXT NOT NULL, amount INTEGER NOT NULL);
CREATE TABLE payments (id INTEGER PRIMARY KEY, invoice_id INTEGER NOT NULL REFERENCES invoices(id), pay_date TEXT NOT NULL, amount INTEGER NOT NULL);

-- 옛 ERP에서 뽑아 온 재고(이관 검증용)
CREATE TABLE legacy_stock (item_code TEXT NOT NULL, qty INTEGER NOT NULL);
""")

c.executemany("INSERT INTO customers VALUES (?,?,?,?)", [
    ("C01", "한빛전자", 20_000_000, 30),
    ("C02", "대성가전", 20_000_000, 30),
    ("C03", "미래장비", 10_000_000, 30),
    ("C04", "세진산업", 3_000_000, 30),
    ("C05", "동해모터스", 15_000_000, 30),
])
c.executemany("INSERT INTO suppliers VALUES (?,?,?)", [
    ("V01", "대한자재", "123-45-67890"),
    ("V02", "코어텍", "220-81-55555"),
    ("V03", "대한자재(주)", "1234567890"),
    ("V04", "한성전선", "314-86-12345"),
])
c.executemany("INSERT INTO items VALUES (?,?,?,?,?)", [
    ("R01", "페라이트 코어", "RAW", 300, None),
    ("R02", "구리선(1m)", "RAW", 50, None),
    ("R03", "X2 콘덴서", "RAW", 120, None),
    ("R04", "인렛 하우징", "RAW", 800, None),
    ("R05", "PCB 기판", "RAW", 1500, None),
    ("R06", "퓨즈", "RAW", 90, None),
    ("S01", "코일 어셈블리", "SEMI", 450, None),
    ("F01", "EMI 필터 10A", "FG", 5000, 12000),
    ("F02", "EMI 필터 20A", "FG", 7500, 18000),
    ("F03", "인렛 소켓 필터", "FG", 3500, 9000),
    ("F04", "정전기 센서(신제품)", "FG", 9000, 25000),
])
BOM = [
    ("S01", "R01", 1), ("S01", "R02", 3),
    ("F01", "S01", 2), ("F01", "R03", 2), ("F01", "R05", 1),
    ("F02", "S01", 4), ("F02", "R03", 3), ("F02", "R05", 1),
    ("F03", "S01", 1), ("F03", "R03", 1), ("F03", "R04", 1), ("F03", "R06", 1),
    ("F04", "R05", 1),
]
c.executemany("INSERT INTO bom VALUES (?,?,?)", BOM)

SO = [
    ("SO1", "C01", "2026-09-05", "2026-09-30", [("F01", 1000, 12000), ("F03", 500, 9000)]),
    ("SO2", "C02", "2026-09-20", "2026-10-15", [("F02", 300, 18000)]),
    ("SO3", "C01", "2026-10-10", "2026-11-10", [("F01", 800, 11800)]),
    ("SO4", "C03", "2026-10-25", "2026-11-20", [("F02", 200, 18500), ("F03", 400, 9000)]),
    ("SO5", "C04", "2026-11-10", "2026-12-10", [("F01", 300, 12500)]),
    ("SO6", "C02", "2026-11-15", "2026-11-28", [("F03", 600, 8800)]),
    ("SO7", "C01", "2026-11-25", "2026-12-20", [("F02", 500, 17800)]),
]
line = {}
for so, cu, od, dd, lines in SO:
    c.execute("INSERT INTO sales_orders VALUES (?,?,?,?)", (so, cu, od, dd))
    for i, (it, q, p) in enumerate(lines, 1):
        c.execute("INSERT INTO so_lines VALUES (?,?,?,?,?)", (so, i, it, q, p))
        line[(so, i)] = (cu, it, p)

SHIP = [
    ("SO1", 1, 600, "2026-09-25"), ("SO1", 1, 400, "2026-09-29"), ("SO1", 2, 500, "2026-09-28"),
    ("SO2", 1, 300, "2026-10-14"),
    ("SO3", 1, 500, "2026-11-05"), ("SO3", 1, 200, "2026-11-12"),
    ("SO4", 1, 200, "2026-11-18"), ("SO4", 2, 150, "2026-11-19"),
    ("SO6", 1, 300, "2026-11-27"),
]
terms = dict(c.execute("SELECT id, terms_days FROM customers").fetchall())
moves = []
for sid, (so, ln, q, d) in enumerate(SHIP, 1):
    cu, it, p = line[(so, ln)]
    c.execute("INSERT INTO shipments VALUES (?,?,?,?,?)", (sid, so, ln, q, d))
    moves.append((it, -q, d, "SHIP", str(sid)))
    due = (date.fromisoformat(d) + timedelta(days=terms[cu])).isoformat()
    c.execute("INSERT INTO invoices VALUES (?,?,?,?,?,?)", (sid, cu, sid, d, due, q * p))

# 입금: 송장 번호 기준
c.executemany("INSERT INTO payments (invoice_id, pay_date, amount) VALUES (?,?,?)", [
    (1, "2026-10-30", 7_200_000),
    (3, "2026-11-20", 2_500_000),
    (4, "2026-11-10", 3_000_000),
    (5, "2026-11-28", 3_000_000),
])

PO = [
    ("PO1", "V01", "2026-09-01", [("R01", 5000, 300), ("R02", 20000, 50)]),
    ("PO2", "V02", "2026-09-03", [("R03", 5000, 120), ("R05", 2000, 1500)]),
    ("PO3", "V01", "2026-10-01", [("R01", 4000, 290), ("R02", 10000, 48), ("R06", 1000, 90)]),
    ("PO4", "V02", "2026-10-15", [("R03", 4000, 118), ("R04", 1500, 800), ("R05", 1500, 1480)]),
    ("PO5", "V03", "2026-11-20", [("R03", 3000, 115), ("R06", 500, 88)]),
]
poline = {}
for po, v, od, lines in PO:
    c.execute("INSERT INTO purchase_orders VALUES (?,?,?)", (po, v, od))
    for i, (it, q, p) in enumerate(lines, 1):
        c.execute("INSERT INTO po_lines VALUES (?,?,?,?,?)", (po, i, it, q, p))
        poline[(po, i)] = it
RCV = [
    ("PO1", 1, 5000, "2026-09-10"), ("PO1", 2, 20000, "2026-09-10"),
    ("PO2", 1, 5000, "2026-09-12"), ("PO2", 2, 2000, "2026-09-12"),
    ("PO3", 1, 4000, "2026-10-08"), ("PO3", 2, 10000, "2026-10-08"), ("PO3", 3, 1000, "2026-10-09"),
    ("PO4", 1, 3000, "2026-10-25"), ("PO4", 2, 1500, "2026-10-25"), ("PO4", 3, 1500, "2026-10-25"),
]
for rid, (po, ln, q, d) in enumerate(RCV, 1):
    c.execute("INSERT INTO receipts VALUES (?,?,?,?,?)", (rid, po, ln, q, d))
    moves.append((poline[(po, ln)], q, d, "RCV", str(rid)))

for it, q in [("R01", 500), ("R02", 2000), ("R03", 500), ("R06", 200)]:
    moves.append((it, q, "2026-08-31", "OPEN", None))

children = {}
for p, ch, q in BOM:
    children.setdefault(p, []).append((ch, q))
PROD = [
    ("S01", 4000, "2026-09-15"), ("F01", 1100, "2026-09-20"), ("F03", 600, "2026-09-25"),
    ("F02", 300, "2026-10-10"), ("S01", 3000, "2026-10-20"), ("F01", 700, "2026-10-30"),
    ("S01", 1500, "2026-11-05"), ("F01", 500, "2026-11-08"), ("F02", 300, "2026-11-15"),
    ("F03", 600, "2026-11-18"), ("F03", 100, "2026-11-25"),
]
for pid, (it, q, d) in enumerate(PROD, 1):
    c.execute("INSERT INTO production VALUES (?,?,?,?)", (pid, it, q, d))
    moves.append((it, q, d, "PROD", str(pid)))
    for ch, per in children[it]:
        moves.append((ch, -q * per, d, "CONS", str(pid)))

moves.sort(key=lambda m: m[2])
c.executemany("INSERT INTO stock_moves (item_id, qty, move_date, ref_type, ref_id) VALUES (?,?,?,?,?)", moves)

c.executemany("INSERT INTO legacy_stock VALUES (?,?)", [
    ("R01", 1000), ("R02", 6500), ("R03", 750), ("R04", 200), ("R05", 600), ("R06", 0), ("R07", 30),
    ("F01", 600), ("F02", 100), ("F03", 350),
])
con.commit()
print("erp.db 생성:", DB)
for t in ["customers", "suppliers", "items", "bom", "sales_orders", "so_lines", "shipments", "purchase_orders",
          "po_lines", "receipts", "production", "stock_moves", "invoices", "payments", "legacy_stock"]:
    print(f"  {t}: {c.execute(f'SELECT COUNT(*) FROM {t}').fetchone()[0]}행")
