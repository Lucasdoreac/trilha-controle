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
| `RF-01` | Executar o comando de cada etapa de verdade; ação sem comando e erro comum viram falha; estouro vira estado incerto, encerra o grupo e não autoriza repetição automática. | `test_executa_de_verdade_para_no_risco_e_nao_repete`, `test_acao_sem_executor_falha_em_vez_de_fingir`, `test_comando_com_erro_vira_falha_e_pode_tentar_de_novo`, `test_limite_de_tempo`, `test_estouro_de_tempo_encerra_processos_descendentes`, `test_descendente_fora_do_grupo_deixa_incerto_e_nao_repete`, `test_membro_do_grupo_que_ignora_sigterm_e_encerrado`, `test_falha_do_killpg_deixa_incerto`, `test_erro_depois_de_iniciar_o_processo_deixa_incerto`, `test_comando_morto_por_sinal_deixa_incerto`, `test_comando_que_nem_inicia_continua_sendo_falha` |
| `RF-02` | Não repetir etapa concluída; recusar etapa concluída cujo conteúdo mudou e plano com chave repetida. | `test_executa_de_verdade_para_no_risco_e_nao_repete`, `test_etapa_concluida_que_muda_e_recusada`, `test_plano_com_chave_repetida_e_recusado` |
| `RF-03` | Parar antes de risco alto ou irreversível e de etapa interrompida no meio; sem lista de aprovadores, nada arriscado roda. Etapa incerta exige decisão assinada explícita para repetir ou reconhecer como feita. | `test_etapa_interrompida_no_meio_espera_pessoa`, `test_sem_lista_de_aprovadores_nada_arriscado_roda`, `test_conferencia_incerta_exige_decisao_assinada`, `test_conferencia_ausente_so_reexecuta_com_decisao_assinada` |
| `RF-04` | Aceitar só aprovação assinada por chave da lista, para esta trilha, esta posição e o conteúdo efetivo declarado da etapa: entradas, diretório de trabalho e variáveis selecionadas. Exigir dependências concluídas antes de assinar e recalcular o resumo antes de executar. | `test_estranho_nao_aprova_em_nome_de_ninguem`, `test_plano_trocado_depois_do_sim_perde_a_aprovacao`, `test_aprovacao_de_outra_trilha_nao_vale`, `test_troca_de_arquivo_de_entrada_invalida_aprovacao`, `test_troca_de_ambiente_invalida_aprovacao`, `test_aprovacao_nao_pode_anteceder_dependencia_concluida`, `test_entrada_relativa_e_a_que_o_comando_usa`, `test_atalho_trocado_dentro_da_entrada_perde_a_aprovacao`, `test_nao_se_aprova_entrada_ausente`, `test_quem_assina_ve_parametros_e_valor_do_ambiente` |
| `RF-05` | Acusar edição, corte, apagamento e reescrita da trilha; recuperar evento exato pendente após queda depois da âncora, no meio da linha ou depois dela, sem confirmar linha sem terminador e recusando cauda diferente; recusar conclusão sem início correspondente; registrar o estado da conferência e reconciliar apenas depois de confirmação ou decisão assinada. | `test_acusa_adulteracao_e_se_recusa_a_executar`, `test_recupera_gravacao_interrompida_da_trilha`, `test_recupera_cauda_compativel_e_termina_a_linha`, `test_cauda_incompativel_falha_sem_escrever`, `test_sem_pendencia_linha_sem_lf_e_recusada`, `test_queda_durante_a_recuperacao_mantem_a_pendencia`, `test_queda_ao_gravar_a_conclusao_nao_repete_o_efeito`, `test_conclusao_forjada_pendente_e_recusada_sem_escrever`, `test_verificar_recusa_conclusao_sem_inicio`, `test_efeito_existente_e_reconciliado_sem_repetir`, `test_conferencia_incerta_exige_decisao_assinada` |
| `RF-08` | Conferir efeito após interrupção com saída JSON exata `{"estado":"presente"}`, `{"estado":"ausente"}` ou `{"estado":"incerto"}`; estados inválidos/erro/estouro são incertos. Exportar chave estável e encerrar o grupo de processos no estouro. | `test_efeito_existente_e_reconciliado_sem_repetir`, `test_conferencia_ausente_so_reexecuta_com_decisao_assinada`, `test_conferencia_incerta_exige_decisao_assinada`, `test_estouro_de_tempo_encerra_processos_descendentes`, `test_chave_idempotente_e_estavel_entre_tentativas`, `test_etapa_trocada_depois_da_queda_nao_e_reconciliada` |
| `RF-06` | Manter a trilha íntegra com gravações e execuções simultâneas. | `test_gravacoes_e_execucoes_simultaneas` |
| `RF-07` | `--simular` não grava nem executa: não cria nem trunca a trava, não recupera a trilha, não atualiza a âncora e indica a pendência. | `test_simulacao_nao_grava_nem_executa`, `test_simulacao_nao_escreve_e_indica_a_pendencia`, `test_simulacao_sem_trilha_nao_cria_pasta_trava_nem_arquivo` |

## 4. Requisitos não funcionais

- Só biblioteca padrão do Python 3.11 ou mais novo, mais o `ssh-keygen` do sistema.
- A trilha guarda só tamanho e resumo da saída dos comandos.
- O resumo da aprovação inclui hashes das entradas declaradas, o caminho resolvido do diretório de trabalho e hashes de variáveis declaradas em `ambiente`. Em `segredos`, só os nomes entram no resumo; os valores não são verificados. Erros de ações Python registram somente o tipo da exceção.
- Entradas não declaradas e o ambiente não declarado não ficam cobertos pela assinatura; continua existindo uma janela entre a conferência e a execução.
- A âncora guarda o evento pendente enquanto o JSONL é gravado; na abertura fora da simulação, a Trilha completa a linha só se a cauda for o começo exato desse evento, sincroniza e então confirma a âncora. Só o LF separa linhas. Os cortes foram simulados em arquivo; isso não prova queda de energia nem reconciliação do efeito externo.
- O encerramento alcança só o grupo de processos do comando e nunca espera sem prazo. Depois de iniciado, estouro, término por sinal e erro da Trilha viram `incerta`. Não é coberto o descendente que sai do grupo, fecha a saída e deixa o comando terminar normalmente (ver README, "Limite conhecido").
- O evento inicial registra o formato (2). Sem o campo, a trilha é lida como formato 1, sem reescrita; formato desconhecido é recusado (`test_le_trilha_legada_sem_migrar_e_respeita_a_aprovacao_antiga`, `test_formato_desconhecido_e_recusado_sem_escrever`).
- Trilhas de versões anteriores não são migradas; o que passa a ser recusado está no README, em "Trilhas criadas por versões anteriores".
- Quando declarada, `conferir` roda sem shell e precisa imprimir exatamente um objeto JSON com `estado` igual a `presente`, `ausente` ou `incerto`. Erro, estouro, saída adicional ou formato inválido viram `incerto`. A Trilha não consegue impedir que o comando de conferência escreva no destino.
- `presente` registra `reconciliada`; `ausente`/`incerto` esperam decisão humana assinada. A assinatura distingue `executar_novamente` de `reconhecer_como_feito`. O comando e a conferência recebem `TRILHA_CHAVE`, derivada da identidade da trilha e da chave de idempotência.
- Em estouro de tempo, o executor encerra o grupo com `SIGTERM`, espera 0,3 s e usa `SIGKILL` se necessário; o resultado fica incerto. Uma conferência e uma execução podem observar estados diferentes. `TRILHA_CHAVE` só evita duplicação se o destino respeitar essa chave.

## 5. Medições

| Data | O que | Resultado |
|---|---|---|
| 11/12/2026 | 15 ataques e comportamentos (chave de intruso, aprovação forjada com hash e âncora refeitos, aprovação reaproveitada, copiada de outra trilha, corte, apagamento, edição, ação sem comando, comando com erro, 8 gravações simultâneas) | 15 corretos |
| 11/12/2026 | Plano de exemplo pela linha de comando: executar, aprovar com chave SSH, executar de novo, verificar | 3 etapas concluídas, 9 eventos íntegros, 5 ms em média por etapa |
| 23/12/2026 | Alterar entrada ou variável de ambiente após aprovação; aprovar antes de concluir dependência; exceção de ação com segredo plantado | 4 testes direcionados passaram; a execução inicial dos três ataques de assinatura/dependência falhou antes da correção |
| 23/12/2026 | Queda após âncora, queda após linha JSONL e conclusão sem início | 3 casos passaram; registro pendente recuperado sem duplicação e conclusão forjada recusada |
| 23/12/2026 | Efeito presente/ausente/incerto, decisão assinada, chave estável e grupo de processos após estouro | 5 casos direcionados; prova completa com 37 testes, 15/15 ataques/comportamentos e dois ciclos íntegros |
| 24/12/2026 | Entrada relativa com plano em outra pasta, atalho trocado, entrada ausente, tela de assinatura e etapa trocada depois da queda | Os 5 casos falharam antes da correção e passaram depois; suíte com 42 testes |
| 29/12/2026 | Simulação com pendência, caudas parciais compatíveis e incompatíveis, queda na recuperação e conclusão forjada pendente | 16 dos casos novos falharam antes da correção; suíte com 64 testes |
| 29/12/2026 | Leitura de trilha legada, formato desconhecido, simulação negativa nas provas e descendente fora do grupo | Suíte com 71 testes e 19 casos nas provas; o descendente fora do grupo não é coberto |
| 29/12/2026 | Descendente fora do grupo segurando a saída, falha do `killpg`, erro depois de iniciar, término por sinal e membro do grupo que ignora `SIGTERM` | Os casos de grupo, `killpg` e erro falharam antes da correção (o de sinal não foi rodado antes); suíte com 81 testes e nenhum processo sintético restante |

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
