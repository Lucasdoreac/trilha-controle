"""Trilha de auditoria append-only em JSONL encadeada por SHA-256."""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .modelos import EventoTrilha

HASH_GENESIS = "0" * 64


def calcular_hash_evento(payload_sem_hash: dict[str, Any]) -> str:
    """Gera resumo SHA-256 canônico a partir das chaves ordenadas do evento."""
    canonico = json.dumps(payload_sem_hash, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonico.encode("utf-8")).hexdigest()


def ler_eventos(caminho: Path) -> list[EventoTrilha]:
    """Carrega todos os eventos da trilha JSONL."""
    if not caminho.exists():
        return []
    eventos: list[EventoTrilha] = []
    for num, linha in enumerate(caminho.read_text(encoding="utf-8").splitlines(), start=1):
        if not linha.strip():
            continue
        dados = json.loads(linha)
        eventos.append(
            EventoTrilha(
                seq=int(dados["seq"]),
                timestamp=str(dados["timestamp"]),
                etapa_id=str(dados["etapa_id"]),
                chave_idempotencia=str(dados["chave_idempotencia"]),
                tipo=str(dados["tipo"]),
                risco=str(dados["risco"]),
                detalhe=str(dados["detalhe"]),
                duracao_ms=float(dados["duracao_ms"]),
                ator=str(dados["ator"]),
                hash_anterior=str(dados["hash_anterior"]),
                hash_atual=str(dados["hash_atual"]),
            )
        )
        if eventos[-1].seq != num:
            raise ValueError(f"Sequência divergente na linha {num}: esperado {num}, recebido {eventos[-1].seq}.")
    return eventos


def registrar_evento(
    caminho: Path,
    *,
    etapa_id: str,
    chave_idempotencia: str,
    tipo: str,
    risco: str,
    detalhe: str,
    duracao_ms: float = 0.0,
    ator: str = "executor",
) -> EventoTrilha:
    """Anexa um novo evento encadeado ao hash do último registro."""
    caminho.parent.mkdir(parents=True, exist_ok=True)
    existentes = ler_eventos(caminho)
    seq = len(existentes) + 1
    hash_anterior = existentes[-1].hash_atual if existentes else HASH_GENESIS
    ts = datetime.now(timezone.utc).isoformat()

    base = {
        "seq": seq,
        "timestamp": ts,
        "etapa_id": etapa_id,
        "chave_idempotencia": chave_idempotencia,
        "tipo": tipo,
        "risco": risco,
        "detalhe": detalhe,
        "duracao_ms": round(duracao_ms, 3),
        "ator": ator,
        "hash_anterior": hash_anterior,
    }
    hash_atual = calcular_hash_evento(base)
    evento = EventoTrilha(hash_atual=hash_atual, **base)

    with caminho.open("a", encoding="utf-8") as arq:
        arq.write(json.dumps(evento.para_dict(), ensure_ascii=False) + "\n")
    return evento


def verificar_integridade(caminho: Path) -> tuple[bool, str]:
    """Confere o encadeamento SHA-256 de ponta a ponta; falha se houver adulteração."""
    if not caminho.exists():
        return False, f"Trilha não encontrada: {caminho}"

    linhas = [l for l in caminho.read_text(encoding="utf-8").splitlines() if l.strip()]
    hash_esperado_anterior = HASH_GENESIS

    for idx, linha in enumerate(linhas, start=1):
        try:
            dados = json.loads(linha)
        except json.JSONDecodeError as exc:
            return False, f"JSON inválido na linha {idx}: {exc}"

        if dados.get("seq") != idx:
            return False, f"Quebra de sequência na linha {idx}."
        if dados.get("hash_anterior") != hash_esperado_anterior:
            return False, f"Quebra de encadeamento na linha {idx}: hash_anterior divergente."

        hash_registrado = dados.get("hash_atual")
        base = {k: v for k, v in dados.items() if k != "hash_atual"}
        if calcular_hash_evento(base) != hash_registrado:
            return False, f"Adulteração detectada na linha {idx}: hash_atual não confere."

        hash_esperado_anterior = str(hash_registrado)

    return True, f"Trilha íntegra ({len(linhas)} eventos verificados)."
