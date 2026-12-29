"""Motor declarativo de reconciliação, idempotência e métricas."""

from __future__ import annotations

import hashlib
import json
import os
import signal
import subprocess
import time
from pathlib import Path
from typing import Any, Callable

from .aprovacao import AprovacaoInvalida, aprovacao_vale, assinar, assinatura_confere, diretorio_efetivo, entradas_ausentes, mensagem, resumo_etapa
from .modelos import EtapaPlano, EventoTrilha, NivelRisco
from .politica import PoliticaExecucao
from .trilha import abrir_travado, anexar_travado, ler_eventos, ler_sem_escrever, travar

ManipuladorEtapa = Callable[[EtapaPlano], str]


class EtapaFalhou(RuntimeError):
    """Uma etapa começou e não terminou bem."""


class PlanoDivergente(RuntimeError):
    """O plano mudou uma etapa que já foi concluída."""


class EtapaIncerta(RuntimeError):
    """A ação pode ter produzido efeito, então não deve ser repetida automaticamente."""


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
            conferir=_ler_comando(item, "conferir"),
            limite_s=float(item.get("limite_s", 300)),
            entradas=[str(v) for v in item.get("entradas", [])],
            ambiente=[str(v) for v in item.get("ambiente", [])],
            segredos=[str(v) for v in item.get("segredos", [])],
            diretorio_trabalho=str(item["diretorio_trabalho"]) if item.get("diretorio_trabalho") else None,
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


def _ler_comando(item: dict[str, Any], campo: str = "comando") -> list[str]:
    comando = item.get(campo, [])
    if not isinstance(comando, list) or not all(isinstance(c, str) for c in comando):
        raise ValueError(f"O campo '{campo}' da etapa '{item['id']}' precisa ser uma lista de textos.")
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


def _sinalizar_grupo(pid: int, sinal: int) -> None:
    """Sinaliza só o grupo do comando. Falha aqui não muda o desfecho, que já é incerto."""
    try:
        os.killpg(pid, sinal)
    except OSError:
        pass


def _esvaziar(processo: subprocess.Popen[bytes], prazo_s: float) -> bool:
    """Lê a saída até o fim dentro do prazo; falso se não der."""
    try:
        processo.communicate(timeout=prazo_s)
    except Exception:
        return False
    return True


def _encerrar_grupo(processo: subprocess.Popen[bytes]) -> bool:
    """SIGTERM, 0,3 s e SIGKILL no grupo do comando, sempre com prazo.

    Devolve verdadeiro se a saída continuou presa. Processo fora do grupo não é encerrado.
    """
    fim_da_tolerancia = time.monotonic() + 0.3
    _sinalizar_grupo(processo.pid, signal.SIGTERM)
    terminou = _esvaziar(processo, 0.3)
    time.sleep(max(0.0, fim_da_tolerancia - time.monotonic()))
    # Também alcança membro do grupo que ignorou o SIGTERM sem segurar a saída.
    _sinalizar_grupo(processo.pid, signal.SIGKILL)
    terminou = terminou or _esvaziar(processo, 1.0)
    for canal in (processo.stdout, processo.stderr):
        if canal is not None:
            try:
                canal.close()
            except OSError:
                pass
    try:
        processo.wait(timeout=1.0)
    except subprocess.TimeoutExpired:
        pass
    return not terminou


def _rodar_processo(comando: list[str], limite_s: float, diretorio: Path | None, ambiente: dict[str, str]) -> subprocess.CompletedProcess[bytes]:
    """Falha ao iniciar sobe como OSError; depois de iniciado, todo término anormal é incerto."""
    processo = subprocess.Popen(comando, stdout=subprocess.PIPE, stderr=subprocess.PIPE, stdin=subprocess.DEVNULL,
                                cwd=diretorio, env=ambiente, start_new_session=True)
    try:
        saida, erro = processo.communicate(timeout=limite_s)
    except subprocess.TimeoutExpired:
        presa = _encerrar_grupo(processo)
        aviso = " Há processo segurando a saída; fora do grupo nada é encerrado." if presa else ""
        raise EtapaIncerta(f"O comando passou do limite de {limite_s:g} s; o efeito ficou incerto.{aviso}") from None
    except Exception as exc:
        _encerrar_grupo(processo)
        raise EtapaIncerta(f"A execução do comando foi interrompida ({type(exc).__name__}); o efeito ficou incerto.") from None
    except BaseException:
        _encerrar_grupo(processo)
        raise
    if processo.returncode < 0:
        raise EtapaIncerta(f"O comando foi encerrado pelo sinal {-processo.returncode}; o efeito ficou incerto.")
    return subprocess.CompletedProcess(comando, processo.returncode, saida, erro)


def _contexto_comando(etapa: EtapaPlano, base: Path | None, trilha_id: str) -> tuple[Path, dict[str, str]]:
    diretorio = diretorio_efetivo(etapa, base)
    ambiente = dict(os.environ)
    ambiente["TRILHA_CHAVE"] = hashlib.sha256(f"{trilha_id}\0{etapa.chave_idempotencia}".encode()).hexdigest()
    return diretorio, ambiente


def _rodar_comando(etapa: EtapaPlano, base: Path | None = None, trilha_id: str = "") -> str:
    """Roda o comando sem shell. Guarda só o resumo da saída, que pode conter segredo."""
    try:
        diretorio, ambiente = _contexto_comando(etapa, base, trilha_id)
        r = _rodar_processo(etapa.comando, etapa.limite_s, diretorio, ambiente)
    except EtapaIncerta:
        raise
    except OSError as exc:
        raise RuntimeError("Não foi possível iniciar o comando da etapa.") from exc
    resumo = hashlib.sha256(r.stdout).hexdigest()[:16]
    if r.returncode:
        raise RuntimeError(f"Comando saiu com código {r.returncode}.")
    return f"Comando saiu com código 0; saída de {len(r.stdout)} bytes, resumo {resumo}."


def _conferir_etapa(etapa: EtapaPlano, base: Path | None, trilha_id: str) -> str:
    if not etapa.conferir:
        return "incerto"
    try:
        diretorio, ambiente = _contexto_comando(etapa, base, trilha_id)
        resultado = _rodar_processo(etapa.conferir, min(etapa.limite_s, 10.0), diretorio, ambiente)
        if resultado.returncode != 0:
            return "incerto"
        dados = json.loads(resultado.stdout)
        if not isinstance(dados, dict) or set(dados) != {"estado"} or dados["estado"] not in {"presente", "ausente", "incerto"}:
            return "incerto"
        return dados["estado"]
    except (EtapaIncerta, OSError, ValueError, json.JSONDecodeError):
        return "incerto"


def aprovar_etapa(caminho_trilha: Path, etapa: EtapaPlano, por: str, chave: Path, aprovadores: Path, base: Path | None = None, decisao: str | None = None) -> None:
    """Assina e registra a aprovação da etapa; recusa quem não está no arquivo de aprovadores."""
    with travar(caminho_trilha):
        eventos = abrir_travado(caminho_trilha)
        concluidas = {ev.etapa_id for ev in eventos if ev.tipo in {"concluida", "reconciliada"}}
        faltantes = sorted(set(etapa.depende_de) - concluidas)
        if faltantes:
            raise AprovacaoInvalida("Dependências ainda não concluídas: " + ", ".join(faltantes) + ".")
        ausentes = entradas_ausentes(etapa, base)
        if ausentes:
            raise AprovacaoInvalida("Entradas declaradas não encontradas: " + ", ".join(ausentes) + ".")
        meus = [evento for evento in eventos if evento.chave_idempotencia == etapa.chave_idempotencia]
        inicios = [evento.seq for evento in meus if evento.tipo == "iniciada"]
        ultimo_inicio = max(inicios, default=0)
        encerrada = any(evento.tipo in {"falha", "concluida", "reconciliada"} and evento.seq > ultimo_inicio for evento in meus)
        incerta = bool(inicios) and not encerrada
        if incerta and decisao not in {"executar_novamente", "reconhecer_como_feito"}:
            raise AprovacaoInvalida("Etapa interrompida exige decisão assinada: executar_novamente ou reconhecer_como_feito.")
        if not incerta and decisao is not None:
            raise AprovacaoInvalida("Decisão de retomada só vale para etapa interrompida.")
        if decisao == "reconhecer_como_feito" and _mudou_desde_o_inicio(meus, ultimo_inicio, resumo_etapa(etapa, base)):
            raise AprovacaoInvalida("A etapa mudou depois de iniciada: o efeito anterior não pode ser reconhecido como o desta versão.")
        trilha_id = eventos[0].dados["trilha_id"]
        conteudo = mensagem(trilha_id, len(eventos) + 1, etapa, base, decisao)
        assinatura = assinar(conteudo, chave)
        if not assinatura_confere(conteudo, assinatura, por, aprovadores):
            raise AprovacaoInvalida(f"'{por}' não está autorizado com essa chave.")
        anexar_travado(
            caminho_trilha, eventos, etapa_id=etapa.id, chave_idempotencia=etapa.chave_idempotencia, tipo="aprovado_humano",
            risco=etapa.risco.value, detalhe=f"Aprovação assinada por {por}.", ator=por,
            dados={"etapa": resumo_etapa(etapa, base), "assinatura": assinatura, **({"decisao": decisao} if decisao else {})},
        )


def _mudou_desde_o_inicio(meus: list[EventoTrilha], ultimo_inicio: int, digital: str) -> bool:
    """O que começou a rodar não é o que o plano declara agora."""
    return any(ev.seq == ultimo_inicio and ev.dados.get("etapa") != digital for ev in meus)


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
    resumo: dict[str, list[str]] = {"executadas": [], "idempotentes": [], "reconciliadas": [], "aguardando_aprovacao": [], "bloqueadas_dependencia": [], "simuladas": []}

    with travar(caminho_trilha, somente_leitura=simular):
        if simular:
            eventos, pendente = ler_sem_escrever(caminho_trilha)
            if pendente is not None:
                resumo["pendencias"] = [
                    f"Gravação não confirmada do evento {pendente.seq} ({pendente.tipo}, etapa '{pendente.etapa_id}'); "
                    "a simulação não recupera a trilha."
                ]
        else:
            eventos = abrir_travado(caminho_trilha)
        trilha_id = eventos[0].dados["trilha_id"] if eventos else "simulacao"
        prontas: set[str] = set()

        for etapa in etapas:
            digital = resumo_etapa(etapa, caminho_plano.parent)
            meus = [ev for ev in eventos if ev.chave_idempotencia == etapa.chave_idempotencia]
            campos = {"etapa_id": etapa.id, "chave_idempotencia": etapa.chave_idempotencia, "risco": etapa.risco.value}

            feita = next((ev for ev in meus if ev.tipo in {"concluida", "reconciliada"}), None)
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
            # Começou e não registrou falha/fim: pode ter agido. Conferir antes de permitir repetição.
            incerta = bool(inicios) and not any(ev.tipo in {"falha", "concluida", "reconciliada"} and ev.seq > ultimo_inicio for ev in meus)
            # Se a etapa mudou, a conferência falaria de outro conteúdo: só uma pessoa decide.
            mudou = incerta and _mudou_desde_o_inicio(meus, ultimo_inicio, digital)
            pode_conferir = incerta and not mudou and bool(etapa.conferir) and not simular
            estado_conferido = _conferir_etapa(etapa, caminho_plano.parent, trilha_id) if pode_conferir else "incerto"
            if pode_conferir:
                anexar_travado(caminho_trilha, eventos, **campos, tipo="conferencia",
                               detalhe=f"Resultado da conferência: {estado_conferido}.",
                               dados={"etapa": digital, "inicio_seq": ultimo_inicio, "estado": estado_conferido})
            if estado_conferido == "presente":
                anexar_travado(caminho_trilha, eventos, **campos, tipo="reconciliada",
                               detalhe="A conferência encontrou o efeito já realizado.", dados={"etapa": digital, "origem": "conferencia"})
                resumo["reconciliadas"].append(etapa.id)
                prontas.add(etapa.id)
                continue
            aprovacoes_validas = [
                ev for ev in meus
                if ev.tipo == "aprovado_humano" and ev.seq > ultimo_inicio and aprovadores is not None
                and aprovacao_vale(ev, trilha_id, etapa, aprovadores, caminho_plano.parent)
            ]
            decisao = aprovacoes_validas[-1].dados.get("decisao") if aprovacoes_validas else None
            aprovada = bool(aprovacoes_validas) and (decisao == "executar_novamente" if incerta else decisao is None)
            if incerta and not mudou and decisao == "reconhecer_como_feito":
                anexar_travado(caminho_trilha, eventos, **campos, tipo="reconciliada",
                               detalhe="Efeito reconhecido por decisão humana assinada.", dados={"etapa": digital, "origem": "decisao_humana"})
                resumo["reconciliadas"].append(etapa.id)
                prontas.add(etapa.id)
                continue
            if (politica.exige_aprovacao(etapa) or incerta) and not aprovada:
                resumo["aguardando_aprovacao"].append(etapa.id)
                if not simular and (not meus or meus[-1].tipo != "aguardando_aprovacao" or meus[-1].dados.get("etapa") != digital):
                    motivo = "está com efeito incerto" if incerta else "é arriscada"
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
                    try:
                        detalhe = funcs[etapa.acao](etapa)
                    except Exception as exc:
                        raise RuntimeError(f"A função da etapa falhou ({type(exc).__name__}).") from None
                elif etapa.comando:
                    detalhe = _rodar_comando(etapa, caminho_plano.parent, trilha_id)
                else:
                    raise RuntimeError(f"A ação '{etapa.acao}' não tem comando nem função que a execute.")
            except EtapaIncerta as exc:
                anexar_travado(caminho_trilha, eventos, **campos, tipo="incerta", detalhe=str(exc),
                               duracao_ms=(time.perf_counter() - inicio) * 1000.0, dados={"etapa": digital})
                raise EtapaFalhou(f"Etapa '{etapa.id}' ficou incerta: {exc}") from exc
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
