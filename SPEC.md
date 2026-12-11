# Especificação técnica · `trilha-controle`

## 1. Resumo e posicionamento (Sistemas e Plataforma · 2026–2027)

`trilha-controle` é um **motor declarativo de execução idempotente com política de risco, barreira de aprovação humana e trilha de auditoria encadeada por `SHA-256`**. Ele garante que fluxos operacionais e automações só executem etapas após validar dependências e regras de risco, travando qualquer ação irreversível até receber confirmação explícita e mantendo um histórico verificável contra adulterações.

### Por que este repositório existe (pesquisa de mercado)
- Em engenharia de plataforma e sistemas distribuídos para 2026–2027, aplicações triviais de CRUD não demonstram maturidade; vagas e projetos consultivos exigem domínio de **laços de controle declarativos, idempotência, modos de falha explícitos, política-como-código, auditoria e observabilidade**.
- O projeto transforma em biblioteca pública e testável o padrão arquitetural de controle de execução e aprovação humana que sustenta assistentes e orquestradores confiáveis.

## 2. Público e casos de uso

| Público | Problema resolvido | Forma de uso |
|---|---|---|
| Engenharia de plataforma e automação interna | Evitar execução duplicada ou ações destrutivas sem aprovação | Planos declarativos com chave de idempotência e `--simular` |
| Operações com agentes autônomos e serviços críticos | Saber exatamente o que mudou, quando e quem autorizou | Trilha `JSONL` encadeada por `SHA-256` + comando `verificar` |
| Recrutadores técnicos e liderança | Avaliar domínio de máquinas de estado, tolerância a falha e integridade | Testes reproduzíveis e métricas de execução em 1 comando |

## 3. Arquitetura e fluxo

```text
[Plano JSON (etapas, dependências, risco)]
                 │
                 ▼
      ┌──────────────────────┐
      │   Política + Grafo   │  (ordena dependências e verifica idempotência)
      └──────────┬───────────┘
                 │
        ┌────────┴────────┐
        ▼                 ▼
  [risco baixo]   [risco alto / irreversível]
   executa etapa   sem aprovação -> pausa em 'aguardando_aprovacao'
        │                 │
        └────────┬────────┘
                 ▼
      ┌──────────────────────┐
      │ Trilha SHA-256 JSONL │  -> evento(hash_anterior -> hash_atual)
      └──────────────────────┘  -> `verificar` acusa qualquer adulteração
```

## 4. Requisitos funcionais

| Código | Requisito | Módulo | Verificação |
|---|---|---|---|
| `RF-01` | Reconciliar um plano declarativo respeitando dependências entre etapas e ignorando etapas já concluídas com a mesma chave de idempotência. | `executor.py` | `tests/test_trilha.py` |
| `RF-02` | Avaliar política de risco por etapa: etapas `baixo`/`medio` (quando permitidas pela política) executam; `alto` ou `irreversivel` bloqueiam em `aguardando_aprovacao` até aprovação registrada. | `politica.py` / `executor.py` | `tests/test_trilha.py` |
| `RF-03` | Gravar cada transição em trilha `JSONL` encadeada por `SHA-256` canônico (`hash_anterior` + `hash_atual`) e prover verificação capaz de detectar edição, remoção ou reordenação de linhas. | `trilha.py` | `tests/test_trilha.py` |
| `RF-04` | Suportar modo simulação (`--simular`) sem executar efeitos nem gravar estado definitivo, e exportação de métricas operacionais (etapas concluídas, pausadas, latência média/P95). | `executor.py` / `cli.py` | `tests/test_trilha.py` |

## 5. Requisitos não-funcionais

- **Zero dependência externa obrigatória:** biblioteca padrão Python 3.11+ (`hashlib`, `json`, `time`, `dataclasses`, `pathlib`).
- **Determinismo e rastreabilidade:** serialização JSON ordenada (`sort_keys=True`) garante o mesmo resumo criptográfico entre máquinas.

## 6. Limitações declaradas

- Encadeamento `SHA-256` local prova integridade contra edição posterior do arquivo desde o bloco inicial, mas sem assinatura assimétrica externa ou armazenamento WORM remoto não impede reescrita completa da raiz sem cópia externa.
- O executor padrão opera com manipuladores registráveis em Python ou ações simuladas declarativas para manter segurança no ambiente de demonstração.

## 7. Ligação com o portfólio principal

- Página própria em [docs/index.html](docs/index.html) (`https://lucasdoreac.github.io/trilha-controle/`).
- Integrada ao portfólio principal e ao currículo em `https://lucasdoreac.github.io/trabalho/trilha-controle/` e `https://lucasdoreac.github.io/cv/`.
