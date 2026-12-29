"""Modelos de etapas, risco e eventos da trilha-controle."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from enum import Enum
from typing import Any


class NivelRisco(str, Enum):
    BAIXO = "baixo"
    MEDIO = "medio"
    ALTO = "alto"
    IRREVERSIVEL = "irreversivel"


@dataclass(frozen=True)
class EtapaPlano:
    """Uma unidade declarativa de execução com chave de idempotência e dependências."""

    id: str
    acao: str
    risco: NivelRisco
    chave_idempotencia: str
    depende_de: list[str] = field(default_factory=list)
    parametros: dict[str, Any] = field(default_factory=dict)
    comando: list[str] = field(default_factory=list)
    conferir: list[str] = field(default_factory=list)
    limite_s: float = 300.0
    entradas: list[str] = field(default_factory=list)
    ambiente: list[str] = field(default_factory=list)
    segredos: list[str] = field(default_factory=list)
    diretorio_trabalho: str | None = None

    def para_dict(self) -> dict[str, Any]:
        dados = {**asdict(self), "risco": self.risco.value}
        for campo in ("entradas", "ambiente", "segredos", "diretorio_trabalho", "conferir"):
            valor = dados[campo]
            if not valor:
                dados.pop(campo)
        return dados


@dataclass(frozen=True)
class EventoTrilha:
    """Evento imutável registrado na trilha JSONL encadeada por SHA-256."""

    seq: int
    timestamp: str
    etapa_id: str
    chave_idempotencia: str
    tipo: str
    risco: str
    detalhe: str
    duracao_ms: float
    ator: str
    hash_anterior: str
    hash_atual: str
    dados: dict[str, Any] = field(default_factory=dict)

    def para_dict(self) -> dict[str, Any]:
        return asdict(self)
