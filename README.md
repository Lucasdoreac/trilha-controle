# `trilha-controle`

Roda um plano em etapas sem repetir o que já foi feito, **para antes de qualquer etapa arriscada** até uma pessoa aprovar com a própria chave SSH, e anota tudo numa trilha que acusa se alguém editar, cortar ou apagar o registro.

- **Especificação:** [SPEC.md](SPEC.md)
- **Página do projeto:** <https://lucasdoreac.github.io/trilha-controle/>
- **Portfólio:** <https://lucasdoreac.github.io/>

## Rodar

Precisa de Python 3.11 ou mais novo e do `ssh-keygen` (já vem no macOS e no Linux). Não tem dependência.

```bash
export PYTHONPATH=src
python3 -m trilha_controle executar exemplos/plano_exemplo.json --trilha /tmp/trilha.jsonl --aprovadores aprovadores
```

As duas primeiras etapas do exemplo rodam de verdade (`uname -s` e um teste numérico). A terceira é irreversível: o programa para e sai com código `3`. Para aprovar, quem está no arquivo `aprovadores` assina com a chave:

```bash
python3 -m trilha_controle aprovar exemplos/plano_exemplo.json --trilha /tmp/trilha.jsonl \
  --etapa publicar-alteracao --por Hako --chave ~/.ssh/id_ed25519 --aprovadores aprovadores
python3 -m trilha_controle executar exemplos/plano_exemplo.json --trilha /tmp/trilha.jsonl --aprovadores aprovadores
python3 -m trilha_controle verificar /tmp/trilha.jsonl
```

O arquivo `aprovadores` segue o formato `allowed_signers` do SSH:

```text
Hako namespaces="trilha-controle" ssh-ed25519 AAAA...
```

`--simular` mostra o que rodaria, sem executar nem gravar: não cria a trava, não recupera a trilha e não mexe na âncora. Se houver gravação não confirmada, ela aparece em `pendencias`. Testes: `HARNESS2_FONTE=.venv/fontes/harness2 uv run --offline --with pytest pytest -q` (81 testes com a fonte local do Harness²).

## Como funciona

- **Executa de verdade.** Cada etapa traz um `comando` (lista, sem shell, com limite de tempo). Etapa sem comando vira falha, nunca "concluída".
- **Não repete.** Etapa concluída é pulada na rodada seguinte. Se o conteúdo dela mudar depois de concluída, o plano é recusado.
- **Para antes do risco.** Risco alto ou irreversível espera aprovação. Etapa que começou e não terminou (queda no meio) também espera, porque pode ter agido.
- **Confere antes de repetir.** Em etapa incerta com `conferir`, a Trilha aceita somente `{"estado":"presente"}`, `{"estado":"ausente"}` ou `{"estado":"incerto"}` e registra o resultado observado. Se o efeito já existe, registra `reconciliada` e não executa de novo. Se estiver ausente ou a conferência não souber, pede uma decisão assinada.
- **A decisão de retomada é específica.** `--decisao executar_novamente` e `--decisao reconhecer_como_feito` são assinaturas diferentes. Sem conferência, a etapa interrompida continua exigindo uma dessas escolhas. Se a etapa mudou depois da queda, a conferência não roda e só `executar_novamente` é aceito.
- **A chave e o limite.** O comando e a conferência recebem a mesma `TRILHA_CHAVE`, estável para a trilha e a chave idempotente. No estouro de tempo, encerra o grupo de processos do comando com `SIGTERM` e, após 0,3 s, `SIGKILL`; registra efeito incerto e não repete automaticamente. O mesmo vale para comando encerrado por sinal e para erro da Trilha depois que o processo começou. Há um limite para descendentes que saem do grupo (abaixo). O destino precisa respeitar a chave para deduplicar.
- **A aprovação é de uma pessoa.** A assinatura SSH fica presa a esta trilha, a esta posição e ao conteúdo efetivo declarado da etapa. Entradas declaradas, diretório de trabalho e variáveis de `ambiente` entram no resumo; trocar qualquer um deles depois do sim exige nova aprovação. Para `segredos`, só o nome entra no resumo, então mudanças no valor não são detectadas. As dependências precisam estar concluídas e as entradas declaradas precisam existir antes da assinatura. Entrada relativa vale a partir da pasta em que o comando roda: `diretorio_trabalho`, se declarado, ou a pasta atual. Antes de assinar, a tela mostra parâmetros, pasta e valores de `ambiente`; ponha em `segredos` o que não pode aparecer.
- **Erros de ações Python não expõem a mensagem da exceção** na trilha; fica registrado somente o tipo.
- **A trilha acusa adulteração.** Cada linha guarda o resumo SHA-256 da anterior, e uma âncora fora da pasta (`~/.local/state/trilha-controle/`, ou `TRILHA_CONTROLE_ESTADO`) guarda o tamanho e o último resumo. Uma trava de arquivo impede que duas execuções escrevam ao mesmo tempo.
- **A gravação recupera cortes testados.** A âncora mantém o evento exato pendente até a linha JSONL estar gravada com o terminador e sincronizada. A abertura fora da simulação (executar, aprovar, verificar ou métricas) completa o que faltar somente se o fim do arquivo for o começo exato desse evento; qualquer diferença é recusada sem escrever e sem executar. `verificar` também recusa uma conclusão sem início correspondente.

## O que foi medido (11/12/2026 e 23/12/2026)

15 de 15 ataques barrados ou comportamentos corretos, entre eles: chave de intruso assinando como Hako, aprovação forjada com hash e âncora refeitos, aprovação reaproveitada depois de trocar o comando, aprovação copiada de outra trilha, corte do fim, apagamento total, edição de um evento, ação sem comando e oito gravações simultâneas. A versão anterior aceitava qualquer nome como aprovador, anotava "concluída" sem executar nada e não percebia o fim cortado.

Em 23/12/2026, os testes confirmaram que alterar entrada ou variável de `ambiente` depois da aprovação invalida a assinatura, uma dependência pendente impede aprovar, o valor em `segredos` não entra no resumo, dois cortes de gravação são recuperados, conclusão sem início é recusada, efeito presente é reconciliado e processo descendente é encerrado no estouro. A prova completa passou com a fonte local do Harness²: `HARNESS2_FONTE=.venv/fontes/harness2 ./provas/rodar.sh` (37 testes, 15/15 ataques/comportamentos e dois ciclos com 35 eventos íntegros cada). Ainda não foram medidos destinos remotos, queda de energia, escrita parcial da linha, nem destino que implemente deduplicação real por `TRILHA_CHAVE`.

## Limite conhecido: descendentes fora do grupo

O encerramento alcança só o grupo de processos do comando (`killpg`). Um descendente que mude de grupo ou de sessão (`setsid`, `setpgid`, serviço que se desprende) **não é encerrado** e pode continuar agindo.

Se ele segurar a saída do comando até o limite de tempo, a etapa fica `incerta`, a Trilha deixa de esperar e nada é repetido sem decisão assinada.

**Não é detectável:** descendente que sai do grupo, fecha a saída e deixa o comando terminar normalmente. A etapa é registrada como `concluida`, ou como `falha` se o código de saída não for zero, e uma `falha` pode ser executada de novo com o descendente ainda agindo. Depois de um término normal, a Trilha também não verifica o que ficou rodando no próprio grupo.

Não use a Trilha como contenção de processos. Em comando que desprende processos, use risco alto e confira o destino antes de repetir.

## Trilhas criadas por versões anteriores

O evento inicial de uma trilha nova registra `"formato": 2`. Trilha sem o campo é do formato 1: é lida com as mesmas regras e continua no formato 1, mesmo recebendo eventos novos. Formato desconhecido é recusado. Nada é migrado nem reescrito. Uma trilha íntegra continua sendo lida, e a aprovação de etapa sem os campos novos mantém o mesmo resumo. Passam a ser recusados ou a exigir ação:

- evento `concluida`, `falha`, `incerta` ou `reconciliada` sem o `iniciada` correspondente (por exemplo, registrado à mão com `registrar_evento`): a trilha inteira é recusada;
- última linha sem terminador e sem evento pendente na âncora: recusada;
- etapa interrompida: a aprovação antiga, sem `--decisao`, não libera; é preciso assinar uma decisão.

Uma trilha recusada fica como está no disco. Guarde-a como registro e use um caminho novo, depois de conferir no destino o que já foi feito: a trilha nova não sabe das etapas concluídas na antiga.

## Uso com Harness²

Em 11/12/2026, o demonstrador local rodou nos modos paralelo e sequencial. Em cada modo, a biblioteca recebeu uma entrada após a assinatura SSH. Duas retomadas pelo motor acrescentaram zero execuções. Para repetir no ambiente preparado, rode `./provas/rodar.sh`. [Preparo, uso e limites da integração](docs/HARNESS2.md).

## Limites

- Quem controla a conta do computador pode reescrever a trilha e a âncora juntas. A trilha mostra a adulteração de quem não tem esse acesso; aprovações continuam protegidas pela assinatura. Para mais garantia, copie a âncora para outro lugar.
- A trilha guarda só o tamanho e o resumo da saída de cada comando, para não gravar segredo.
- Licença [MIT](LICENSE).
