#!/bin/sh
set -eu
cd "$(dirname "$0")"
python -m venv .venv
.venv/bin/python -m pip install -e '.[test]'
printf '\nУстановка завершена. Запуск: ./start.sh\n'
