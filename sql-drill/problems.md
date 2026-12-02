# ERP SQL 연습 16문제 (전자부품 제조사 샘플)

이 데이터는 전자부품 제조사를 흉내 낸 **가짜 데이터**입니다. 문제를 풀 때 **기준일은 2026-11-30**입니다.

## 시작
```
python -X utf8 build.py        # erp.db 만들기 (다시 실행하면 처음 상태로)
python -X utf8 check.py run "SELECT * FROM items"     # 쿼리 하나 바로 실행
```
`mine.sql`(직접 만듦, git에 안 올라감)에 아래처럼 적고 `python -X utf8 check.py`로 채점합니다. `check.py 5`처럼 번호를 주면 그 문제만 채점합니다. 틀렸으면 내 결과와 정답 결과를 같이 보여 줍니다.
```sql
-- Q1
SELECT ...;

-- Q2
SELECT ...;
```
채점은 행 순서와 열 이름을 보지 않습니다. **열 개수와 값만** 봅니다. 그래서 문제에 적힌 열을 그 순서대로 내면 됩니다.
`answers/answers.sql`은 정답이니 다 풀기 전에는 열지 마세요.

## 테이블
| 테이블 | 내용 |
|---|---|
| customers(id, name, credit_limit, terms_days) | 고객. 여신 한도, 결제 조건(송장일 + n일) |
| suppliers(id, name, biz_no) | 공급사, 사업자번호 |
| items(id, name, type, std_cost, list_price) | 품목. type: RAW 원자재 / SEMI 반제품 / FG 완제품 |
| bom(parent_id, child_id, qty) | 부품표. parent 1개에 child가 qty개 들어감. 여러 단계 있음(F01 → S01 → R01) |
| sales_orders(id, customer_id, order_date, due_date) | 수주 헤더 |
| so_lines(so_id, line_no, item_id, qty, unit_price) | 수주 라인 |
| shipments(id, so_id, line_no, qty, ship_date) | 출하. 한 라인을 여러 번 나눠 출하하기도 함 |
| purchase_orders(id, supplier_id, order_date) / po_lines(po_id, line_no, item_id, qty, unit_price) | 발주 |
| receipts(id, po_id, line_no, qty, receipt_date) | 입고 |
| production(id, item_id, qty, done_date) | 생산 실적 |
| stock_moves(id, item_id, qty, move_date, ref_type, ref_id) | 재고 원장. 들어오면 +, 나가면 −. OPEN 기초 / RCV 입고 / PROD 생산 / CONS 투입 / SHIP 출하 |
| invoices(id, customer_id, shipment_id, invoice_date, due_date, amount) | 매출 송장(출하 1건 = 송장 1건, 부가세 없음) |
| payments(id, invoice_id, pay_date, amount) | 입금(한 송장에 일부만 입금하기도 함) |
| legacy_stock(item_code, qty) | 옛 ERP에서 뽑아 온 재고 |

---

## 기본 (조인·집계)
**Q1.** 고객별 수주 금액 합계(수량 × 단가). **수주가 없는 고객도 0으로** 나와야 합니다.
열: `고객ID, 고객명, 수주금액`

**Q2.** 한 번도 수주된 적 없는 완제품(FG).
열: `품목ID, 품목명`

**Q3.** 모든 품목의 현재 재고(재고 원장 합계). 원장에 기록이 없는 품목은 0으로 냅니다.
열: `품목ID, 품목명, 재고`

**Q4.** 재고가 마이너스인 품목. 실무에서는 입고 누락이나 투입 과다를 뜻합니다.
열: `품목ID, 재고`

## 수주·출하
**Q5.** 수주 라인별 미출하 잔량. 잔량이 0보다 큰 라인만 냅니다.
열: `수주번호, 라인번호, 품목ID, 수주량, 출하량, 잔량`
> 힌트: 출하가 여러 번 있는 라인이 있습니다. 결과가 이상하면 JOIN한 뒤에 행이 몇 개가 되는지 세어 보세요.

**Q6.** 기준일에 **납기가 지났는데** 아직 다 출하하지 못한 라인과 지연 일수. 지연 일수가 큰 순서로 정렬합니다.
열: `수주번호, 라인번호, 고객명, 납기, 잔량, 지연일수`

## 채권·여신
**Q7.** 고객별 여신 사용액과 한도 초과 여부. **모든 고객**이 나와야 합니다.
- 미수 잔액 = 송장 금액 − 입금액
- 미출하 수주 금액 = 미출하 잔량 × 단가
- 여신 사용액 = 미수 잔액 + 미출하 수주 금액
- 여신 사용액이 한도보다 크면 `'Y'`, 아니면 `'N'`

열: `고객ID, 고객명, 미수잔액, 미출하수주금액, 여신사용액, 한도, 초과여부`

**Q8.** 채권 연령 분석. 남은 금액이 있는 송장만 대상으로 하고, 경과일 = 기준일 − 송장 만기일입니다. 고객별로 구간을 열로 펼칩니다(피벗).
- 미도래: 0일 이하
- 1~15일
- 16~30일
- 31일 이상

열: `고객명, 미도래, 1~15, 16~30, 31+, 합계`

## 매출 분석 (윈도우 함수)
**Q9.** 월별 매출(송장일 기준)과 누적 매출.
열: `월(YYYY-MM), 매출, 누적매출`

**Q10.** 고객별 매출 합계와 순위(RANK, 매출이 큰 순서).
열: `고객명, 매출, 순위`

**Q11.** 원자재별 최근 발주 단가와 직전 발주 단가, 변동액. 발주가 한 번뿐이면 직전 단가와 변동액은 NULL입니다.
열: `품목ID, 최근단가, 직전단가, 변동액`

## BOM·자재 소요 (재귀)
**Q12.** 완제품 F02 1개를 만드는 데 드는 **원자재(RAW)** 총량. 반제품을 거치는 양까지 모두 곱해서 넣습니다.
열: `품목ID, 개당소요량`

**Q13.** 미출하 수주 잔량 전부를 **새로 생산한다고 가정**합니다. 이때 원자재별 총 소요량, 현재 재고, 부족량을 구합니다. 완제품·반제품 재고는 무시하고, 부족량은 0 밑으로 내려가지 않게 합니다.
열: `품목ID, 소요량, 현재재고, 부족량`

## 데이터 이관·정합성
**Q14.** 옛 ERP 재고(legacy_stock)와 새 원장 재고(stock_moves 합계)를 비교합니다. **다른 것만** 냅니다. 한쪽에만 있는 품목도 포함합니다.
열: `품목, 옛재고, 새재고, 차이(새 − 옛, NULL은 0으로)`

**Q15.** 사업자번호가 같은 중복 공급사. 하이픈 유무는 무시합니다. 이관할 때 거래처가 두 번 들어간 경우입니다.
열: `공급사ID, 공급사명, 사업자번호(원래 값)`

**Q16.** 아직 다 입고되지 않은 발주 라인.
열: `발주번호, 라인번호, 품목ID, 공급사명, 발주량, 입고량, 잔량`

---

## 다른 DB에서 쓸 때 (면접 대비)
이 연습은 SQLite 기준입니다. 회사 DB가 무엇인지에 따라 아래 부분만 바꾸면 됩니다.

| | SQLite (여기) | Oracle | MSSQL | PostgreSQL |
|---|---|---|---|---|
| 날짜 차이(일) | `julianday(a) - julianday(b)` | `a - b` (DATE끼리 빼기) | `DATEDIFF(day, b, a)` | `a - b` (date끼리 빼기) |
| 월 뽑기 | `substr(d,1,7)` | `TO_CHAR(d,'YYYY-MM')` | `FORMAT(d,'yyyy-MM')` | `to_char(d,'YYYY-MM')` |
| NULL 대체 | `COALESCE` | `NVL` / `COALESCE` | `ISNULL` / `COALESCE` | `COALESCE` |
| 위에서 n개 | `LIMIT n` | `FETCH FIRST n ROWS ONLY` | `TOP n` | `LIMIT n` |
| 재귀 CTE | `WITH RECURSIVE` | `WITH` (또는 `CONNECT BY`) | `WITH` | `WITH RECURSIVE` |
| 둘 중 큰 값 | `MAX(a,b)` | `GREATEST(a,b)` | `GREATEST(a,b)`(2022+) / CASE | `GREATEST(a,b)` |
| FULL OUTER JOIN | 됨(3.39+) | 됨 | 됨 | 됨 |
