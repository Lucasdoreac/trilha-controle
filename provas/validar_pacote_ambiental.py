"""Confere o pacote de dados ambientais sem imprimir conteúdo dos artefatos."""
import hashlib
import json
import os
from pathlib import Path


def main() -> int:
    pasta = Path(os.environ["TRILHA_PACOTE"])
    manifesto = json.loads((pasta / "manifesto.json").read_text(encoding="utf-8"))
    for item in manifesto["arquivos"]:
        caminho = pasta / item["nome"]
        if caminho.parent != pasta or not caminho.is_file():
            raise SystemExit(f"Arquivo ausente ou caminho inválido: {item['nome']}")
        digest = hashlib.sha256(caminho.read_bytes()).hexdigest()
        if digest != item["sha256"]:
            raise SystemExit(f"Hash divergente: {item['nome']}")
    print(f"Manifesto válido: {len(manifesto['arquivos'])} arquivos")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
