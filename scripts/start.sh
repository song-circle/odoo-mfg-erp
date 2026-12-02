#!/bin/sh
# PostgreSQL(5433)을 켜고 Odoo(8069)를 실행한다. 끄기: Ctrl+C 후 scripts/stop.sh
cd "$(dirname "$0")/.."
tools/pgsql/bin/pg_ctl.exe -D pgdata status >/dev/null 2>&1 || tools/pgsql/bin/pg_ctl.exe -D pgdata -o "-p 5433" -l pgdata/log.txt start
# DB 고르기: ODOO_DB=erp scripts/start.sh (영어 데모 DB). 기본은 한국 회사 DB erp_kr
./venv/Scripts/python.exe odoo/odoo-bin -c odoo.conf -d "${ODOO_DB:-erp_kr}" --dev=xml "$@"
