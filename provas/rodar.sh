#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
export PYTHONDONTWRITEBYTECODE=1
unset PYTHONOPTIMIZE
export UV_OFFLINE=1 UV_PYTHON_DOWNLOADS=never
fonte="$PWD/.venv/fontes/harness2"
[ -d "$fonte" ] || fonte=/private/tmp/harness2-trilha-controle
export HARNESS2_FONTE="${HARNESS2_FONTE:-$fonte}"
if [ ! -f "$HARNESS2_FONTE/harness2/core/schedule.py" ]; then
    echo "Indique o clone local do Harness² em HARNESS2_FONTE." >&2
    exit 1
fi
uv run --with pytest pytest -q
for prova in provas/*.py; do
    python3.12 "$prova"
done
