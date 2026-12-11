"""Motor declarativo de reconciliação, idempotência e métricas."""

from __future__ import annotations

import hashlib
import json
import subprocess
import time
from pathlib import Path
from typing import Any, Callable

from .aprovacao import AprovacaoInvalida, aprovacao_vale, assinar, assinatura_confere, mensagem, resumo_etapa
from .modelos import EtapaPlano, NivelRisco
from .politica import PoliticaExecucao
from .trilha import _ler_conferindo, abrir_travado, anexar_travado, ler_eventos, travar

ManipuladorEtapa = Callable[[EtapaPlano], str]


class EtapaFalhou(RuntimeError):
    """Uma etapa começou e não terminou bem."""


class PlanoDivergente(RuntimeError):
    """O plano mudou uma etapa que já foi concluída."""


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
            comando=_ler_comando(item),
            limite_s=float(item.get("limite_s", 300)),
        )
        for item in bruto.get("etapas", [])
    ]
    ids = {e.id for e in etapas}
    if len(ids) != len(etapas) or len({e.chave_idempotencia for e in etapas}) != len(etapas):
        raise ValueError("O plano repete um id ou uma chave_idempotencia.")
    for e in etapas:
        for dep in e.depende_de:
            if dep not in ids:
                raise ValueError(f"Etapa '{e.id}' depende de etapa inexistente '{dep}'.")
    return etapas


def _ler_comando(item: dict[str, Any]) -> list[str]:
    comando = item.get("comando", [])
    if not isinstance(comando, list) or not all(isinstance(c, str) for c in comando):
        raise ValueError(f"O comando da etapa '{item['id']}' precisa ser uma lista de textos.")
    return list(comando)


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


def _rodar_comando(etapa: EtapaPlano) -> str:
    """Roda o comando sem shell. Guarda só o resumo da saída, que pode conter segredo."""
    try:
        r = subprocess.run(etapa.comando, capture_output=True, timeout=etapa.limite_s, stdin=subprocess.DEVNULL)
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError(f"Passou do limite de {etapa.limite_s:g} s.") from exc
    except OSError as exc:
        raise RuntimeError(f"Não foi possível iniciar '{etapa.comando[0]}'.") from exc
    resumo = hashlib.sha256(r.stdout).hexdigest()[:16]
    if r.returncode:
        raise RuntimeError(f"Comando saiu com código {r.returncode}.")
    return f"Comando saiu com código 0; saída de {len(r.stdout)} bytes, resumo {resumo}."


def aprovar_etapa(caminho_trilha: Path, etapa: EtapaPlano, por: str, chave: Path, aprovadores: Path) -> None:
    """Assina e registra a aprovação da etapa; recusa quem não está no arquivo de aprovadores."""
    with travar(caminho_trilha):
        eventos = abrir_travado(caminho_trilha)
        trilha_id = eventos[0].dados["trilha_id"]
        conteudo = mensagem(trilha_id, len(eventos) + 1, etapa)
        assinatura = assinar(conteudo, chave)
        if not assinatura_confere(conteudo, assinatura, por, aprovadores):
            raise AprovacaoInvalida(f"'{por}' não está autorizado com essa chave.")
        anexar_travado(
            caminho_trilha, eventos, etapa_id=etapa.id, chave_idempotencia=etapa.chave_idempotencia, tipo="aprovado_humano",
            risco=etapa.risco.value, detalhe=f"Aprovação assinada por {por}.", ator=por,
            dados={"etapa": resumo_etapa(etapa), "assinatura": assinatura},
        )


def executar_plano(
    caminho_plano: Path,
    caminho_trilha: Path,
    *,
    politica: PoliticaExecucao | None = None,
    simular: bool = False,
    manipuladores: dict[str, ManipuladorEtapa] | None = None,
    aprovadores: Path | None = None,
) -> dict[str, Any]:
    """Executa o plano respeitando repetição, dependências e aprovação assinada.

    A trava cobre a execução inteira: dois processos nunca rodam a mesma trilha juntos.
    """
    politica = politica or PoliticaExecucao()
    funcs = manipuladores or {}
    etapas = _ordenar_etapas(carregar_plano(caminho_plano))
    resumo: dict[str, list[str]] = {"executadas": [], "idempotentes": [], "aguardando_aprovacao": [], "bloqueadas_dependencia": [], "simuladas": []}

    with travar(caminho_trilha):
        eventos = _ler_conferindo(caminho_trilha) if simular else abrir_travado(caminho_trilha)
        prontas: set[str] = set()

        for etapa in etapas:
            digital = resumo_etapa(etapa)
            meus = [ev for ev in eventos if ev.chave_idempotencia == etapa.chave_idempotencia]
            campos = {"etapa_id": etapa.id, "chave_idempotencia": etapa.chave_idempotencia, "risco": etapa.risco.value}

            feita = next((ev for ev in meus if ev.tipo == "concluida"), None)
            if feita:
                if feita.dados.get("etapa") != digital:
                    raise PlanoDivergente(f"A etapa '{etapa.id}' mudou depois de concluída; use outra chave_idempotencia.")
                resumo["idempotentes"].append(etapa.id)
                prontas.add(etapa.id)
                continue

            if any(dep not in prontas for dep in etapa.depende_de):
                resumo["bloqueadas_dependencia"].append(etapa.id)
                continue

            inicios = [ev.seq for ev in meus if ev.tipo == "iniciada"]
            ultimo_inicio = max(inicios, default=0)
            # Começou e não registrou o fim: pode ter agido. Só uma pessoa libera de novo.
            incerta = bool(inicios) and not any(ev.tipo == "falha" and ev.seq > ultimo_inicio for ev in meus)
            aprovada = aprovadores is not None and any(
                ev.tipo == "aprovado_humano" and ev.seq > ultimo_inicio and aprovacao_vale(ev, eventos[0].dados["trilha_id"], etapa, aprovadores)
                for ev in meus
            )
            if (politica.exige_aprovacao(etapa) or incerta) and not aprovada:
                resumo["aguardando_aprovacao"].append(etapa.id)
                if not simular and (not meus or meus[-1].tipo != "aguardando_aprovacao" or meus[-1].dados.get("etapa") != digital):
                    motivo = "foi interrompida no meio" if incerta else "é arriscada"
                    anexar_travado(caminho_trilha, eventos, **campos, tipo="aguardando_aprovacao",
                                   detalhe=f"A etapa '{etapa.acao}' {motivo} e espera aprovação.", dados={"etapa": digital})
                continue

            if simular:
                resumo["simuladas"].append(etapa.id)
                prontas.add(etapa.id)
                continue

            anexar_travado(caminho_trilha, eventos, **campos, tipo="iniciada", detalhe=f"Etapa '{etapa.acao}' iniciada.", dados={"etapa": digital})
            inicio = time.perf_counter()
            try:
                if etapa.acao in funcs:
                    detalhe = funcs[etapa.acao](etapa)
                elif etapa.comando:
                    detalhe = _rodar_comando(etapa)
                else:
                    raise RuntimeError(f"A ação '{etapa.acao}' não tem comando nem função que a execute.")
            except Exception as exc:
                anexar_travado(caminho_trilha, eventos, **campos, tipo="falha", detalhe=str(exc),
                               duracao_ms=(time.perf_counter() - inicio) * 1000.0, dados={"etapa": digital})
                raise EtapaFalhou(f"Etapa '{etapa.id}' falhou: {exc}") from exc
            anexar_travado(caminho_trilha, eventos, **campos, tipo="concluida", detalhe=detalhe,
                           duracao_ms=(time.perf_counter() - inicio) * 1000.0, dados={"etapa": digital})
            resumo["executadas"].append(etapa.id)
            prontas.add(etapa.id)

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
