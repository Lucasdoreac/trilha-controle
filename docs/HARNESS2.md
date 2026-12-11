# Aprovação da adoção no Harness²

Em 11/12/2026, o ponto comum à primeira adoção e à retomada era a chamada a `Library.add`. O artigo distingue o ajuste para a tarefa atual do aprendizado que passa para as próximas. Escolhemos proteger a segunda operação, na biblioteca por domínio. [Artigo](https://arxiv.org/abs/2610.14224).

## Onde o motor permite intervir

A revisão examinada foi `6868817518876de8fd170c6a8354daca273b6191`.

- `run_task` recebe a biblioteca do chamador. Depois de propor, sondar, compor, escolher e extrair a lição, passa a árvore escolhida e a experiência a `mode_lib.add`. [Assinatura](https://github.com/google-research/harness2/blob/6868817518876de8fd170c6a8354daca273b6191/harness2/core/schedule.py#L619-L635) e [adoção](https://github.com/google-research/harness2/blob/6868817518876de8fd170c6a8354daca273b6191/harness2/core/schedule.py#L606-L616).
- A retomada confere entradas, saída e árvore, depois reconstrói a chamada à biblioteca. Uma exceção para pedir aprovação durante a primeira chamada seria registrada como falha do modo. A integração retém os argumentos em memória, deixa o motor salvar seu resumo e só então aplica a política de risco. [Retomada](https://github.com/google-research/harness2/blob/6868817518876de8fd170c6a8354daca273b6191/harness2/core/schedule.py#L380-L464), [restauração](https://github.com/google-research/harness2/blob/6868817518876de8fd170c6a8354daca273b6191/harness2/core/schedule.py#L201-L236) e [tratamento de falha](https://github.com/google-research/harness2/blob/6868817518876de8fd170c6a8354daca273b6191/harness2/core/schedule.py#L715-L733).
- O resumo do modo contém os rótulos das sondagens e as dimensões das propostas e composições. A trilha registra as fases a partir desse resumo, na ordem lógica dos lotes. As datas na trilha são as da importação. [Etapas](https://github.com/google-research/harness2/blob/6868817518876de8fd170c6a8354daca273b6191/harness2/core/recursion.py#L84-L110) e [contagem](https://github.com/google-research/harness2/blob/6868817518876de8fd170c6a8354daca273b6191/harness2/core/ledger.py#L124-L148).
- A biblioteca grava a árvore, a experiência e o índice. A integração entrega os mesmos argumentos a esse método após conferir a assinatura SSH. [Gravação](https://github.com/google-research/harness2/blob/6868817518876de8fd170c6a8354daca273b6191/harness2/core/library.py#L106-L151) e [assinatura, identidade e lista de aprovadores no OpenSSH](https://man.openbsd.org/ssh-keygen#ALLOWED_SIGNERS).

O encadeamento e os resumos de conteúdo usam SHA-256. A autenticação do aprovador vem da assinatura SSH. [Especificação do SHA-256, seção 6.2](https://www.rfc-editor.org/rfc/rfc6234#section-6.2).

## Como usar

No programa que já fornece o adaptador e o proponente a `run_task`, use o módulo opcional e uma pasta de controle exclusiva para a tarefa, o modo e a execução. Mantenha as pastas da biblioteca e do controle sob a guarda do operador. Processe uma tarefa por vez em cada biblioteca. Prossiga para a próxima quando a adoção terminar.

```python
from pathlib import Path
from harness2.core.library import Library
from trilha_controle.harness2 import executar_tarefa

biblioteca = Library(Path("biblioteca/agg"), adapter.domain_of(tarefa), adapter.substrate.surface())
resultado = executar_tarefa(tarefa, 2, adapter=adapter, prop=prop,
                            runs_root=adapter.spec.runs_root, biblioteca=biblioteca,
                            modo="agg", controle=Path("controle"), aprovadores=Path("aprovadores"))
```

Se `aguardando_aprovacao` contiver `adotar`, consulte a escolha em `controle/plano.json`, a árvore escolhida em `harnesses/<rótulo>` da tarefa e a experiência em `summary.json`. Com a chave e a lista de aprovadores do operador, use o comando do núcleo e repita a chamada Python.

```sh
python3 -m trilha_controle aprovar controle/plano.json --trilha controle/trilha.jsonl \
  --etapa adotar --por Hako --chave ~/.ssh/id_ed25519 --aprovadores aprovadores
```

O núcleo já sabia parar no risco e conferir a assinatura. Faltava ligar a etapa aos dados da adoção. O plano agora inclui SHA-256 de toda a árvore e dos campos entregues a `add`, junto com tarefa, modo, execução e destino. Na retomada, o plano é reconstruído dos argumentos recebidos do motor. O demonstrador nativo chama `run_domain`, que cria as próprias bibliotecas. Por isso a prova usa diretamente `run_task`, com os mesmos `DemoAdapter` e `DemoProposer`. [Entrada do demonstrador](https://github.com/google-research/harness2/blob/6868817518876de8fd170c6a8354daca273b6191/harness2/cli/demo.py#L36-L48).

## Prova local

Rode `./provas/rodar.sh`. Requer Python 3.12, OpenSSH, uv com pytest já disponível em seu armazenamento local e a fonte do Harness². Neste Mac, a cópia para a rotina diária está em `.venv/fontes/harness2`. Para prepará-la a partir do clone pedido:

```sh
mkdir -p .venv/fontes/harness2
git -C /private/tmp/harness2-trilha-controle archive \
  6868817518876de8fd170c6a8354daca273b6191 harness2 LICENSE | tar -x -C .venv/fontes/harness2
./provas/rodar.sh
```

Também é possível indicar uma cópia local por `HARNESS2_FONTE`. O comando diário desativa a rede do uv. Os editores são determinísticos, as chaves de teste são descartáveis e o executor roda o somador local do demonstrador.

## Limites medidos e de escopo

A trilha começa a importar as etapas depois que o motor fecha um resumo válido. Uma interrupção durante essa importação pode ser retomada. Antes do resumo, a repetição de trabalho depende do executor do Harness². A prova cobre a retomada da importação e a pausa antes de gravar a adoção. Se o processo cair dentro de `Library.add`, a gravação pode estar parcial. Confira a biblioteca e o índice antes de liberar outra tentativa. A retomada confere o resumo dos arquivos da entrada já aprovada e a presença do índice. A prova modifica a experiência depois da adoção e confirma a recusa nos dois modos.

A proteção vale para chamadas por `executar_tarefa`. O executor, os comandos que os agentes rodam durante as sondagens e as chamadas diretas a `run_domain` ficam fora dessa barreira. Os ensaios usaram o demonstrador em macOS arm64. Linux, modelos pagos e executores externos ficaram fora da medição.
