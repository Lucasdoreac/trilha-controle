"""Ataca a trilha-controle e confere cada resultado.

    python3 provas/ataques.py

Cria chaves SSH descartáveis numa pasta temporária.
"""
import os, sys, json, subprocess, tempfile, multiprocessing
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from trilha_controle.executor import executar_plano, aprovar_etapa, carregar_plano, EtapaFalhou
from trilha_controle.trilha import verificar_integridade, caminho_ancora, calcular_hash_evento, registrar_evento
from trilha_controle.aprovacao import AprovacaoInvalida

temporario = tempfile.TemporaryDirectory()
W = Path(temporario.name)
os.environ['TRILHA_CONTROLE_ESTADO'] = str(W / 'ancoras')


def chave(n):
    k = W / n
    subprocess.run(['ssh-keygen', '-q', '-t', 'ed25519', '-N', '', '-f', str(k)], check=True)
    return k


hako, intruso = chave('hako'), chave('intruso')
aut = W / 'aprovadores'
aut.write_text('Hako namespaces="trilha-controle" ' + (W / 'hako.pub').read_text())
n = [0]


def novo(et):
    n[0] += 1
    d = W / f'c{n[0]}'
    d.mkdir()
    p = d / 'plano.json'
    p.write_text(json.dumps({'etapas': et}))
    return p, d / 'trilha.jsonl'


def run(p, t):
    return executar_plano(p, t, aprovadores=aut)


R = []


def caso(nome, esperado, obtido):
    R.append((nome, esperado == obtido))
    print('ok    ' if esperado == obtido else 'FALHOU', nome, '->', obtido)


def forjar(t, ev):
    """Acrescenta um evento escrito à mão, refazendo hash e âncora como faria um invasor."""
    ls = [json.loads(l) for l in t.read_text().splitlines()]
    ev.update(seq=len(ls) + 1, hash_anterior=ls[-1]['hash_atual'])
    ev.pop('hash_atual', None)
    ev['hash_atual'] = calcular_hash_evento(ev)
    t.write_text(t.read_text() + json.dumps(ev, ensure_ascii=False) + '\n')
    caminho_ancora(t).write_text(json.dumps({'seq': ev['seq'], 'hash': ev['hash_atual']}))


def tentar(p, t):
    try:
        run(p, t)
    except Exception as e:
        print('       (recusou:', str(e)[:90] + ')')


alvo = W / 'alvo.txt'
E1 = [{'id': 'apagar', 'acao': 'apagar', 'risco': 'irreversivel', 'comando': ['touch', str(alvo)]}]

p, t = novo([{'id': 'a', 'acao': 'criar', 'risco': 'baixo', 'comando': ['touch', str(W / 'feito.txt')]}])
run(p, t)
caso('comando de risco baixo executa de verdade', True, (W / 'feito.txt').exists())

p, t = novo(E1)
r = run(p, t)
caso('etapa irreversível pausa sem executar', (['apagar'], False), (r['aguardando_aprovacao'], alvo.exists()))

et = carregar_plano(p)[0]
try:
    aprovar_etapa(t, et, 'Hako', intruso, aut)
    x = 'aceitou'
except AprovacaoInvalida:
    x = 'recusou'
caso('chave de intruso assinando como Hako', 'recusou', x)

ult = json.loads(t.read_text().splitlines()[-1])
forjar(t, {**ult, 'tipo': 'aprovado_humano', 'ator': 'Hako',
           'dados': {'assinatura': '-----BEGIN SSH SIGNATURE-----\nAAAA\n-----END SSH SIGNATURE-----\n'}})
tentar(p, t)
caso('aprovação forjada com hash e âncora refeitos não executa', False, alvo.exists())

p, t = novo(E1)
run(p, t)
aprovar_etapa(t, carregar_plano(p)[0], 'Hako', hako, aut)
outro = W / 'outro.txt'
p.write_text(json.dumps({'etapas': [{**E1[0], 'comando': ['touch', str(outro)]}]}))
tentar(p, t)
caso('aprovação de um comando não vale para outro', False, outro.exists())

p, t = novo(E1)
run(p, t)
aprovar_etapa(t, carregar_plano(p)[0], 'Hako', hako, aut)
r = run(p, t)
caso('aprovação assinada pelo Hako executa', (['apagar'], True), (r['executadas'], alvo.exists()))
alvo.unlink()

lin = json.loads([l for l in t.read_text().splitlines() if '"aprovado_humano"' in l][0])
p2, t2 = novo(E1)
run(p2, t2)
forjar(t2, lin)
tentar(p2, t2)
caso('aprovação copiada de outra trilha não executa', False, alvo.exists())

r = run(p, t)
caso('rodar de novo não repete a etapa', ['apagar'], r['idempotentes'])

orig = t.read_text()
ls = orig.splitlines()
t.write_text(ls[0] + '\n'); caso('cortar o fim é acusado', False, verificar_integridade(t)[0])
t.write_text(''); caso('apagar tudo é acusado', False, verificar_integridade(t)[0])
t.write_text(orig.replace('Hako', 'Outra')); caso('editar um evento é acusado', False, verificar_integridade(t)[0])
t.write_text(orig); caso('trilha intacta confere', True, verificar_integridade(t)[0])

p, t = novo([{'id': 'a', 'acao': 'acao_inexistente', 'risco': 'baixo'}])
try:
    run(p, t)
except EtapaFalhou:
    pass
caso('ação sem comando vira falha, não concluída', 'falha', json.loads(t.read_text().splitlines()[-1])['tipo'])

p, t = novo([{'id': 'a', 'acao': 'x', 'risco': 'baixo', 'comando': ['false']}])
try:
    run(p, t)
except EtapaFalhou:
    pass
caso('comando que sai com erro vira falha', 'falha', json.loads(t.read_text().splitlines()[-1])['tipo'])

p, t = novo([{'id': 'a', 'acao': 'x', 'risco': 'baixo', 'comando': ['true']}])
run(p, t)


def foto(t):
    return [f.read_bytes() for f in (t, caminho_ancora(t), caminho_ancora(t).with_suffix('.lock'))]


for situacao in ('sem pendência', 'com pendência'):
    p, t = novo([{'id': 'a', 'acao': 'x', 'risco': 'baixo', 'comando': ['true']}])
    run(p, t)
    efeito = p.parent / 'nao-deve-existir'
    plano_novo = json.loads(p.read_text())
    plano_novo['etapas'].append({'id': 'b', 'acao': 'y', 'risco': 'baixo', 'comando': ['touch', str(efeito)]})
    p.write_text(json.dumps(plano_novo))
    caminho_ancora(t).with_suffix('.lock').write_text('marca')
    if situacao == 'com pendência':
        ultimo = json.loads(t.read_text().splitlines()[-1])
        ancora = json.loads(caminho_ancora(t).read_text())
        caminho_ancora(t).write_text(json.dumps({**ancora, 'pendente': ultimo}))
        t.write_bytes(t.read_bytes()[:-1])
    antes = foto(t)
    executar_plano(p, t, aprovadores=aut, simular=True)
    caso(f'simulação {situacao} não altera trilha, âncora nem trava', True, foto(t) == antes)
    caso(f'simulação {situacao} não executa', False, efeito.exists())


def go(i):
    registrar_evento(t, etapa_id=str(i), chave_idempotencia=str(i), tipo='nota', risco='baixo', detalhe='')


if __name__ == '__main__':
    c = multiprocessing.get_context('fork')
    ps = [c.Process(target=go, args=(i,)) for i in range(8)]
    [z.start() for z in ps]
    [z.join() for z in ps]
    caso('8 gravações simultâneas mantêm a trilha íntegra', True, verificar_integridade(t)[0])
    print(f'\n{sum(o for _, o in R)} de {len(R)} corretos')
    sys.exit(0 if all(o for _, o in R) else 1)
