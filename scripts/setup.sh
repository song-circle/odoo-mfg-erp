#!/bin/sh
# 로컬 개발 환경 한 번에 준비 (Windows + Git Bash 기준, 관리자 권한 불필요).
# 저장소 폴더 안에 PostgreSQL 바이너리, Odoo 19 소스, Python 가상환경을 받고 한국 회사 DB 'erp_kr'을 만든다.
set -e
cd "$(dirname "$0")/.."
PG_VER=18.1-1

if [ ! -x tools/pgsql/bin/pg_ctl.exe ]; then
  mkdir -p tools
  curl -L -o tools/pg.zip "https://get.enterprisedb.com/postgresql/postgresql-$PG_VER-windows-x64-binaries.zip"
  unzip -q tools/pg.zip -d tools && rm tools/pg.zip
fi
if [ ! -x tools/wkhtmltox/bin/wkhtmltopdf.exe ]; then
  # PDF 출력(견적서·청구서 인쇄)용. Odoo 권장 0.12.6(패치된 Qt). 설치 프로그램을 실행하지 않고 반디집으로 풀기만 한다.
  curl -L -o tools/wk.exe https://github.com/wkhtmltopdf/packaging/releases/download/0.12.6-1/wkhtmltox-0.12.6-1.msvc2015-win64.exe
  "/c/Program Files/Bandizip/bz.exe" x -o:tools/wkhtmltox -y tools/wk.exe && rm tools/wk.exe \
    || echo "wkhtmltopdf 압축 풀기 실패: tools/wk.exe를 7-Zip 등으로 tools/wkhtmltox에 풀어 주세요(PDF 출력만 영향)"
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
# 한국 회사 DB(erp_kr): 한국 계정과목, 이관 데이터, 영업 상황까지
scripts/setup_kr.sh
