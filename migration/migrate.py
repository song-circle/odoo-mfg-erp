"""옛 ERP → Odoo 이관 도구.

  python -X utf8 migration/migrate.py precheck   원본 점검만 (Odoo 필요 없음) → reports/precheck.md
  python -X utf8 migration/migrate.py load       점검 + Odoo에 넣기
  python -X utf8 migration/migrate.py verify     Odoo 값과 비교 → reports/verify.md (불일치가 있으면 종료 코드 1)
  python -X utf8 migration/migrate.py all        셋 다

Odoo 접속: 환경변수 ODOO_URL(기본 http://127.0.0.1:8069), ODOO_DB(erp_kr), ODOO_USER(admin), ODOO_PASSWORD(admin)
이관 기준일: MIG_CUTOVER=2026-10-31 이면 기초 재고 이동 날짜를 그날로 둔다(없으면 실행한 날)
"""
import os
import sys
from collections import Counter
from datetime import datetime

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from mig.legacy import clean  # noqa: E402

LEGACY = os.path.join(HERE, "legacy", "legacy.db")
REPORTS = os.path.join(HERE, "reports")


def now():
    return datetime.now().strftime("%Y-%m-%d %H:%M")


def table(header, rows):
    out = ["| " + " | ".join(header) + " |", "|" + "---|" * len(header)]
    out += ["| " + " | ".join(str(x) for x in r) + " |" for r in rows]
    return "\n".join(out)


def write_precheck(data, issues):
    counts = [
        ("거래처", data.raw_counts["customers"], len(data.customers)),
        ("품목", data.raw_counts["items"], len(data.items)),
        ("BOM 줄", data.raw_counts["bom_lines"], sum(len(v) for v in data.bom.values())),
        ("재고 행(품목×창고)", data.raw_counts["stock_rows"], len(data.stock)),
        ("매출채권(송장)", data.raw_counts["ar_rows"], len(data.ar)),
    ]
    by_rule = Counter(i.rule for i in issues)
    md = [f"# 이관 전 점검 ({now()})", "", "## 원본 → 이관 대상", "",
          table(["구분", "원본", "이관 대상"], counts), "",
          "매출채권은 남은 금액이 있는 송장만 기초 채권으로 옮깁니다(전액 입금된 송장은 제외).", "",
          f"총 채권 잔액: {sum(a['residual'] for a in data.ar.values()):,}원", "",
          "## 발견한 문제", "", table(["규칙", "건수"], sorted(by_rule.items())), "",
          table(["규칙", "테이블", "키", "내용", "처리"], [(i.rule, i.table, i.key, i.detail, i.action) for i in issues])]
    path = os.path.join(REPORTS, "precheck.md")
    open(path, "w", encoding="utf8").write("\n".join(md) + "\n")
    return path


def write_verify(checks, diffs):
    fails = sum(1 for c in checks if not c[3])
    md = [f"# 이관 검증 ({now()})", "", f"결과: **{'통과' if not fails else f'불일치 {fails}건'}**", "",
          table(["항목", "기대(정제된 원본)", "Odoo", "결과"],
                [(n, f"{e:,.0f}" if isinstance(e, (int, float)) else e,
                  f"{a:,.0f}" if isinstance(a, (int, float)) else a, "OK" if ok else "불일치") for n, e, a, ok in checks])]
    if diffs:
        md += ["", "## 불일치 상세", "", table(["구분", "키", "기대", "Odoo"], diffs)]
    path = os.path.join(REPORTS, "verify.md")
    open(path, "w", encoding="utf8").write("\n".join(md) + "\n")
    return path, fails


def connect():
    from mig.odoo import Odoo
    return Odoo(os.environ.get("ODOO_URL", "http://127.0.0.1:8069"), os.environ.get("ODOO_DB", "erp_kr"),
                os.environ.get("ODOO_USER", "admin"), os.environ.get("ODOO_PASSWORD", "admin"))


def main():
    cmd = sys.argv[1] if len(sys.argv) > 1 else "precheck"
    if not os.path.exists(LEGACY):
        sys.exit("legacy.db가 없습니다. 먼저: python -X utf8 migration/legacy/build_legacy.py")
    os.makedirs(REPORTS, exist_ok=True)
    data, issues = clean(LEGACY)
    print("점검:", write_precheck(data, issues), f"(문제 {len(issues)}건)")
    if cmd == "precheck":
        return
    odoo = connect()
    if cmd in ("load", "all"):
        print("Odoo에 넣는 중...")
        from mig.load import load
        load(odoo, data, cutover=os.environ.get("MIG_CUTOVER"))
    if cmd in ("verify", "all"):
        from mig.verify import verify
        path, fails = write_verify(*verify(odoo, data))
        print("검증:", path, "통과" if not fails else f"불일치 {fails}건")
        sys.exit(1 if fails else 0)


if __name__ == "__main__":
    main()
