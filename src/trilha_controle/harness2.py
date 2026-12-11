"""Integração opcional no ponto de adoção de run_task do Harness²."""

from __future__ import annotations

import hashlib
import json
import tempfile
from pathlib import Path

from harness2.core.library import Library
from harness2.core.schedule import run_task

from .executor import executar_plano
from .trilha import TrilhaInvalida, caminho_ancora, ler_eventos, travar


def _json(valor):
    return json.dumps(valor, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _resumo(valor):
    return hashlib.sha256(_json(valor).encode()).hexdigest()


def _resumo_entrada(pasta):
    arquivos = {str(p.relative_to(pasta)): hashlib.sha256(p.read_bytes()).hexdigest()
                for p in pasta.rglob("*") if p.is_file()}
    return _resumo(arquivos)


class _Espera:
    """Expõe ao motor a biblioteca aprovada e retém em memória a próxima entrada."""

    def __init__(self, biblioteca):
        self.biblioteca = biblioteca
        self.entrada = None

    def context_dir(self):
        return self.biblioteca.context_dir()

    def add(self, task_id, harness, **campos):
        self.entrada = (task_id, harness, campos)


def _observacoes(modo):
    etapas = {e["label"]: e for e in modo["stages"]}
    lote = []
    fase_anterior = None
    for rotulo in modo["ledger"]["rollouts"]:
        if rotulo not in etapas:
            yield "sondagem", rotulo, None
            continue
        etapa = etapas[rotulo]
        fase = "composição" if etapa["dim"] in {"AGG", "COMPOSE"} else "proposta"
        if fase != fase_anterior:
            yield from lote
            lote.clear()
        yield fase, rotulo, _resumo(etapa)
        lote.append(("sondagem", rotulo, None))
        fase_anterior = fase
    yield from lote


def executar_tarefa(tarefa, k, *, adapter, prop, runs_root, biblioteca: Library,
                    modo, controle: Path, aprovadores=None, **opcoes):
    """Uma pasta de controle por tarefa e modo. Repita após assinar plano.json."""
    controle = controle.resolve()
    controle.mkdir(parents=True, exist_ok=True)
    trilha = controle / "trilha.jsonl"
    # A mesma biblioteca pode atender tarefas com pastas de controle distintas.
    with travar(biblioteca.dir / ".trilha-biblioteca"), travar(controle / "ciclo"):
        if trilha.exists() or caminho_ancora(trilha).exists():
            for evento in ler_eventos(trilha):
                if evento.tipo == "concluida" and evento.etapa_id == "adotar":
                    if (not biblioteca.index.is_file() or
                            _resumo_entrada(biblioteca.entry_dir(tarefa)) != evento.detalhe):
                        raise TrilhaInvalida("A entrada aprovada da biblioteca mudou ou desapareceu.")
        espera = _Espera(biblioteca)
        resultado = run_task(tarefa, k, adapter=adapter, prop=prop, runs_root=runs_root,
                             modes=(modo,), library=espera, **opcoes)
        if resultado.status not in {"ok", "skipped"}:
            raise RuntimeError(f"Harness² encerrou com estado {resultado.status}.")
        identidade = {"tarefa": tarefa, "modo": modo, "k": k, "entradas": resultado.inputs,
                      "origem": str(Path(runs_root).resolve()), "destino": str(biblioteca.dir.resolve())}
        etapas = []
        for fase, rotulo, resumo in _observacoes(resultado.modes[modo]):
            etapas.append({"id": f"{fase}-{rotulo}", "acao": "registrar", "risco": "baixo",
                           "parametros": {**identidade, "resumo": resumo, "rotulo": rotulo}})

        def adotar(etapa):
            tarefa_escolhida, arvore, campos = espera.entrada
            destino = biblioteca.add(tarefa_escolhida, arvore, **campos)
            if destino is None:
                raise RuntimeError("A biblioteca recusou a adoção.")
            return _resumo_entrada(destino)

        selecao = resultado.selections[modo]
        etapas.append({"id": "escolha", "acao": "registrar", "risco": "baixo",
                       "parametros": {**identidade, "rotulo": selecao["chosen_label"],
                                      "execucao": selecao["chosen_run_id"]}})
        if espera.entrada:
            nome, arvore, campos = espera.entrada
            etapas.append({"id": "adotar", "acao": "adotar", "risco": "alto",
                           "parametros": {**identidade, "entrada": _resumo([nome, arvore, campos]),
                                          "escolha": campos["label"], "execucao": campos["run_id"]}})
        plano = _json({"etapas": etapas})
        # O plano público serve para assinar. Executar sempre usa a cópia desta chamada.
        with tempfile.TemporaryDirectory(dir=controle) as pasta:
            copia = Path(pasta) / "plano.json"
            copia.write_text(plano)
            publico = Path(pasta) / "publico"
            publico.write_text(plano)
            publico.replace(controle / "plano.json")
            return executar_plano(copia, trilha, aprovadores=aprovadores,
                                  manipuladores={"adotar": adotar, "registrar": lambda e: "Consta no resumo do Harness²."})
