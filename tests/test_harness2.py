"""Casos de integração com a fonte local do Harness²."""
import json
import os
import subprocess
from pathlib import Path

import pytest


@pytest.fixture
def ciclo(tmp_path, monkeypatch):
    fonte = Path(os.environ.get("HARNESS2_FONTE", "/private/tmp/harness2-trilha-controle"))
    monkeypatch.syspath_prepend(str(fonte))
    monkeypatch.setattr("sys.dont_write_bytecode", True)
    monkeypatch.setenv("TRILHA_CONTROLE_ESTADO", str(tmp_path / "estado"))
    from harness2.demo import DemoAdapter, DemoProposer
    from harness2.core.library import Library
    from trilha_controle.harness2 import executar_tarefa

    adapter = DemoAdapter(tmp_path)
    biblioteca = Library(tmp_path / "biblioteca", "accounting", adapter.substrate.surface())
    prop = DemoProposer(adapter.spec.channels["proposer"])

    def rodar():
        return executar_tarefa("ledger-1", 1, adapter=adapter, prop=prop, runs_root=adapter.spec.runs_root,
                               biblioteca=biblioteca, modo="seq", controle=tmp_path / "controle",
                               aprovadores=tmp_path / "aprovadores")

    return rodar, biblioteca, adapter


def test_licao_trocada_perde_assinatura(tmp_path, ciclo):
    from trilha_controle.cli import main

    rodar, biblioteca, adapter = ciclo
    assert rodar()["aguardando_aprovacao"] == ["adotar"]
    chave = tmp_path / "teste"
    subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(chave)], check=True)
    aprovadores = tmp_path / "aprovadores"
    aprovadores.write_text("teste " + chave.with_suffix(".pub").read_text())
    controle = tmp_path / "controle"
    assert main(["aprovar", str(controle / "plano.json"), "--trilha", str(controle / "trilha.jsonl"),
                 "--etapa", "adotar", "--por", "teste", "--chave", str(chave), "--aprovadores", str(aprovadores)]) == 0
    arq, = adapter.spec.runs_root.rglob("summary.json")
    resumo = json.loads(arq.read_text())
    resumo["selections"]["seq"]["experience"]["lesson"] += " Mudou."
    arq.write_text(json.dumps(resumo))
    assert rodar()["aguardando_aprovacao"] == ["adotar"]
    assert not biblioteca.dir.exists()


def test_trilha_cortada_para_antes_do_motor(tmp_path, ciclo):
    rodar, biblioteca, adapter = ciclo
    rodar()
    trilha = tmp_path / "controle/trilha.jsonl"
    trilha.write_text(trilha.read_text().splitlines()[0] + "\n")
    antes = adapter.execution_count
    from trilha_controle.trilha import TrilhaInvalida
    with pytest.raises(TrilhaInvalida, match="cortada"):
        rodar()
    assert adapter.execution_count == antes and not biblioteca.dir.exists()


def test_retomada_de_registro_interrompido(tmp_path, ciclo, monkeypatch):
    from trilha_controle import executor

    rodar, biblioteca, adapter = ciclo
    gravar = executor.anexar_travado

    def interromper(*args, **campos):
        if campos["etapa_id"] == "proposta-inv1" and campos["tipo"] == "iniciada":
            raise KeyboardInterrupt
        return gravar(*args, **campos)

    with monkeypatch.context() as m:
        m.setattr(executor, "anexar_travado", interromper)
        with pytest.raises(KeyboardInterrupt):
            rodar()
    antes = adapter.execution_count
    resposta = rodar()
    assert resposta["idempotentes"] == ["sondagem-base1"]
    assert resposta["aguardando_aprovacao"] == ["adotar"]
    assert adapter.execution_count == antes and not biblioteca.dir.exists()
