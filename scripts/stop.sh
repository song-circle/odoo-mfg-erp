#!/bin/sh
cd "$(dirname "$0")/.."
tools/pgsql/bin/pg_ctl.exe -D pgdata stop
