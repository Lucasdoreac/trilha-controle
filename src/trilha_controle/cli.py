"""Interface de linha de comando da trilha-controle."""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

from .aprovacao import AprovacaoInvalida, diretorio_efetivo, resumo_etapa
from .executor import EtapaFalhou, PlanoDivergente, aprovar_etapa, calcular_metricas, carregar_plano, executar_plano
from .trilha import TrilhaInvalida, verificar_integridade


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="trilha-controle", description="Execução declarativa com barreira humana e trilha SHA-256.")
    sub = parser.add_subparsers(dest="comando", required=True)

    ex = sub.add_parser("executar", help="Executa ou simula um plano declarativo.")
    ex.add_argument("plano", type=Path)
    ex.add_argument("--trilha", type=Path, required=True)
    ex.add_argument("--aprovadores", type=Path, help="Arquivo allowed_signers do SSH com quem pode aprovar.")
    ex.add_argument("--simular", action="store_true")

    ap = sub.add_parser("aprovar", help="Registra aprovação humana para uma etapa pausada.")
    ap.add_argument("plano", type=Path)
    ap.add_argument("--trilha", type=Path, required=True)
    ap.add_argument("--etapa", required=True)
    ap.add_argument("--por", required=True)
    ap.add_argument("--chave", type=Path, required=True, help="Chave SSH privada de quem aprova (use uma com senha).")
    ap.add_argument("--aprovadores", type=Path, required=True, help="Arquivo allowed_signers do SSH.")
    ap.add_argument("--decisao", choices=("executar_novamente", "reconhecer_como_feito"),
                    help="Decisão explícita e assinada para etapa interrompida.")

    vf = sub.add_parser("verificar", help="Verifica integridade criptográfica da trilha.")
    vf.add_argument("trilha", type=Path)

    mt = sub.add_parser("metricas", help="Exibe métricas operacionais da trilha.")
    mt.add_argument("trilha", type=Path)

    args = parser.parse_args(argv)
    try:
        return _despachar(args)
    except TrilhaInvalida as exc:
        print(exc, file=sys.stderr)
        return 2
    except (AprovacaoInvalida, EtapaFalhou, PlanoDivergente, ValueError, OSError) as exc:
        print(exc, file=sys.stderr)
        return 1


def _despachar(args: argparse.Namespace) -> int:
    if args.comando == "executar":
        resumo = executar_plano(args.plano, args.trilha, simular=args.simular, aprovadores=args.aprovadores)
        print(json.dumps(resumo, ensure_ascii=False, indent=2))
        return 3 if resumo["aguardando_aprovacao"] else 0

    if args.comando == "aprovar":
        etapas = {e.id: e for e in carregar_plano(args.plano)}
        if args.etapa not in etapas:
            print(f"Etapa não encontrada no plano: {args.etapa}", file=sys.stderr)
            return 1
        etapa = etapas[args.etapa]
        print(
            f"Ação a assinar: {etapa.acao}; risco: {etapa.risco.value}; motivo: {etapa.id}; "
            f"decisão: {args.decisao or 'aprovação normal'}; "
            f"execução: {json.dumps(etapa.comando, ensure_ascii=False)}; "
            f"conferência: {json.dumps(etapa.conferir, ensure_ascii=False)}; "
            f"entradas: {', '.join(etapa.entradas) or 'nenhuma'}; "
            f"parâmetros: {json.dumps(etapa.parametros, ensure_ascii=False)}; "
            f"pasta: {diretorio_efetivo(etapa, args.plano.parent)}; "
            f"ambiente: {json.dumps({n: os.environ.get(n) for n in etapa.ambiente}, ensure_ascii=False)}; "
            f"segredos (valor não mostrado nem conferido): {', '.join(etapa.segredos) or 'nenhum'}; "
            f"resumo SHA-256: {resumo_etapa(etapa, args.plano.parent)}",
            flush=True,
        )
        aprovar_etapa(args.trilha, etapa, args.por, args.chave, args.aprovadores, args.plano.parent, args.decisao)
        print(f"Aprovação registrada para '{etapa.id}' por {args.por}.")
        return 0

    if args.comando == "verificar":
        ok, msg = verificar_integridade(args.trilha)
        print(msg)
        return 0 if ok else 2

    if args.comando == "metricas":
        print(json.dumps(calcular_metricas(args.trilha), ensure_ascii=False, indent=2))
        return 0

    return 1


if __name__ == "__main__":
    sys.exit(main())
