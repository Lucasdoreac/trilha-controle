# `trilha-controle`

Motor declarativo de **execução idempotente com política de risco, barreira de aprovação humana e trilha de auditoria encadeada por `SHA-256`**.

- **Especificação técnica:** [SPEC.md](SPEC.md)
- **Página do projeto:** [docs/index.html](docs/index.html) (`https://lucasdoreac.github.io/trilha-controle/`)
- **Portfólio principal:** [lucasdoreac.github.io](https://lucasdoreac.github.io/)

## O problema que resolve

Automações e agentes misturam leitura inofensiva com alterações irreversíveis no mesmo fluxo. Sem chaves de idempotência, uma nova tentativa duplica ações; sem trilha encadeada, ninguém prova quem aprovou uma mudança nem se o histórico foi editado depois.

## Arquitetura

```text
Plano JSON ─▶ politica.py (risco) ─▶ executor.py (dependências + idempotência)
                                              │
                                    baixo/médio vs alto/irreversível
                                              │
                                              ▼
                                        trilha.py (JSONL + SHA-256 encadeado)
```

## Uso rápido (1 comando)

```bash
uv run --with pytest pytest -v
PYTHONPATH=src python3 -m trilha_controle.cli executar exemplos/plano_exemplo.json --trilha /tmp/trilha.jsonl --simular
```

## O que os testes verificam

| Caso | Módulo | Comportamento comprovado |
|---|---|---|
| Barreira humana + liberação | `politica.py` / `executor.py` | Executa etapa segura, pausa etapa irreversível e retoma só após aprovação |
| Idempotência | `executor.py` | Reexecução do plano não repete etapas já concluídas |
| Integridade criptográfica | `trilha.py` | Edição de um único campo em linha antiga quebra a verificação `SHA-256` |
| Simulação seca | `cli.py` | `--simular` avalia o plano sem gravar na trilha |

## Limitações declaradas

- Encadeamento local em `SHA-256` detecta alteração em linhas anteriores, mas não substitui assinatura criptográfica externa ou cópia imutável remota.
- Licença: [MIT](LICENSE).
