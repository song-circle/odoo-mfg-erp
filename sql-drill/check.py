"""내 풀이(mine.sql)를 정답과 비교한다.

mine.sql에 '-- Q1', '-- Q2' ... 줄로 문제를 나눠서 쿼리를 적는다(문제당 SELECT 하나).
  python -X utf8 check.py           전체 채점
  python -X utf8 check.py 5         5번만 채점하고, 틀리면 내 결과와 정답 결과를 같이 보여 준다
  python -X utf8 check.py run "SELECT ..."   쿼리 하나 바로 실행
행 순서는 보지 않는다(문제에서 정렬을 요구해도 채점은 내용만). 열 이름도 보지 않고 열 개수와 값만 본다.
"""
import os
import re
import sqlite3
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
DB = os.path.join(HERE, "erp.db")


def split(path):
    out, cur, key = {}, [], None
    for ln in open(path, encoding="utf8"):
        m = re.match(r"\s*--\s*Q(\d+)\s*$", ln)
        if m:
            if key:
                out[key] = "".join(cur).strip()
            key, cur = int(m.group(1)), []
        elif key:
            cur.append(ln)
    if key:
        out[key] = "".join(cur).strip()
    return {k: v for k, v in out.items() if re.search(r"\bselect\b|\bwith\b", re.sub(r"--.*", "", v), re.I)}


def run(con, sql):
    cur = con.execute(sql)
    cols = [d[0] for d in cur.description]
    return cols, cur.fetchall()


def norm(rows):
    def v(x):
        if isinstance(x, float):
            return round(x, 2) if x != int(x) else int(x)
        return x
    return sorted((tuple(v(x) for x in r) for r in rows), key=repr)


def table(cols, rows, limit=20):
    print("  " + " | ".join(cols))
    for r in rows[:limit]:
        print("  " + " | ".join("NULL" if x is None else str(x) for x in r))
    if len(rows) > limit:
        print(f"  ... ({len(rows)}행)")


def main():
    if not os.path.exists(DB):
        sys.exit("erp.db가 없습니다. 먼저 python -X utf8 build.py")
    con = sqlite3.connect(DB)
    if len(sys.argv) > 2 and sys.argv[1] == "run":
        cols, rows = run(con, sys.argv[2])
        table(cols, rows, 100)
        return
    ans = split(os.path.join(HERE, "answers", "answers.sql"))
    mine_path = os.path.join(HERE, "mine.sql")
    mine = split(mine_path) if os.path.exists(mine_path) else {}
    only = int(sys.argv[1]) if len(sys.argv) > 1 else None
    ok = 0
    for q in sorted(ans):
        if only and q != only:
            continue
        if q not in mine:
            print(f"Q{q:>2}  -  (안 풂)")
            continue
        try:
            mc, mr = run(con, mine[q])
        except sqlite3.Error as e:
            print(f"Q{q:>2}  X  SQL 오류: {e}")
            continue
        ac, ar = run(con, ans[q])
        if len(mc) == len(ac) and norm(mr) == norm(ar):
            ok += 1
            print(f"Q{q:>2}  O")
        else:
            why = f"열 {len(mc)}개, 정답은 {len(ac)}개" if len(mc) != len(ac) else f"내 결과 {len(mr)}행, 정답 {len(ar)}행"
            print(f"Q{q:>2}  X  ({why})")
            if only:
                print("\n내 결과:")
                table(mc, mr)
                print("\n정답 결과:")
                table(ac, ar)
    if not only:
        print(f"\n{ok}/{len(ans)} 맞음")


main()
