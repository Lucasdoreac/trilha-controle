"""Política declarativa de risco e barreira de aprovação humana."""

from __future__ import annotations

from dataclasses import dataclass

from .modelos import EtapaPlano, NivelRisco


@dataclass(frozen=True)
class PoliticaExecucao:
    """Define quais níveis de risco executam direto e quais exigem aprovação humana."""

    aprovar_automatico_ate: NivelRisco = NivelRisco.MEDIO

    def exige_aprovacao(self, etapa: EtapaPlano) -> bool:
        ordem = {
            NivelRisco.BAIXO: 1,
            NivelRisco.MEDIO: 2,
            NivelRisco.ALTO: 3,
            NivelRisco.IRREVERSIVEL: 4,
        }
        return ordem[etapa.risco] > ordem[self.aprovar_automatico_ate]
