"""Testes da trilha-controle: cada um corresponde a uma afirmação da página."""

from __future__ import annotations

import json
import multiprocessing
import subprocess
import sys
from pathlib import Path

import pytest

from trilha_controle.cli import main
from trilha_controle.executor import EtapaFalhou, PlanoDivergente, calcular_metricas, executar_plano
from trilha_controle.trilha import HASH_GENESIS, TrilhaInvalida, calcular_hash_evento, registrar_evento, verificar_integridade


@pytest.fixture(autouse=True)
def estado(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TRILHA_CONTROLE_ESTADO", str(tmp_path / "estado"))


def anotar(tmp: Path, texto: str) -> list[str]:
    """Comando com efeito visível: acrescenta uma linha num arquivo."""
    return [sys.executable, "-c", f"open({str(tmp / 'efeito')!r},'a').write({texto!r}+'\\n')"]


def efeitos(tmp: Path) -> list[str]:
    arq = tmp / "efeito"
    return arq.read_text().split() if arq.exists() else []


def plano(tmp: Path, *etapas: dict) -> tuple[Path, Path]:
    p = tmp / "plano.json"
    p.write_text(json.dumps({"etapas": list(etapas)}))
    return p, tmp / "t" / "trilha.jsonl"


def dois(tmp: Path) -> tuple[Path, Path]:
    return plano(
        tmp,
        {"id": "ler", "acao": "ler", "risco": "baixo", "comando": anotar(tmp, "ler")},
        {"id": "apagar", "acao": "apagar", "risco": "irreversivel", "depende_de": ["ler"], "comando": anotar(tmp, "apagar")},
    )


def pessoa(tmp: Path, nome: str) -> Path:
    chave = tmp / f"chave-{nome}"
    subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C", nome, "-f", str(chave)], check=True)
    return chave


@pytest.fixture
def ana(tmp_path: Path) -> tuple[Path, Path]:
    chave = pessoa(tmp_path, "ana")
    aprovadores = tmp_path / "aprovadores"
    aprovadores.write_text("ana " + chave.with_suffix(".pub").read_text())
    return chave, aprovadores


def aprovar(p: Path, t: Path, chave: Path, aprovadores: Path, por: str = "ana", etapa: str = "apagar") -> int:
    return main(["aprovar", str(p), "--trilha", str(t), "--etapa", etapa, "--por", por, "--chave", str(chave), "--aprovadores", str(aprovadores)])


def test_executa_de_verdade_para_no_risco_e_nao_repete(tmp_path: Path, ana: tuple[Path, Path]) -> None:
    p, t = dois(tmp_path)
    assert main(["executar", str(p), "--trilha", str(t)]) == 3
    assert efeitos(tmp_path) == ["ler"]
    assert aprovar(p, t, *ana) == 0
    for _ in range(2):
        assert main(["executar", str(p), "--trilha", str(t), "--aprovadores", str(ana[1])]) == 0
    assert efeitos(tmp_path) == ["ler", "apagar"]
    assert verificar_integridade(t)[0]
    assert calcular_metricas(t)["concluidas"] == 2


def test_acao_sem_executor_falha_em_vez_de_fingir(tmp_path: Path) -> None:
    p, t = plano(tmp_path, {"id": "a", "acao": "nao_existe", "risco": "baixo"})
    assert main(["executar", str(p), "--trilha", str(t)]) == 1
    assert calcular_metricas(t)["concluidas"] == 0
    assert calcular_metricas(t)["falhas"] == 1


def test_comando_com_erro_vira_falha_e_pode_tentar_de_novo(tmp_path: Path) -> None:
    marca = tmp_path / "ok"
    p, t = plano(tmp_path, {"id": "a", "acao": "x", "risco": "baixo", "comando": ["test", "-e", str(marca)]})
    assert main(["executar", str(p), "--trilha", str(t)]) == 1
    marca.touch()
    assert main(["executar", str(p), "--trilha", str(t)]) == 0


def test_limite_de_tempo(tmp_path: Path) -> None:
    p, t = plano(tmp_path, {"id": "a", "acao": "x", "risco": "baixo", "comando": ["sleep", "5"], "limite_s": 0.1})
    with pytest.raises(EtapaFalhou, match="limite"):
        executar_plano(p, t)


def test_estranho_nao_aprova_em_nome_de_ninguem(tmp_path: Path, ana: tuple[Path, Path]) -> None:
    p, t = dois(tmp_path)
    executar_plano(p, t)
    assert aprovar(p, t, pessoa(tmp_path, "intruso"), ana[1]) == 1
    registrar_evento(t, etapa_id="apagar", chave_idempotencia="apagar", tipo="aprovado_humano", risco="irreversivel", detalhe="", ator="ana")
    assert executar_plano(p, t, aprovadores=ana[1])["aguardando_aprovacao"] == ["apagar"]


def test_sem_lista_de_aprovadores_nada_arriscado_roda(tmp_path: Path, ana: tuple[Path, Path]) -> None:
    p, t = dois(tmp_path)
    executar_plano(p, t)
    aprovar(p, t, *ana)
    assert executar_plano(p, t)["aguardando_aprovacao"] == ["apagar"]


@pytest.mark.parametrize("mudanca", [{"parametros": {"alvo": "tudo"}}, {"comando": ["rm"]}, {"risco": "alto"}])
def test_plano_trocado_depois_do_sim_perde_a_aprovacao(tmp_path: Path, ana: tuple[Path, Path], mudanca: dict) -> None:
    p, t = dois(tmp_path)
    executar_plano(p, t)
    aprovar(p, t, *ana)
    dados = json.loads(p.read_text())
    dados["etapas"][1].update(mudanca)
    p.write_text(json.dumps(dados))
    assert executar_plano(p, t, aprovadores=ana[1])["aguardando_aprovacao"] == ["apagar"]


def test_aprovacao_de_outra_trilha_nao_vale(tmp_path: Path, ana: tuple[Path, Path]) -> None:
    p, t = dois(tmp_path)
    executar_plano(p, t)
    aprovar(p, t, *ana)
    assinatura = json.loads(t.read_text().splitlines()[-1])["dados"]
    outra = tmp_path / "outra.jsonl"
    executar_plano(p, outra)
    registrar_evento(outra, etapa_id="apagar", chave_idempotencia="apagar", tipo="aprovado_humano", risco="irreversivel", detalhe="", ator="ana", dados=assinatura)
    assert executar_plano(p, outra, aprovadores=ana[1])["aguardando_aprovacao"] == ["apagar"]


def test_etapa_concluida_que_muda_e_recusada(tmp_path: Path) -> None:
    p, t = plano(tmp_path, {"id": "a", "acao": "x", "risco": "baixo", "comando": ["true"]})
    executar_plano(p, t)
    plano(tmp_path, {"id": "a", "acao": "x", "risco": "baixo", "comando": ["echo", "outra"]})
    with pytest.raises(PlanoDivergente):
        executar_plano(p, t)


def test_etapa_interrompida_no_meio_espera_pessoa(tmp_path: Path, ana: tuple[Path, Path]) -> None:
    p, t = plano(tmp_path, {"id": "apagar", "acao": "cobrar", "risco": "baixo", "comando": ["true"]})

    def queda(_: object) -> str:
        raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        executar_plano(p, t, manipuladores={"cobrar": queda})
    assert executar_plano(p, t)["aguardando_aprovacao"] == ["apagar"]
    aprovar(p, t, *ana)
    assert executar_plano(p, t, aprovadores=ana[1])["executadas"] == ["apagar"]


def _reescrever(t: Path) -> None:
    anterior, novas = HASH_GENESIS, []
    for linha in t.read_text().splitlines():
        d = json.loads(linha)
        d.pop("hash_atual")
        d.update(ator="intruso", hash_anterior=anterior)
        anterior = d["hash_atual"] = calcular_hash_evento(d)
        novas.append(json.dumps(d))
    t.write_text("\n".join(novas) + "\n")


def _acrescentar(t: Path) -> None:
    d = json.loads(t.read_text().splitlines()[-1])
    d.update(seq=d["seq"] + 1, tipo="aprovado_humano", hash_anterior=d.pop("hash_atual"))
    d["hash_atual"] = calcular_hash_evento(d)
    with t.open("a") as arq:
        arq.write(json.dumps(d) + "\n")


ATAQUES = {
    "editar": lambda t: t.write_text(t.read_text().replace('"executor"', '"intruso"', 1)),
    "cortar": lambda t: t.write_text("\n".join(t.read_text().splitlines()[:-1]) + "\n"),
    "esvaziar": lambda t: t.write_text(""),
    "apagar": lambda t: t.unlink(),
    "reescrever": _reescrever,
    "acrescentar": _acrescentar,
}


@pytest.mark.parametrize("ataque", ATAQUES)
def test_acusa_adulteracao_e_se_recusa_a_executar(tmp_path: Path, ataque: str) -> None:
    p, t = dois(tmp_path)
    executar_plano(p, t)
    assert verificar_integridade(t)[0]
    ATAQUES[ataque](t)
    assert main(["verificar", str(t)]) == 2
    with pytest.raises(TrilhaInvalida):
        executar_plano(p, t)
    assert efeitos(tmp_path) == ["ler"]


def _gravar(t: Path, i: int) -> None:
    registrar_evento(t, etapa_id=str(i), chave_idempotencia=str(i), tipo="concluida", risco="baixo", detalhe="")


def _executar(p: Path, t: Path) -> None:
    executar_plano(p, t)


def test_gravacoes_e_execucoes_simultaneas(tmp_path: Path) -> None:
    p, t = plano(tmp_path, {"id": "a", "acao": "x", "risco": "baixo", "comando": anotar(tmp_path, "uma")})
    ctx = multiprocessing.get_context("fork")
    procs = [ctx.Process(target=_gravar, args=(t, i)) for i in range(8)] + [ctx.Process(target=_executar, args=(p, t)) for _ in range(4)]
    for x in procs:
        x.start()
    for x in procs:
        x.join()
    assert all(x.exitcode == 0 for x in procs)
    assert verificar_integridade(t)[0]
    assert efeitos(tmp_path) == ["uma"]


def test_simulacao_nao_grava_nem_executa(tmp_path: Path) -> None:
    p, t = dois(tmp_path)
    assert main(["executar", str(p), "--trilha", str(t), "--simular"]) == 3
    assert not t.exists()
    assert efeitos(tmp_path) == []


def test_plano_com_chave_repetida_e_recusado(tmp_path: Path) -> None:
    p, t = plano(tmp_path, {"id": "a", "acao": "x", "risco": "baixo"}, {"id": "a", "acao": "y", "risco": "baixo"})
    assert main(["executar", str(p), "--trilha", str(t)]) == 1
