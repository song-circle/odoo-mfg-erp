"""옛 ERP를 흉내 낸 원본 DB(legacy.db)를 만든다. 가상의 전자부품 제조사 데이터.

옛 시스템에서 흔히 보는 문제를 일부러 넣었다:
  - 같은 사업자번호로 거래처가 두 번 등록됨(하이픈 유무만 다름)
  - 이름 앞뒤 공백, 품목명 빈칸, 단위 대소문자 섞임(EA / ea)
  - BOM이 없는 품목을 가리킴, 재고가 마이너스
  - 입금액이 청구액보다 큼(과입금), 없는 거래처의 채권
실행: python -X utf8 migration/legacy/build_legacy.py
"""
import os
import random
import sqlite3
from datetime import date, timedelta

HERE = os.path.dirname(os.path.abspath(__file__))
DB = os.path.join(HERE, "legacy.db")

rng = random.Random(7)

CUSTOMERS = [
    "가람전자", "누리테크", "다온정밀", "라온시스템", "마루산전", "바름오토메이션", "새롬디스플레이", "아라반도체",
    "자람공조", "차오름에너지", "타래로보틱스", "파랑센서", "하늘가전", "한결전기", "도담모터", "솔빛조명",
    "온새미기계", "늘봄의료기", "든솔정보통신", "미리내전장", "별하산업", "소담전원", "여울장비",
]


def build():
    if os.path.exists(DB):
        os.remove(DB)
    con = sqlite3.connect(DB)
    c = con.cursor()
    c.executescript("""
    CREATE TABLE TB_CUST (CUST_CD TEXT PRIMARY KEY, CUST_NM TEXT, BIZ_NO TEXT, CREDIT_AMT INTEGER, USE_YN TEXT);
    CREATE TABLE TB_ITEM (ITEM_CD TEXT PRIMARY KEY, ITEM_NM TEXT, ITEM_TP TEXT, UNIT TEXT, STD_COST INTEGER, SALE_PRICE INTEGER);
    CREATE TABLE TB_BOM (P_ITEM_CD TEXT, C_ITEM_CD TEXT, QTY REAL);
    CREATE TABLE TB_STOCK (ITEM_CD TEXT, WH_CD TEXT, QTY REAL);
    CREATE TABLE TB_AR (INV_NO TEXT PRIMARY KEY, CUST_CD TEXT, INV_DT TEXT, DUE_DT TEXT, AMT INTEGER, PAID_AMT INTEGER);
    """)

    # 거래처
    custs = []
    for i, name in enumerate(CUSTOMERS, 1):
        code = f"C{i:04d}"
        biz = f"{rng.randint(100, 899)}-{rng.randint(10, 99)}-{rng.randint(10000, 99999)}"
        credit = rng.choice([0, 30, 50, 80, 100, 200]) * 1_000_000
        custs.append([code, name, biz, credit, "Y"])
    custs[4][1] = "  마루산전 "                       # 앞뒤 공백
    custs.append(["C0024", "(주)누리테크", custs[1][2].replace("-", ""), 50_000_000, "Y"])  # C0002와 같은 사업자
    custs.append(["C0025", "가람전자(구)", custs[0][2], 0, "N"])  # C0001과 같은 사업자, 미사용
    c.executemany("INSERT INTO TB_CUST VALUES (?,?,?,?,?)", custs)

    # 품목
    raw = [("R%03d" % i, n, "M" if "선" in n else "EA") for i, n in enumerate([
        "페라이트 코어 T10", "페라이트 코어 T16", "구리선 0.5mm", "구리선 1.0mm", "X2 콘덴서 0.1uF", "X2 콘덴서 0.47uF",
        "Y 콘덴서 2.2nF", "퓨즈 5A", "퓨즈 10A", "인렛 하우징 C14", "인렛 하우징 C20", "PCB 필터 보드", "단자대 3P",
        "절연 테이프", "압전 세라믹 디스크", "온습도 센서 칩", "방열판", "케이스 ABS", "나사 M3", "고무 패킹"], 1)]
    semi = [("S001", "코일 어셈블리 소", "EA"), ("S002", "코일 어셈블리 대", "EA"), ("S003", "센서 모듈 기판", "EA")]
    fg = [("F001", "EMI 필터 3A", "EA"), ("F002", "EMI 필터 10A", "EA"), ("F003", "EMI 필터 20A", "EA"),
          ("F004", "인렛 소켓 필터 C14", "EA"), ("F005", "인렛 소켓 필터 C20", "EA"), ("F006", "환경 센서 모듈", "EA"),
          ("F007", "정전기 제거 바", "EA"), ("F008", "", "EA")]   # F008: 품목명 빈칸
    items = []
    for code, name, unit in raw:
        cost = rng.randint(5, 300) * 10
        items.append((code, name, "R", unit.lower() if code in ("R005", "R013") else unit, cost, 0))
    for code, name, unit in semi:
        items.append((code, name, "S", unit, rng.randint(50, 200) * 10, 0))
    for code, name, unit in fg:
        cost = rng.randint(300, 1500) * 10
        items.append((code, name, "F", unit, cost, int(cost * rng.uniform(1.6, 2.4)) // 10 * 10))
    c.executemany("INSERT INTO TB_ITEM VALUES (?,?,?,?,?,?)", items)

    # BOM
    bom = [
        ("S001", "R001", 1), ("S001", "R003", 4),
        ("S002", "R002", 1), ("S002", "R004", 6),
        ("S003", "R012", 1), ("S003", "R016", 1), ("S003", "R019", 4),
        ("F001", "S001", 1), ("F001", "R005", 1), ("F001", "R018", 1),
        ("F002", "S001", 2), ("F002", "R006", 2), ("F002", "R012", 1), ("F002", "R018", 1),
        ("F003", "S002", 2), ("F003", "R006", 3), ("F003", "R007", 2), ("F003", "R012", 1), ("F003", "R017", 1),
        ("F004", "S001", 1), ("F004", "R010", 1), ("F004", "R008", 1), ("F004", "R005", 1),
        ("F005", "S002", 1), ("F005", "R011", 1), ("F005", "R009", 1), ("F005", "R006", 1),
        ("F006", "S003", 1), ("F006", "R018", 1), ("F006", "R020", 2),
        ("F007", "R015", 4), ("F007", "R013", 1), ("F007", "R014", 0.5),
        ("F007", "R099", 1),   # 없는 품목
        ("F008", "S001", 1), ("F008", "R005", 1),
    ]
    c.executemany("INSERT INTO TB_BOM VALUES (?,?,?)", bom)

    # 재고 (W01 본사 창고, W02 외주 창고)
    stock = []
    for code, *_ in items:
        stock.append((code, "W01", rng.randint(0, 50) * 100))
        if code.startswith("R") and rng.random() < 0.3:
            stock.append((code, "W02", rng.randint(1, 20) * 50))
    stock.append(("R014", "W02", -120))   # 같은 품목·창고의 두 번째 행(조정분)
    stock.append(("R007", "W02", -60))    # 마이너스 재고
    c.executemany("INSERT INTO TB_STOCK VALUES (?,?,?)", stock)

    # 매출채권
    ar = []
    start = date(2026, 5, 1)
    for n in range(1, 71):
        cust = rng.choice(custs[:23])[0]
        inv_dt = start + timedelta(days=rng.randint(0, 200))
        due_dt = inv_dt + timedelta(days=rng.choice([30, 60, 90]))
        amt = rng.randint(10, 500) * 100_000
        paid = rng.choice([amt, amt, 0, amt // 2, rng.randint(0, amt // 100_000) * 100_000])
        ar.append((f"AR26-{n:04d}", cust, inv_dt.isoformat(), due_dt.isoformat(), amt, paid))
    ar.append(("AR26-0071", "C0024", "2026-10-02", "2026-11-01", 3_300_000, 0))      # 병합될 거래처의 채권
    ar.append(("AR26-0072", "C0007", "2026-09-15", "2026-10-15", 2_000_000, 2_200_000))  # 과입금
    ar.append(("AR26-0073", "C0999", "2026-08-01", "2026-09-01", 1_500_000, 0))      # 없는 거래처
    c.executemany("INSERT INTO TB_AR VALUES (?,?,?,?,?,?)", ar)

    con.commit()
    for t in ["TB_CUST", "TB_ITEM", "TB_BOM", "TB_STOCK", "TB_AR"]:
        print(f"  {t}: {c.execute(f'SELECT COUNT(*) FROM {t}').fetchone()[0]}행")
    con.close()
    print("legacy.db 생성:", DB)


if __name__ == "__main__":
    build()
