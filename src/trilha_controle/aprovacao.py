"""Aprovação assinada com chave SSH, presa ao conteúdo exato da etapa e a uma trilha."""

from __future__ import annotations

import hashlib
import json
import subprocess
import tempfile
from pathlib import Path

from .modelos import EtapaPlano, EventoTrilha

ESPACO = "trilha-controle"


class AprovacaoInvalida(RuntimeError):
    """A assinatura não confere."""


def resumo_etapa(etapa: EtapaPlano) -> str:
    """Impressão digital de tudo o que a etapa declara."""
    bruto = json.dumps(etapa.para_dict(), ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(bruto.encode()).hexdigest()


def mensagem(trilha_id: str, seq: int, etapa: EtapaPlano) -> bytes:
    """O que a pessoa assina: esta trilha, esta posição e esta etapa."""
    return f"{ESPACO}\n{trilha_id}\n{seq}\n{resumo_etapa(etapa)}\n".encode()


def assinar(conteudo: bytes, chave: Path) -> str:
    """Assina com ssh-keygen, que pede a senha da chave no terminal."""
    with tempfile.TemporaryDirectory() as pasta:
        arq = Path(pasta) / "aprovacao"
        arq.write_bytes(conteudo)
        r = subprocess.run(["ssh-keygen", "-q", "-Y", "sign", "-f", str(chave), "-n", ESPACO, str(arq)], stdout=subprocess.DEVNULL)
        if r.returncode:
            raise AprovacaoInvalida("A chave não assinou a aprovação.")
        return arq.with_name("aprovacao.sig").read_text()


def assinatura_confere(conteudo: bytes, assinatura: str, por: str, aprovadores: Path) -> bool:
    """Confere a assinatura contra o arquivo de pessoas autorizadas."""
    with tempfile.TemporaryDirectory() as pasta:
        sig = Path(pasta) / "sig"
        sig.write_text(assinatura)
        r = subprocess.run(
            ["ssh-keygen", "-Y", "verify", "-f", str(aprovadores), "-I", por, "-n", ESPACO, "-s", str(sig)],
            input=conteudo, capture_output=True,
        )
        return r.returncode == 0


def aprovacao_vale(evento: EventoTrilha, trilha_id: str, etapa: EtapaPlano, aprovadores: Path) -> bool:
    """Uma aprovação só vale para a mesma trilha, posição e etapa que foram assinadas."""
    assinatura = evento.dados.get("assinatura")
    if not isinstance(assinatura, str):
        return False
    return assinatura_confere(mensagem(trilha_id, evento.seq, etapa), assinatura, evento.ator, aprovadores)
