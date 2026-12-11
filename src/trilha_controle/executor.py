"""Motor declarativo de reconciliação, idempotência e métricas."""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any, Callable

from .modelos import EtapaPlano, NivelRisco
from .politica import PoliticaExecucao
from .trilha import ler_eventos, registrar_evento

ManipuladorEtapa = Callable[[EtapaPlano], str]


def carregar_plano(caminho: Path) -> list[EtapaPlano]:
    """Lê plano JSON e valida IDs e dependências declaradas."""
    bruto = json.loads(caminho.read_text(encoding="utf-8"))
    etapas = [
        EtapaPlano(
            id=str(item["id"]),
            acao=str(item["acao"]),
            risco=NivelRisco(str(item["risco"])),
            chave_idempotencia=str(item.get("chave_idempotencia") or item["id"]),
            depende_de=[str(d) for d in item.get("depende_de", [])],
            parametros=dict(item.get("parametros", {})),
        )
        for item in bruto.get("etapas", [])
    ]
    ids = {e.id for e in etapas}
    for e in etapas:
        for dep in e.depende_de:
            if dep not in ids:
                raise ValueError(f"Etapa '{e.id}' depende de etapa inexistente '{dep}'.")
    return etapas


def _ordenar_etapas(etapas: list[EtapaPlano]) -> list[EtapaPlano]:
    mapa = {e.id: e for e in etapas}
    visitados: dict[str, str] = {}
    ordem: list[EtapaPlano] = []

    def visitar(eid: str) -> None:
        estado = visitados.get(eid)
        if estado == "feito":
            return
        if estado == "visitando":
            raise ValueError(f"Ciclo de dependências detectado envolvendo '{eid}'.")
        visitados[eid] = "visitando"
        for dep in mapa[eid].depende_de:
            visitar(dep)
        visitados[eid] = "feito"
        ordem.append(mapa[eid])

    for e in etapas:
        visitar(e.id)
    return ordem


def _manipulador_padrao(etapa: EtapaPlano) -> str:
    return f"Ação '{etapa.acao}' aplicada com parâmetros {json.dumps(etapa.parametros, ensure_ascii=False, sort_keys=True)}."


def aprovar_etapa(caminho_trilha: Path, etapa_id: str, chave_idempotencia: str, por: str, risco: str = "alto") -> None:
    """Registra aprovação humana explícita na trilha encadeada."""
    registrar_evento(
        caminho_trilha,
        etapa_id=etapa_id,
        chave_idempotencia=chave_idempotencia,
        tipo="aprovado_humano",
        risco=risco,
        detalhe=f"Aprovação registrada por {por}.",
        ator=por,
    )


def executar_plano(
    caminho_plano: Path,
    caminho_trilha: Path,
    *,
    politica: PoliticaExecucao | None = None,
    simular: bool = False,
    manipuladores: dict[str, ManipuladorEtapa] | None = None,
) -> dict[str, Any]:
    """Reconcilia e executa o plano respeitando idempotência, dependências e política."""
    politica_efetiva = politica or PoliticaExecucao()
    etapas = _ordenar_etapas(carregar_plano(caminho_plano))
    eventos_previos = ler_eventos(caminho_trilha)

    concluidas_chaves = {ev.chave_idempotencia for ev in eventos_previos if ev.tipo == "concluida"}
    aprovadas_chaves = {ev.chave_idempotencia for ev in eventos_previos if ev.tipo == "aprovado_humano"}
    concluidas_ids = {ev.etapa_id for ev in eventos_previos if ev.tipo == "concluida"}

    resumo: dict[str, list[str]] = {"executadas": [], "idempotentes": [], "aguardando_aprovacao": [], "bloqueadas_dependencia": [], "simuladas": []}
    funcs = manipuladores or {}

    for etapa in etapas:
        if etapa.chave_idempotencia in concluidas_chaves:
            resumo["idempotentes"].append(etapa.id)
            concluidas_ids.add(etapa.id)
            continue

        if any(dep not in concluidas_ids for dep in etapa.depende_de):
            resumo["bloqueadas_dependencia"].append(etapa.id)
            continue

        precisa_aprovar = politica_efetiva.exige_aprovacao(etapa) and etapa.chave_idempotencia not in aprovadas_chaves
        if simular:
            if precisa_aprovar:
                resumo["aguardando_aprovacao"].append(etapa.id)
            else:
                resumo["simuladas"].append(etapa.id)
                concluidas_ids.add(etapa.id)
            continue

        if precisa_aprovar:
            registrar_evento(
                caminho_trilha,
                etapa_id=etapa.id,
                chave_idempotencia=etapa.chave_idempotencia,
                tipo="aguardando_aprovacao",
                risco=etapa.risco.value,
                detalhe=f"Etapa '{etapa.acao}' requer aprovação humana antes da execução.",
            )
            resumo["aguardando_aprovacao"].append(etapa.id)
            continue

        inicio = time.perf_counter()
        fn = funcs.get(etapa.acao, _manipulador_padrao)
        try:
            detalhe = fn(etapa)
            duracao = (time.perf_counter() - inicio) * 1000.0
            registrar_evento(
                caminho_trilha,
                etapa_id=etapa.id,
                chave_idempotencia=etapa.chave_idempotencia,
                tipo="concluida",
                risco=etapa.risco.value,
                detalhe=detalhe,
                duracao_ms=duracao,
            )
            resumo["executadas"].append(etapa.id)
            concluidas_ids.add(etapa.id)
            concluidas_chaves.add(etapa.chave_idempotencia)
        except Exception as exc:
            duracao = (time.perf_counter() - inicio) * 1000.0
            registrar_evento(
                caminho_trilha,
                etapa_id=etapa.id,
                chave_idempotencia=etapa.chave_idempotencia,
                tipo="falha",
                risco=etapa.risco.value,
                detalhe=str(exc),
                duracao_ms=duracao,
            )
            raise

    return resumo


def calcular_metricas(caminho_trilha: Path) -> dict[str, Any]:
    """Consolida métricas operacionais a partir da trilha gravada."""
    eventos = ler_eventos(caminho_trilha)
    concluidas = [e for e in eventos if e.tipo == "concluida"]
    pausadas = [e for e in eventos if e.tipo == "aguardando_aprovacao"]
    falhas = [e for e in eventos if e.tipo == "falha"]
    duracoes = sorted(e.duracao_ms for e in concluidas)
    media = (sum(duracoes) / len(duracoes)) if duracoes else 0.0
    p95 = duracoes[int(0.95 * (len(duracoes) - 1))] if duracoes else 0.0
    return {
        "total_eventos": len(eventos),
        "concluidas": len(concluidas),
        "aguardando_aprovacao": len(pausadas),
        "falhas": len(falhas),
        "duracao_media_ms": round(media, 3),
        "duracao_p95_ms": round(p95, 3),
    }
