#!/bin/sh
set -eu
cd "$(dirname "$0")"
if [ ! -x .venv/bin/python ]; then echo 'Сначала запустите ./setup.sh'; exit 1; fi
exec .venv/bin/python -m uvicorn app.main:app --host 127.0.0.1 --port 8000
