"""Aprovação assinada com chave SSH, presa ao conteúdo exato da etapa e a uma trilha."""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import tempfile
from pathlib import Path

from .modelos import EtapaPlano, EventoTrilha

ESPACO = "trilha-controle"


class AprovacaoInvalida(RuntimeError):
    """A assinatura não confere."""


def diretorio_efetivo(etapa: EtapaPlano, base: Path | None = None) -> Path:
    """Pasta em que o comando roda: a declarada (relativa ao plano) ou a pasta atual."""
    if not etapa.diretorio_trabalho:
        return Path.cwd()
    return ((base or Path.cwd()) / etapa.diretorio_trabalho).resolve()


def entradas_ausentes(etapa: EtapaPlano, base: Path | None = None) -> list[str]:
    """Entradas declaradas que não existem onde o comando vai procurá-las."""
    diretorio = diretorio_efetivo(etapa, base)
    return [entrada for entrada in etapa.entradas if not (diretorio / entrada).exists()]


def resumo_etapa(etapa: EtapaPlano, base: Path | None = None) -> str:
    """Impressão digital da declaração e do contexto externo selecionado."""
    declaracao = etapa.para_dict()
    if etapa.entradas or etapa.ambiente or etapa.segredos or etapa.diretorio_trabalho:
        diretorio = diretorio_efetivo(etapa, base)
        arquivos: list[dict[str, str]] = []
        for entrada in sorted(etapa.entradas):
            alvo = (diretorio / entrada).resolve()
            if alvo.is_file():
                arquivos.append({"caminho": entrada, "sha256": hashlib.sha256(alvo.read_bytes()).hexdigest()})
            elif alvo.is_dir():
                for arquivo in sorted(alvo.rglob("*")):
                    item = {"caminho": f"{entrada}/{arquivo.relative_to(alvo)}"}
                    if arquivo.is_symlink():
                        item["atalho"] = os.readlink(arquivo)
                    if arquivo.is_file():
                        item["sha256"] = hashlib.sha256(arquivo.read_bytes()).hexdigest()
                    if len(item) > 1:
                        arquivos.append(item)
            else:
                arquivos.append({"caminho": entrada, "estado": "ausente"})
        variaveis = {}
        for nome in sorted(set(etapa.ambiente)):
            valor = os.environ.get(nome)
            variaveis[nome] = hashlib.sha256(valor.encode()).hexdigest() if valor is not None else None
        declaracao["contexto"] = {
            "diretorio_trabalho": str(diretorio),
            "entradas": arquivos,
            "ambiente": variaveis,
            "segredos": sorted(set(etapa.segredos)),
        }
    bruto = json.dumps(declaracao, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(bruto.encode()).hexdigest()


def mensagem(trilha_id: str, seq: int, etapa: EtapaPlano, base: Path | None = None, decisao: str | None = None) -> bytes:
    """O que a pessoa assina: esta trilha, esta posição e esta etapa."""
    sufixo = f"{decisao}\n" if decisao else ""
    return f"{ESPACO}\n{trilha_id}\n{seq}\n{resumo_etapa(etapa, base)}\n{sufixo}".encode()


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


def aprovacao_vale(evento: EventoTrilha, trilha_id: str, etapa: EtapaPlano, aprovadores: Path, base: Path | None = None) -> bool:
    """Uma aprovação só vale para a mesma trilha, posição e etapa que foram assinadas."""
    assinatura = evento.dados.get("assinatura")
    if not isinstance(assinatura, str):
        return False
    decisao = evento.dados.get("decisao")
    if decisao is not None and decisao not in {"executar_novamente", "reconhecer_como_feito"}:
        return False
    return assinatura_confere(mensagem(trilha_id, evento.seq, etapa, base, decisao), assinatura, evento.ator, aprovadores)
