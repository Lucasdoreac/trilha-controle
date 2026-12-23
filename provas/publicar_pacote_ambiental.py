"""Copia um pacote validado para diretório de staging, sem rede nem shell."""
import os
import shutil
from pathlib import Path


def main() -> int:
    origem = Path(os.environ["TRILHA_PACOTE"])
    destino = Path(os.environ["TRILHA_DESTINO"])
    if destino.exists() and any(destino.iterdir()):
        raise SystemExit("Destino já contém dados; publicação recusada")
    destino.mkdir(parents=True, exist_ok=True)
    for caminho in origem.iterdir():
        if caminho.is_file():
            shutil.copy2(caminho, destino / caminho.name)
    print("Pacote validado copiado para staging")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
