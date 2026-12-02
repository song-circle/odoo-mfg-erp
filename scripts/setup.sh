#!/bin/sh
# 로컬 개발 환경 한 번에 준비 (Windows + Git Bash 기준, 관리자 권한 불필요).
# 저장소 폴더 안에 PostgreSQL 바이너리, Odoo 19 소스, Python 가상환경을 받고 DB 'erp'를 만든다.
set -e
cd "$(dirname "$0")/.."
PG_VER=18.1-1

if [ ! -x tools/pgsql/bin/pg_ctl.exe ]; then
  mkdir -p tools
  curl -L -o tools/pg.zip "https://get.enterprisedb.com/postgresql/postgresql-$PG_VER-windows-x64-binaries.zip"
  unzip -q tools/pg.zip -d tools && rm tools/pg.zip
fi
[ -d odoo ] || git clone --depth 1 -b 19.0 https://github.com/odoo/odoo.git odoo
if [ ! -d venv ]; then
  python -m venv venv
  ./venv/Scripts/python.exe -m pip install -q --upgrade pip
  ./venv/Scripts/python.exe -m pip install -q -r odoo/requirements.txt
fi
[ -f odoo.conf ] || cp scripts/odoo.conf.example odoo.conf
if [ ! -d pgdata ]; then
  tools/pgsql/bin/initdb.exe -D pgdata -U odoo -A trust -E UTF8 --locale=C
fi
tools/pgsql/bin/pg_ctl.exe -D pgdata status >/dev/null 2>&1 || tools/pgsql/bin/pg_ctl.exe -D pgdata -o "-p 5433" -l pgdata/log.txt start
sleep 2
# 판매·재고·회계·제조·구매 + 데모 데이터, 한국어
./venv/Scripts/python.exe odoo/odoo-bin -c odoo.conf -d erp -i sale_management,stock,account,mrp,purchase \
  --with-demo --load-language=ko_KR --stop-after-init
tools/pgsql/bin/psql.exe -p 5433 -U odoo -d erp -c \
  "update res_partner set lang='ko_KR', tz='Asia/Seoul' where id=(select partner_id from res_users where login='admin');"
echo "준비 끝. scripts/start.sh 로 실행 → http://localhost:8069 (admin / admin)"
