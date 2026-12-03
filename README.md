# odoo-mfg-erp

전자부품 제조업을 가정한 **Odoo 19 ERP 커스터마이징** 작업 공간입니다. 업무 흐름(수주 → 출하 → 청구 → 입금, 구매 → 입고, 부품표 → 생산)을 SQL로 먼저 풀어 보고, 같은 로직을 Odoo 모듈로 옮깁니다.

## 구성

| 폴더 | 내용 | 상태 |
|---|---|---|
| [`sql-drill/`](sql-drill/) | 제조업 ERP SQL 16문제: 미출하 잔량, 납기 지연, 여신 한도, 채권 연령, 윈도우 함수, BOM 재귀 전개, 이관 검증. 샘플 DB 생성·자동 채점 포함 | ✅ |
| [`addons/order_watch/`](addons/order_watch/) | 미출하·납기 지연 목록, 수주 확정 시 여신 한도 차단, 채권 연령 분석(SQL 뷰). 테스트 8개, 한국어 번역 | ✅ |
| [`addons/material_plan/`](addons/material_plan/) | 자재 소요 계획: 열린 수주를 BOM 모든 단계로 전개해 날짜별 순소요(가장 깊은 단계에서 한 번 계산), 리드타임을 거꾸로 빼서 발주 기한·늦음 표시, 공급사 최소 주문 수량, 견적 요청·제조 오더 만들기(두 번 눌러도 중복 없음), 기존 발주·제조 오더 재일정 메시지(앞당김·미룸·취소). 테스트 9개, 한국어 번역 | ✅ |
| [`addons/lot_trace/`](addons/lot_trace/) | 로트 추적 품질 조사: 불량 신고 로트들이 함께 쓴 부품 로트 찾기(원인 후보, 범위 좁은 순), 의심 로트로 만든 모든 로트·출하 고객(반품 뺀 수량)·남은 재고, 격리 위치로 내부 이동 만들기. 테스트 6개, 한국어 번역 | ✅ |
| [`addons/stock_ledger/`](addons/stock_ledger/) | 재고 수불부: 기간·창고별로 품목마다 기초 → 입고(구매·생산·반품·기타) → 출고(판매·생산 투입·기타) → 기말 수량·금액, 현재고와 맞는지 차이 칸, 근거 이동 내역, 가로 A4 PDF([예시](docs/stock-ledger-sample.pdf)). 월 마감: 월 총평균 단가로 출고·기말 금액 확정, 전달 기말 → 기초, Odoo 평가와 차이, 마감한 달 재고 이동 잠금. 테스트 9개, 한국어 번역 | ✅ |
| [`addons/incoming_qc/`](addons/incoming_qc/) | 수입검사: 표시한 구매 부품은 입고 즉시 재고 밖 검사 대기로, ISO 2859-1 샘플 크기·합격 판정 개수(AQL), 판정 후 재고 또는 불합격 위치, 공급사 반품·특채(관리자, 사유 필수), 공급사별 불합격률·PPM. 테스트 7개, 한국어 번역 | ✅ |
| [`addons/mfg_cost/`](addons/mfg_cost/) | 제조원가 계산: 월 마감 때 제조 오더마다 재료비(부품 소비 × 그달 총평균 단가) + 가공비(그달 총액을 표준 공수로 배부), 부품 → 반제품 → 완제품 순서(위상 정렬)로 계산해 생산 입고 금액을 실제원가로, 오더별 원가 계산서와 표준원가 차이. 테스트 4개, 한국어 번역 | ✅ |
| [`addons/purchase_approval/`](addons/purchase_approval/) | 구매 품의·결재: 현업이 품의 작성 → 금액별 결재선(팀장·공장장·대표) 순서대로 승인, 반려(사유 필수)·재상신 회차 이력, 대결, 승인되면 공급사별 견적 요청, 한도 이상 발주는 승인된 품의 없이·승인 금액 초과로 확정 불가. 테스트 6개, 한국어 번역 | ✅ |
| [`addons/kr_ui/`](addons/kr_ui/) | 한국 사용 편의: 사업자등록번호 라벨·000-00-00000 형식, 부가세 별도 가격(B2B), 세금 이름 한국어. 테스트 5개 | ✅ |
| [`migration/`](migration/) | 옛 ERP(SQLite) → Odoo 이관: 정제 규칙 8개와 점검 보고서, JSON-RPC 적재(다시 돌려도 안전), 거래처·품목·BOM·재고·채권 키별 검증 보고서. 테스트 9개 | ✅ |
| [`scripts/`](scripts/) | Windows에서 설치 없이 로컬 Odoo 띄우기(PostgreSQL 바이너리 + Odoo 소스 + venv) | ✅ |

## 로컬 실행 (Windows, Git Bash)

필요한 것: Python 3.10 이상, Git. 관리자 권한·Docker 없이 이 폴더 안에만 받습니다.

```sh
scripts/setup.sh   # 처음 한 번: PostgreSQL 18, Odoo 19 소스, venv, 한국 회사 DB 'erp_kr'
scripts/start.sh   # http://localhost:8069  (admin / admin)
scripts/stop.sh    # PostgreSQL 끄기 (Odoo는 Ctrl+C)
```

`erp_kr`은 가상의 한국 전자부품 회사(원화, 한국 계정과목 `l10n_kr`, 부가세 별도 가격)입니다. 옛 ERP 데이터를 [이관 도구](migration/)로 옮기고, 수주·출하·청구 상황과 자재 소요 계획용 데이터(공급사, 확정 발주, 큰 수주)까지 만들어 둡니다. 처음부터 다시 만들려면 `scripts/setup_kr.sh --force`(서버를 끈 상태). 견적서·청구서 PDF 출력용 wkhtmltopdf도 `tools/`에 같이 받습니다([청구서 PDF 예시](docs/invoice-sample.pdf)).

![한국 회사 DB 판매 화면](docs/kr-order.png)

Odoo 기본 영어 데모 DB도 볼 수 있습니다: `./venv/Scripts/python.exe odoo/odoo-bin -c odoo.conf -d erp -i sale_management,stock,account,mrp,purchase,order_watch,material_plan,lot_trace,stock_ledger,incoming_qc,mfg_cost,purchase_approval --with-demo --stop-after-init` 후 `ODOO_DB=erp scripts/start.sh`.

SQL 연습만 하려면 Python만 있으면 됩니다.

```sh
cd sql-drill
python -X utf8 build.py     # 샘플 DB(erp.db)
python -X utf8 check.py     # mine.sql 채점
```

## 원칙
- 금액·수량 계산 로직은 테스트로 검증합니다(SQL 연습은 정답 결과 비교, 모듈은 Odoo 테스트).
- 표준 기능을 먼저 쓰고, 빈 곳만 모듈로 채웁니다. 예: Community 버전에는 채권 연령 분석 보고서가 없어서 SQL 뷰로 만듭니다.
- 샘플 데이터는 모두 가상의 회사·거래처입니다.
- 로컬 서버는 127.0.0.1에만 열립니다(데모 계정이 admin/admin이라 같은 네트워크에 노출하지 않음).
