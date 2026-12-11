"""Testes da trilha-controle."""

from __future__ import annotations

import json
from pathlib import Path

from trilha_controle.cli import main
from trilha_controle.executor import aprovar_etapa, calcular_metricas, executar_plano
from trilha_controle.trilha import verificar_integridade


def _gravar_plano(caminho: Path) -> None:
    caminho.write_text(
        json.dumps(
            {
                "etapas": [
                    {"id": "ler", "acao": "ler", "risco": "baixo", "chave_idempotencia": "k1"},
                    {
                        "id": "aplicar",
                        "acao": "aplicar",
                        "risco": "irreversivel",
                        "chave_idempotencia": "k2",
                        "depende_de": ["ler"],
                    },
                ]
            }
        ),
        encoding="utf-8",
    )


def test_trava_acao_irreversivel_e_libera_apos_aprovacao(tmp_path: Path) -> None:
    plano = tmp_path / "plano.json"
    trilha = tmp_path / "trilha.jsonl"
    _gravar_plano(plano)

    r1 = executar_plano(plano, trilha)
    assert r1["executadas"] == ["ler"]
    assert r1["aguardando_aprovacao"] == ["aplicar"]

    aprovar_etapa(trilha, "aplicar", "k2", "hako", risco="irreversivel")
    r2 = executar_plano(plano, trilha)
    assert r2["idempotentes"] == ["ler"]
    assert r2["executadas"] == ["aplicar"]

    # Terceira execução não repete nada (idempotência completa)
    r3 = executar_plano(plano, trilha)
    assert r3["idempotentes"] == ["ler", "aplicar"]
    assert r3["executadas"] == []

    ok, _ = verificar_integridade(trilha)
    assert ok is True
    metricas = calcular_metricas(trilha)
    assert metricas["concluidas"] == 2
    assert metricas["aguardando_aprovacao"] == 1


def test_detecta_adulteracao_na_trilha_sha256(tmp_path: Path) -> None:
    plano = tmp_path / "plano.json"
    trilha = tmp_path / "trilha.jsonl"
    _gravar_plano(plano)
    executar_plano(plano, trilha)

    linhas = trilha.read_text(encoding="utf-8").splitlines()
    dados = json.loads(linhas[0])
    dados["ator"] = "intruso"
    alterada = json.dumps(dados, ensure_ascii=False)
    trilha.write_text("\n".join([alterada] + linhas[1:]) + "\n", encoding="utf-8")

    ok, msg = verificar_integridade(trilha)
    assert ok is False
    assert "Adulteração detectada" in msg
    assert main(["verificar", str(trilha)]) == 2


def test_simulacao_nao_grava_trilha_e_cli_retorna_3_quando_pausa(tmp_path: Path) -> None:
    plano = tmp_path / "plano.json"
    trilha = tmp_path / "trilha.jsonl"
    _gravar_plano(plano)

    assert main(["executar", str(plano), "--trilha", str(trilha), "--simular"]) == 3
    assert not trilha.exists()
