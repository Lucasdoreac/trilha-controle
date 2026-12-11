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

`--simular` mostra o que rodaria, sem executar nem gravar. Testes: `uv run --with pytest pytest -q` (24 testes com a fonte local do Harness²).

## Como funciona

- **Executa de verdade.** Cada etapa traz um `comando` (lista, sem shell, com limite de tempo). Etapa sem comando vira falha, nunca "concluída".
- **Não repete.** Etapa concluída é pulada na rodada seguinte. Se o conteúdo dela mudar depois de concluída, o plano é recusado.
- **Para antes do risco.** Risco alto ou irreversível espera aprovação. Etapa que começou e não terminou (queda no meio) também espera, porque pode ter agido.
- **A aprovação é de uma pessoa.** A assinatura SSH fica presa a esta trilha, a esta posição e ao conteúdo exato da etapa. Trocar o comando depois do sim, copiar a aprovação para outra trilha ou forjar o registro não executa nada.
- **A trilha acusa adulteração.** Cada linha guarda o resumo SHA-256 da anterior, e uma âncora fora da pasta (`~/.local/state/trilha-controle/`, ou `TRILHA_CONTROLE_ESTADO`) guarda o tamanho e o último resumo. Uma trava de arquivo impede que duas execuções escrevam ao mesmo tempo.

## O que foi medido (11/12/2026)

15 de 15 ataques barrados ou comportamentos corretos, entre eles: chave de intruso assinando como Hako, aprovação forjada com hash e âncora refeitos, aprovação reaproveitada depois de trocar o comando, aprovação copiada de outra trilha, corte do fim, apagamento total, edição de um evento, ação sem comando e oito gravações simultâneas. A versão anterior aceitava qualquer nome como aprovador, anotava "concluída" sem executar nada e não percebia o fim cortado.

## Uso com Harness²

Em 11/12/2026, o demonstrador local rodou nos modos paralelo e sequencial. Em cada modo, a biblioteca recebeu uma entrada após a assinatura SSH. Duas retomadas pelo motor acrescentaram zero execuções. Para repetir no ambiente preparado, rode `./provas/rodar.sh`. [Preparo, uso e limites da integração](docs/HARNESS2.md).

## Limites

- Quem controla a conta do computador pode reescrever a trilha e a âncora juntas. A trilha mostra a adulteração de quem não tem esse acesso; aprovações continuam protegidas pela assinatura. Para mais garantia, copie a âncora para outro lugar.
- A trilha guarda só o tamanho e o resumo da saída de cada comando, para não gravar segredo.
- Licença [MIT](LICENSE).
