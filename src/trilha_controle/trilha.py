"""Trilha de auditoria em JSONL, encadeada por SHA-256 e conferida por uma âncora externa."""

from __future__ import annotations

import fcntl
import hashlib
import json
import os
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .modelos import EventoTrilha

HASH_GENESIS = "0" * 64
# Formato gravado no evento inicial. Sem o campo, a trilha é do formato 1 e não é reescrita.
FORMATO_ATUAL = 2
FORMATOS_LIDOS = (1, FORMATO_ATUAL)


class TrilhaInvalida(RuntimeError):
    """A trilha não confere com o encadeamento ou com a âncora."""


def calcular_hash_evento(payload_sem_hash: dict[str, Any]) -> str:
    """Gera resumo SHA-256 canônico a partir das chaves ordenadas do evento."""
    canonico = json.dumps(payload_sem_hash, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonico.encode("utf-8")).hexdigest()


def caminho_ancora(trilha: Path) -> Path:
    """Endereço da âncora: fora da pasta da trilha, um arquivo por caminho absoluto."""
    base = Path(os.environ.get("TRILHA_CONTROLE_ESTADO") or Path.home() / ".local/state/trilha-controle")
    return base / f"{hashlib.sha256(str(trilha.resolve()).encode()).hexdigest()}.json"


@contextmanager
def travar(trilha: Path, somente_leitura: bool = False) -> Iterator[None]:
    """Impede dois processos de usarem a mesma trilha ao mesmo tempo.

    Em somente leitura, não cria nem trunca a trava: usa a que existir, se existir.
    """
    trava = caminho_ancora(trilha).with_suffix(".lock")
    if somente_leitura:
        try:
            arq = trava.open("rb")
        except FileNotFoundError:
            yield
            return
        with arq:
            fcntl.flock(arq, fcntl.LOCK_SH)
            yield
        return
    trava.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    with trava.open("w") as arq:
        fcntl.flock(arq, fcntl.LOCK_EX)
        yield


def _gravar_ancora(trilha: Path, seq: int, resumo: str, pendente: dict[str, Any] | None = None) -> None:
    destino = caminho_ancora(trilha)
    destino.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    temporario = destino.with_suffix(".tmp")
    with temporario.open("w", encoding="utf-8") as arq:
        estado = {"trilha": str(trilha.resolve()), "seq": seq, "hash": resumo}
        if pendente is not None:
            estado["pendente"] = pendente
        json.dump(estado, arq)
        arq.flush()
        os.fsync(arq.fileno())
    temporario.replace(destino)


def _linha(evento: EventoTrilha) -> bytes:
    """Bytes exatos de um evento na trilha, com o terminador."""
    return (json.dumps(evento.para_dict(), ensure_ascii=False) + "\n").encode("utf-8")


def _conferir(caminho: Path) -> tuple[list[EventoTrilha], EventoTrilha | None, bytes]:
    """Confere trilha e âncora sem escrever nada.

    Devolve os eventos (incluído o pendente), o evento pendente e os bytes que
    faltam no arquivo para que ele fique gravado com o terminador de linha.
    """
    ancora_arq = caminho_ancora(caminho)
    try:
        ancora = json.loads(ancora_arq.read_text(encoding="utf-8")) if ancora_arq.exists() else None
    except ValueError as exc:
        raise TrilhaInvalida(f"Âncora ilegível: {ancora_arq}") from exc
    if not caminho.exists():
        if not ancora:
            return [], None, b""
        if not ancora.get("pendente"):
            raise TrilhaInvalida(f"A trilha foi apagada: a âncora registra {ancora['seq']} eventos.")
    conteudo = caminho.read_bytes() if caminho.exists() else b""
    # Só o LF separa linhas; o que sobra depois do último é uma cauda sem terminador.
    *linhas, cauda = conteudo.split(b"\n")

    eventos: list[EventoTrilha] = []
    anterior = HASH_GENESIS
    for idx, linha in enumerate(linhas, start=1):
        try:
            dados = json.loads(linha.decode("utf-8"))
            evento = EventoTrilha(**dados)
        except (ValueError, TypeError) as exc:
            raise TrilhaInvalida(f"Linha {idx} ilegível.") from exc
        if evento.seq != idx:
            raise TrilhaInvalida(f"Quebra de sequência na linha {idx}.")
        if evento.hash_anterior != anterior:
            raise TrilhaInvalida(f"Quebra de encadeamento na linha {idx}.")
        base = {k: v for k, v in dados.items() if k != "hash_atual"}
        if calcular_hash_evento(base) != evento.hash_atual:
            raise TrilhaInvalida(f"Adulteração detectada na linha {idx}: o resumo não confere.")
        anterior = evento.hash_atual
        eventos.append(evento)

    if ancora is None:
        if cauda:
            raise TrilhaInvalida("A última linha está sem terminador.")
        raise TrilhaInvalida("Trilha sem âncora: não há como saber se ela foi cortada ou reescrita.")

    evento_pendente: EventoTrilha | None = None
    falta = b""
    pendente = ancora.get("pendente")
    if pendente is None:
        if cauda:
            raise TrilhaInvalida("A última linha está sem terminador e a âncora não registra evento pendente.")
    else:
        try:
            evento_pendente = EventoTrilha(**pendente)
            esperado = _linha(evento_pendente)
        except (TypeError, ValueError, AttributeError) as exc:
            raise TrilhaInvalida("Evento pendente da âncora é inválido.") from exc
        base_pendente = {k: v for k, v in pendente.items() if k != "hash_atual"}
        if calcular_hash_evento(base_pendente) != evento_pendente.hash_atual:
            raise TrilhaInvalida("Evento pendente não continua a trilha íntegra.")
        if ancora.get("seq") != evento_pendente.seq or ancora.get("hash") != evento_pendente.hash_atual:
            raise TrilhaInvalida("Evento pendente diverge da âncora.")
        linha_inteira = bool(eventos and evento_pendente.seq == len(eventos)
                             and eventos[-1].hash_atual == evento_pendente.hash_atual)
        if linha_inteira:
            if cauda:
                raise TrilhaInvalida("Há bytes depois do evento pendente já gravado.")
        else:
            if evento_pendente.seq != len(eventos) + 1 or evento_pendente.hash_anterior != anterior:
                raise TrilhaInvalida("Evento pendente não continua a trilha íntegra.")
            if not esperado.startswith(cauda):
                raise TrilhaInvalida("A cauda da trilha não corresponde ao evento pendente.")
            falta = esperado[len(cauda):]
            eventos.append(evento_pendente)
            anterior = evento_pendente.hash_atual

    if ancora["seq"] != len(eventos) or ancora["hash"] != anterior:
        raise TrilhaInvalida(f"A trilha foi cortada, estendida ou reescrita: a âncora registra {ancora['seq']} eventos e o arquivo tem {len(eventos)}.")
    _validar_formato(eventos)
    _validar_semantica(eventos)
    return eventos, evento_pendente, falta


def _anexar_bytes(caminho: Path, dados: bytes) -> None:
    """Acrescenta ao fim do arquivo e só retorna depois de sincronizar."""
    caminho.parent.mkdir(parents=True, exist_ok=True)
    with caminho.open("ab") as arq:
        arq.write(dados)
        arq.flush()
        os.fsync(arq.fileno())


def _ler_conferindo(caminho: Path) -> list[EventoTrilha]:
    """Confere e, se houver evento pendente, completa a linha antes de confirmar a âncora."""
    eventos, pendente, falta = _conferir(caminho)
    if pendente is not None:
        _anexar_bytes(caminho, falta)
        _gravar_ancora(caminho, pendente.seq, pendente.hash_atual)
    return eventos


def _validar_formato(eventos: list[EventoTrilha]) -> None:
    """Recusa trilha gravada num formato que esta versão não conhece."""
    if eventos and eventos[0].tipo == "inicio":
        formato = eventos[0].dados.get("formato", 1)
        if type(formato) is not int or formato not in FORMATOS_LIDOS:
            raise TrilhaInvalida(f"Formato de trilha não suportado: {formato!r}.")


def _validar_semantica(eventos: list[EventoTrilha]) -> None:
    """Recusa conclusões que não tenham uma execução iniciada na mesma chave."""
    iniciadas: dict[str, bool] = {}
    concluidas: set[str] = set()
    incertas: set[str] = set()
    for evento in eventos:
        chave = evento.chave_idempotencia
        if evento.tipo == "iniciada":
            if chave in concluidas:
                raise TrilhaInvalida(f"Etapa já concluída voltou a iniciar na linha {evento.seq}.")
            iniciadas[chave] = True
            incertas.discard(chave)
        elif evento.tipo == "incerta":
            if not iniciadas.get(chave):
                raise TrilhaInvalida(f"Estado incerto sem início correspondente na linha {evento.seq}.")
            iniciadas[chave] = False
            incertas.add(chave)
        elif evento.tipo == "falha":
            if not iniciadas.get(chave):
                raise TrilhaInvalida(f"Falha sem início correspondente na linha {evento.seq}.")
            iniciadas[chave] = False
        elif evento.tipo == "concluida":
            if not iniciadas.get(chave):
                raise TrilhaInvalida(
                    f"Conclusão sem início correspondente na linha {evento.seq}: há 'concluida' sem 'iniciada' "
                    "antes, na mesma chave. A trilha não é migrada nem reescrita.")
            iniciadas[chave] = False
            concluidas.add(chave)
        elif evento.tipo == "reconciliada":
            if not iniciadas.get(chave) and chave not in incertas:
                raise TrilhaInvalida(f"Reconciliação sem início incerto correspondente na linha {evento.seq}.")
            iniciadas[chave] = False
            incertas.discard(chave)
            concluidas.add(chave)


def ler_eventos(caminho: Path) -> list[EventoTrilha]:
    """Carrega a trilha; levanta TrilhaInvalida se ela não conferir."""
    with travar(caminho):
        return _ler_conferindo(caminho)


def ler_sem_escrever(caminho: Path) -> tuple[list[EventoTrilha], EventoTrilha | None]:
    """Confere a trilha sem recuperar nada; exige a trava em somente leitura."""
    eventos, pendente, _ = _conferir(caminho)
    return eventos, pendente


def anexar_travado(caminho: Path, existentes: list[EventoTrilha], **campos: Any) -> EventoTrilha:
    """Anexa um evento. Exige a trava e a lista já conferida, que é atualizada aqui."""
    caminho.parent.mkdir(parents=True, exist_ok=True)
    base = {
        "seq": len(existentes) + 1,
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "etapa_id": campos["etapa_id"],
        "chave_idempotencia": campos["chave_idempotencia"],
        "tipo": campos["tipo"],
        "risco": campos["risco"],
        "detalhe": campos["detalhe"],
        "duracao_ms": round(campos.get("duracao_ms", 0.0), 3),
        "ator": campos.get("ator", "executor"),
        "dados": campos.get("dados") or {},
        "hash_anterior": existentes[-1].hash_atual if existentes else HASH_GENESIS,
    }
    evento = EventoTrilha(hash_atual=calcular_hash_evento(base), **base)
    # A âncora guarda o evento exato enquanto ele ainda não foi confirmado no JSONL.
    _gravar_ancora(caminho, evento.seq, evento.hash_atual, evento.para_dict())
    _anexar_bytes(caminho, _linha(evento))
    _gravar_ancora(caminho, evento.seq, evento.hash_atual)
    existentes.append(evento)
    return evento


def abrir_travado(caminho: Path) -> list[EventoTrilha]:
    """Confere a trilha e grava o evento inicial, que dá a ela um número único."""
    eventos = _ler_conferindo(caminho)
    if not eventos:
        anexar_travado(caminho, eventos, etapa_id="-", chave_idempotencia="-", tipo="inicio", risco="baixo",
                       detalhe="Trilha iniciada.", dados={"trilha_id": uuid.uuid4().hex, "formato": FORMATO_ATUAL})
    return eventos


def registrar_evento(caminho: Path, **campos: Any) -> EventoTrilha:
    """Anexa um evento avulso, com trava e conferência."""
    with travar(caminho):
        return anexar_travado(caminho, abrir_travado(caminho), **campos)


def verificar_integridade(caminho: Path) -> tuple[bool, str]:
    """Confere encadeamento e âncora; falha se houver edição, corte, acréscimo ou reescrita."""
    if not caminho.exists() and not caminho_ancora(caminho).exists():
        return False, f"Trilha não encontrada: {caminho}"
    try:
        eventos = ler_eventos(caminho)
    except TrilhaInvalida as exc:
        return False, str(exc)
    return True, f"Trilha íntegra ({len(eventos)} eventos verificados)."
