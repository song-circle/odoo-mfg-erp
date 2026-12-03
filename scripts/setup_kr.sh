#!/bin/sh
# 한국 회사 DB(기본 erp_kr)를 처음부터 만든다. scripts/setup.sh로 환경을 먼저 준비해야 한다.
#   scripts/setup_kr.sh            DB가 이미 있으면 멈춤
#   scripts/setup_kr.sh --force    지우고 다시 만듦 (Odoo 서버는 꺼 둘 것)
# 순서가 중요하다: 회사 국가를 한국으로 바꾼 다음 회계를 깔아야 한국 계정과목(l10n_kr)이 자동으로 깔리고,
# 전표가 생기기 전에 kr_ui를 깔아야 '부가세 별도 가격'으로 바꿀 수 있다.
set -e
cd "$(dirname "$0")/.."
DB=${ODOO_DB:-erp_kr}
PSQL="tools/pgsql/bin/psql.exe -p 5433 -U odoo -d postgres -tAc"
ODOO="./venv/Scripts/python.exe odoo/odoo-bin -c odoo.conf -d $DB --http-port=8070"
export PYTHONUTF8=1

tools/pgsql/bin/pg_ctl.exe -D pgdata status >/dev/null 2>&1 || tools/pgsql/bin/pg_ctl.exe -D pgdata -o "-p 5433" -l pgdata/log.txt start
if [ "$($PSQL "select 1 from pg_database where datname='$DB'")" = "1" ]; then
  [ "$1" = "--force" ] || { echo "$DB가 이미 있습니다. 다시 만들려면 --force (서버를 먼저 끄세요)"; exit 1; }
  $PSQL "drop database \"$DB\""
  rm -rf "filestore/filestore/$DB"
fi

echo "1/5 기본 DB"
$ODOO -i base --load-language=ko_KR --stop-after-init
echo "2/5 한국 회사로 설정"
./venv/Scripts/python.exe odoo/odoo-bin shell -c odoo.conf -d "$DB" --no-http < scripts/kr_company.py
echo "3/5 판매·재고·회계(한국 계정과목)·제조·구매 + 내 모듈"
$ODOO -i sale_management,stock,account,mrp,purchase,kr_ui,order_watch,material_plan,lot_trace,stock_ledger,incoming_qc,mfg_cost,purchase_approval --stop-after-init
tools/pgsql/bin/psql.exe -p 5433 -U odoo -d "$DB" -c "update res_company set account_use_credit_limit = true"
echo "4/5 옛 ERP 데이터 이관 (Odoo 서버를 잠깐 띄움)"
$ODOO --http-port=8071 &
PID=$!
until curl -s -o /dev/null http://127.0.0.1:8071/web/login; do sleep 2; done
ODOO_URL=http://127.0.0.1:8071 ODOO_DB=$DB python -X utf8 migration/legacy/build_legacy.py
ODOO_URL=http://127.0.0.1:8071 ODOO_DB=$DB MIG_CUTOVER=2026-10-31 python -X utf8 migration/migrate.py all
kill $PID
echo "5/5 영업 상황(수주·출하·청구), 자재 소요 계획(공급사, 큰 수주), 로트 추적 이력, 수입검사, 10·11월 재고 마감, 구매 품의·결재"
./venv/Scripts/python.exe odoo/odoo-bin shell -c odoo.conf -d "$DB" --no-http < scripts/demo_kr.py
./venv/Scripts/python.exe odoo/odoo-bin shell -c odoo.conf -d "$DB" --no-http < scripts/demo_plan.py
./venv/Scripts/python.exe odoo/odoo-bin shell -c odoo.conf -d "$DB" --no-http < scripts/demo_lots.py
./venv/Scripts/python.exe odoo/odoo-bin shell -c odoo.conf -d "$DB" --no-http < scripts/demo_iqc.py
./venv/Scripts/python.exe odoo/odoo-bin shell -c odoo.conf -d "$DB" --no-http < scripts/demo_close.py
./venv/Scripts/python.exe odoo/odoo-bin shell -c odoo.conf -d "$DB" --no-http < scripts/demo_approval.py
echo "끝. scripts/start.sh → http://localhost:8069 (admin / admin)"
