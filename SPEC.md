# Especificação · `trilha-controle`

## 1. Objetivo

Rodar um plano de etapas com três garantias: não repetir o que já foi feito, não fazer nada arriscado sem a assinatura de uma pessoa autorizada e deixar um registro que acusa adulteração.

## 2. Fluxo

```text
plano JSON ─▶ executor.py  ordena dependências, pula o concluído, roda o comando sem shell
                 │
                 ├─ risco baixo ou médio ─────────────▶ executa
                 └─ risco alto, irreversível ou etapa interrompida
                        └─▶ espera aprovacao.py (assinatura SSH presa à trilha, à posição e à etapa)
                 │
                 ▼
            trilha.py  JSONL encadeado por SHA-256 + âncora fora da pasta + trava de arquivo
```

## 3. Requisitos e testes que os provam

Os testes do núcleo ficam em `tests/test_trilha.py`.

| Código | Requisito | Teste |
|---|---|---|
| `RF-01` | Executar o comando de cada etapa de verdade; ação sem comando, comando com erro e estouro de tempo viram falha. | `test_executa_de_verdade_para_no_risco_e_nao_repete`, `test_acao_sem_executor_falha_em_vez_de_fingir`, `test_comando_com_erro_vira_falha_e_pode_tentar_de_novo`, `test_limite_de_tempo` |
| `RF-02` | Não repetir etapa concluída; recusar etapa concluída cujo conteúdo mudou e plano com chave repetida. | `test_executa_de_verdade_para_no_risco_e_nao_repete`, `test_etapa_concluida_que_muda_e_recusada`, `test_plano_com_chave_repetida_e_recusado` |
| `RF-03` | Parar antes de risco alto ou irreversível e de etapa interrompida no meio; sem lista de aprovadores, nada arriscado roda. | `test_etapa_interrompida_no_meio_espera_pessoa`, `test_sem_lista_de_aprovadores_nada_arriscado_roda` |
| `RF-04` | Aceitar só aprovação assinada por chave da lista, para esta trilha, esta posição e o conteúdo exato da etapa. | `test_estranho_nao_aprova_em_nome_de_ninguem`, `test_plano_trocado_depois_do_sim_perde_a_aprovacao`, `test_aprovacao_de_outra_trilha_nao_vale` |
| `RF-05` | Acusar edição, corte, apagamento e reescrita da trilha e recusar executar sobre trilha adulterada. | `test_acusa_adulteracao_e_se_recusa_a_executar` |
| `RF-06` | Manter a trilha íntegra com gravações e execuções simultâneas. | `test_gravacoes_e_execucoes_simultaneas` |
| `RF-07` | `--simular` não grava nem executa. | `test_simulacao_nao_grava_nem_executa` |

## 4. Requisitos não funcionais

- Só biblioteca padrão do Python 3.11 ou mais novo, mais o `ssh-keygen` do sistema.
- A trilha guarda só tamanho e resumo da saída dos comandos.

## 5. Medições

| Data | O que | Resultado |
|---|---|---|
| 11/12/2026 | 15 ataques e comportamentos (chave de intruso, aprovação forjada com hash e âncora refeitos, aprovação reaproveitada, copiada de outra trilha, corte, apagamento, edição, ação sem comando, comando com erro, 8 gravações simultâneas) | 15 corretos |
| 11/12/2026 | Plano de exemplo pela linha de comando: executar, aprovar com chave SSH, executar de novo, verificar | 3 etapas concluídas, 9 eventos íntegros, 5 ms em média por etapa |

## 6. Limites

- Quem controla a conta do computador pode reescrever trilha e âncora juntas; só as aprovações continuam protegidas pela assinatura. Copiar a âncora para outro lugar resolve.
- A ordem entre etapas independentes segue a ordem do arquivo; não roda etapas em paralelo.

## 7. Páginas

- Projeto: <https://lucasdoreac.github.io/trilha-controle/>
- Portfólio: <https://lucasdoreac.github.io/trabalho/trilha-controle/>

## 8. Integração com Harness² · 11/12/2026

`executar_tarefa` importa o registro de uma tarefa com resumo válido e exige aprovação para gravar sua experiência na biblioteca. A assinatura abrange a árvore escolhida, os campos da experiência, a execução e o destino. O módulo é opcional.

| Verificação | Resultado |
|---|---|
| Modos paralelo e sequencial, uma tarefa por modo, k = 2 | 4 propostas, 8 execuções (incluindo bases e finais), 2 composições, 1 escolha e 1 adoção por modo. 35 eventos íntegros em cada trilha. |
| Aprovar e chamar o motor mais duas vezes | Primeira retomada grava a entrada. Segunda preserva a data de gravação do índice e a trilha inteira. Zero novas execuções ou chamadas ao editor nas duas. |
| Lição alterada depois da assinatura | A biblioteca continua vazia e o motor pede outra assinatura. |
| Interrupção ao importar os registros do resumo | A retomada pula o registro concluído e completa os restantes. |
| Trilha cortada | A integração recusa o ciclo antes de executar a tarefa. |

As verificações estão em `tests/test_harness2.py` e `provas/ciclo.py`. [Escopo e condições de retomada](docs/HARNESS2.md).
