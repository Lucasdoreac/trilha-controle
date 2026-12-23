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
    case "$prova" in
        provas/validar_pacote_ambiental.py|provas/publicar_pacote_ambiental.py)
            if [ -z "${TRILHA_PACOTE:-}" ] || [ -z "${TRILHA_DESTINO:-}" ]; then
                echo "pulado $prova (defina TRILHA_PACOTE e TRILHA_DESTINO para a prova ambiental)"
                continue
            fi
            ;;
    esac
    python3.12 "$prova"
done
