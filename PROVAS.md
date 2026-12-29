# Provas

## Prova ambiental (publicação em staging)

Só dados sintéticos: pacote, destino, chaves e trilhas ficam em uma pasta temporária, sem rede.

Os dois scripts de `provas/` são copiados sem alteração. O plano é o de `exemplos/`, com uma diferença: o caminho dos scripts vira absoluto, para que todo processo da prova leve a pasta temporária na linha de comando.

Rode o bloco abaixo com `sh`, na raiz do repositório:

```sh
set -u
repo=$PWD
d=$(mktemp -d "${TMPDIR:-/tmp}/trilha-ambiental.XXXXXX")
marca=$(basename "$d")
erros=0
limpar() { rm -rf "$d"; }
trap limpar EXIT INT TERM

confere() { if [ "$2" = "$3" ]; then echo "ok     $1 ($3)"; else echo "FALHOU $1: esperado $2, obtido $3"; erros=1; fi; }
trilha() {
    env -i PATH=/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin HOME="$d" PYTHONDONTWRITEBYTECODE=1 \
        PYTHONPATH="$repo/src" TRILHA_CONTROLE_ESTADO="$d/estado" \
        TRILHA_PACOTE="$d/pacote" TRILHA_DESTINO="$destino" \
        python3.12 -m trilha_controle.cli "$@" >>"$d/saida.log" 2>&1
    echo $?
}
executar() { trilha executar "$d/plano.json" --trilha "$d/$1.jsonl" --aprovadores "$d/aprovadores"; }
aprovar() { trilha aprovar "$d/plano.json" --trilha "$d/$1.jsonl" --etapa publicar-staging --por teste --chave "$d/$2" --aprovadores "$d/aprovadores"; }

# Fixtures sintéticas
mkdir "$d/pacote" "$d/provas"
cp provas/validar_pacote_ambiental.py provas/publicar_pacote_ambiental.py "$d/provas/"
sed "s|\"provas/|\"$d/provas/|" exemplos/plano_publicacao_ambiental.json >"$d/plano.json"
printf 'estacao,valor\nsintetica,1\n' >"$d/pacote/dados.csv"
python3 -I - "$d/pacote" <<'PY'
import hashlib, json, pathlib, sys
pasta = pathlib.Path(sys.argv[1])
dados = (pasta / "dados.csv").read_bytes()
item = {"nome": "dados.csv", "sha256": hashlib.sha256(dados).hexdigest(), "bytes": len(dados)}
(pasta / "manifesto.json").write_text(json.dumps({"arquivos": [item]}))
PY
ssh-keygen -q -t ed25519 -N '' -C sintetica -f "$d/valida"
ssh-keygen -q -t ed25519 -N '' -C intrusa -f "$d/intrusa"
echo "teste namespaces=\"trilha-controle\" $(cat "$d/valida.pub")" >"$d/aprovadores"

echo "## positiva: chave e destino válidos"
destino="$d/staging"
confere "para antes do risco alto" 3 "$(executar positiva)"
confere "nada no destino antes da aprovação" nao "$([ -e "$destino" ] && echo sim || echo nao)"
confere "aprovação com chave autorizada" 0 "$(aprovar positiva valida)"
confere "publica em staging" 0 "$(executar positiva)"
confere "destino igual ao pacote" 0 "$(diff -r "$d/pacote" "$destino" >/dev/null; echo $?)"
confere "trilha íntegra" 0 "$(trilha verificar "$d/positiva.jsonl")"

echo "## negativa 1: chave fora da lista de aprovadores"
destino="$d/staging-chave"
confere "para antes do risco alto" 3 "$(executar chave)"
confere "aprovação recusada" 1 "$(aprovar chave intrusa)"
confere "continua esperando aprovação" 3 "$(executar chave)"
confere "destino não foi criado" nao "$([ -e "$destino" ] && echo sim || echo nao)"

echo "## negativa 2: destino que já contém dados"
destino="$d/staging-ocupado"
mkdir "$destino"
echo sentinela >"$destino/sentinela"
antes=$(cd "$destino" && ls -A && shasum -a 256 sentinela && stat -f %m . sentinela 2>/dev/null || stat -c %Y . sentinela)
confere "para antes do risco alto" 3 "$(executar destino)"
confere "aprovação com chave autorizada" 0 "$(aprovar destino valida)"
confere "publicação recusada" 1 "$(executar destino)"
depois=$(cd "$destino" && ls -A && shasum -a 256 sentinela && stat -f %m . sentinela 2>/dev/null || stat -c %Y . sentinela)
confere "destino intacto" "$antes" "$depois"
confere "trilha registra falha" falha "$(tail -1 "$d/destino.jsonl" | python3 -I -c 'import json,sys; print(json.load(sys.stdin)["tipo"])')"

echo "## teardown"
processos=$(ps -axww -o pid=,command=)
confere "processos com a pasta temporária na linha de comando" 0 "$(printf '%s\n' "$processos" | grep -c -- "$marca")"
limpar
confere "pasta temporária removida" nao "$([ -e "$d" ] && echo sim || echo nao)"
echo "erros=$erros"
exit $erros
```

O teardown é o `limpar`, chamado no fim e também pelo `trap` se o roteiro parar antes. Nenhum processo é encerrado pelo roteiro: ele só confere que não há nenhum.

### Resultado em 29/12/2026

Rodado sobre `5b6266486fc10458c0726af6ce90bb1daac7b698`, no macOS com Python 3.12: 17 conferências `ok`, `erros=0`, saída 0.

| Cenário | Resultado |
|---|---|
| Chave e destino válidos | Parou antes da aprovação, publicou em staging um destino igual ao pacote e a trilha conferiu |
| Chave fora da lista | Aprovação recusada (saída 1), etapa continuou esperando e o destino não foi criado |
| Destino com dados | Publicação recusada (saída 1), `falha` na trilha; conteúdo, resumo e hora de modificação do destino não mudaram |
| Teardown | Nenhum processo com a pasta temporária na linha de comando; pasta removida |

Limites: a prova não usa dados reais, não publica fora da máquina e não foi rodada em Linux.
