"""Testes da trilha-controle: cada um corresponde a uma afirmação da página."""

from __future__ import annotations

import json
import multiprocessing
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

from trilha_controle.cli import main
from trilha_controle.executor import EtapaFalhou, PlanoDivergente, calcular_metricas, executar_plano
from trilha_controle.trilha import HASH_GENESIS, TrilhaInvalida, calcular_hash_evento, registrar_evento, verificar_integridade


@pytest.fixture(autouse=True)
def estado(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TRILHA_CONTROLE_ESTADO", str(tmp_path / "estado"))


def anotar(tmp: Path, texto: str) -> list[str]:
    """Comando com efeito visível: acrescenta uma linha num arquivo."""
    return [sys.executable, "-c", f"open({str(tmp / 'efeito')!r},'a').write({texto!r}+'\\n')"]


def efeitos(tmp: Path) -> list[str]:
    arq = tmp / "efeito"
    return arq.read_text().split() if arq.exists() else []


def plano(tmp: Path, *etapas: dict) -> tuple[Path, Path]:
    p = tmp / "plano.json"
    p.write_text(json.dumps({"etapas": list(etapas)}))
    return p, tmp / "t" / "trilha.jsonl"


def dois(tmp: Path) -> tuple[Path, Path]:
    return plano(
        tmp,
        {"id": "ler", "acao": "ler", "risco": "baixo", "comando": anotar(tmp, "ler")},
        {"id": "apagar", "acao": "apagar", "risco": "irreversivel", "depende_de": ["ler"], "comando": anotar(tmp, "apagar")},
    )


def pessoa(tmp: Path, nome: str) -> Path:
    chave = tmp / f"chave-{nome}"
    subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C", nome, "-f", str(chave)], check=True)
    return chave


@pytest.fixture
def ana(tmp_path: Path) -> tuple[Path, Path]:
    chave = pessoa(tmp_path, "ana")
    aprovadores = tmp_path / "aprovadores"
    aprovadores.write_text("ana " + chave.with_suffix(".pub").read_text())
    return chave, aprovadores


def aprovar(p: Path, t: Path, chave: Path, aprovadores: Path, por: str = "ana", etapa: str = "apagar", decisao: str | None = None) -> int:
    args = ["aprovar", str(p), "--trilha", str(t), "--etapa", etapa, "--por", por, "--chave", str(chave), "--aprovadores", str(aprovadores)]
    if decisao:
        args.extend(["--decisao", decisao])
    return main(args)


def test_executa_de_verdade_para_no_risco_e_nao_repete(tmp_path: Path, ana: tuple[Path, Path]) -> None:
    p, t = dois(tmp_path)
    assert main(["executar", str(p), "--trilha", str(t)]) == 3
    assert efeitos(tmp_path) == ["ler"]
    assert aprovar(p, t, *ana) == 0
    for _ in range(2):
        assert main(["executar", str(p), "--trilha", str(t), "--aprovadores", str(ana[1])]) == 0
    assert efeitos(tmp_path) == ["ler", "apagar"]
    assert verificar_integridade(t)[0]
    assert calcular_metricas(t)["concluidas"] == 2


def test_acao_sem_executor_falha_em_vez_de_fingir(tmp_path: Path) -> None:
    p, t = plano(tmp_path, {"id": "a", "acao": "nao_existe", "risco": "baixo"})
    assert main(["executar", str(p), "--trilha", str(t)]) == 1
    assert calcular_metricas(t)["concluidas"] == 0
    assert calcular_metricas(t)["falhas"] == 1


def test_comando_com_erro_vira_falha_e_pode_tentar_de_novo(tmp_path: Path) -> None:
    marca = tmp_path / "ok"
    p, t = plano(tmp_path, {"id": "a", "acao": "x", "risco": "baixo", "comando": ["test", "-e", str(marca)]})
    assert main(["executar", str(p), "--trilha", str(t)]) == 1
    marca.touch()
    assert main(["executar", str(p), "--trilha", str(t)]) == 0


def test_limite_de_tempo(tmp_path: Path) -> None:
    p, t = plano(tmp_path, {"id": "a", "acao": "x", "risco": "baixo", "comando": ["sleep", "5"], "limite_s": 0.1})
    with pytest.raises(EtapaFalhou, match="limite"):
        executar_plano(p, t)


def test_estouro_de_tempo_encerra_processos_descendentes(tmp_path: Path) -> None:
    marcador = tmp_path / "descendente-vivo"
    codigo_filho = f"import time; time.sleep(.5); open({str(marcador)!r}, 'w').write('vivo')"
    codigo_pai = f"import subprocess,sys,time; subprocess.Popen([sys.executable,'-c',{codigo_filho!r}]); time.sleep(10)"
    p, t = plano(tmp_path, {"id": "a", "acao": "x", "risco": "baixo", "comando": [sys.executable, "-c", codigo_pai], "limite_s": 0.1})
    with pytest.raises(EtapaFalhou, match="incerta"):
        executar_plano(p, t)
    import time as modulo_tempo
    modulo_tempo.sleep(0.7)
    assert not marcador.exists()


def test_efeito_existente_e_reconciliado_sem_repetir(tmp_path: Path) -> None:
    p, t = plano(tmp_path, {
        "id": "publicar", "acao": "publicar", "risco": "baixo", "chave_idempotencia": "item-42",
        "comando": anotar(tmp_path, "duplicado"),
        "conferir": [sys.executable, "-c", f"import json,pathlib; print(json.dumps({{'estado': 'presente' if pathlib.Path({str(tmp_path / 'efeito')!r}).exists() else 'ausente'}}))"],
    })

    def efeito_e_queda(_: object) -> str:
        anotar(tmp_path, "feito")
        subprocess.run(anotar(tmp_path, "feito"), check=True)
        raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        executar_plano(p, t, manipuladores={"publicar": efeito_e_queda})
    resultado = executar_plano(p, t)
    assert resultado["reconciliadas"] == ["publicar"]
    assert efeitos(tmp_path) == ["feito"]
    assert any(json.loads(linha)["tipo"] == "conferencia" and json.loads(linha)["dados"]["estado"] == "presente" for linha in t.read_text().splitlines())


def test_conferencia_incerta_exige_decisao_assinada(tmp_path: Path, ana: tuple[Path, Path]) -> None:
    p, t = plano(tmp_path, {
        "id": "publicar", "acao": "publicar", "risco": "baixo", "chave_idempotencia": "item-43",
        "comando": anotar(tmp_path, "feito"),
        "conferir": [sys.executable, "-c", "print('resposta inválida')"],
    })

    def interromper(_: object) -> str:
        raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        executar_plano(p, t, manipuladores={"publicar": interromper})
    assert executar_plano(p, t)["aguardando_aprovacao"] == ["publicar"]
    assert aprovar(p, t, *ana, etapa="publicar") == 1
    assert aprovar(p, t, *ana, etapa="publicar", decisao="reconhecer_como_feito") == 0
    resultado = executar_plano(p, t, aprovadores=ana[1])
    assert resultado["reconciliadas"] == ["publicar"]
    assert efeitos(tmp_path) == []


def test_conferencia_ausente_so_reexecuta_com_decisao_assinada(tmp_path: Path, ana: tuple[Path, Path]) -> None:
    p, t = plano(tmp_path, {
        "id": "publicar", "acao": "publicar", "risco": "baixo", "chave_idempotencia": "item-44",
        "comando": anotar(tmp_path, "feito"),
        "conferir": [sys.executable, "-c", "import json; print(json.dumps({'estado':'ausente'}))"],
    })

    def interromper(_: object) -> str:
        raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        executar_plano(p, t, manipuladores={"publicar": interromper})
    assert executar_plano(p, t)["aguardando_aprovacao"] == ["publicar"]
    assert aprovar(p, t, *ana, etapa="publicar", decisao="executar_novamente") == 0
    assert executar_plano(p, t, aprovadores=ana[1])["executadas"] == ["publicar"]
    assert efeitos(tmp_path) == ["feito"]


def test_chave_idempotente_e_estavel_entre_tentativas(tmp_path: Path) -> None:
    alvo = tmp_path / "chaves"
    primeira = f"import os,pathlib,sys; pathlib.Path({str(alvo)!r}).open('a').write(os.environ['TRILHA_CHAVE']+'\\n'); sys.exit(1)"
    segunda = f"import os,pathlib; pathlib.Path({str(alvo)!r}).open('a').write(os.environ['TRILHA_CHAVE']+'\\n')"
    p, t = plano(tmp_path, {"id": "a", "acao": "x", "risco": "baixo", "chave_idempotencia": "destino-45", "comando": [sys.executable, "-c", primeira]})
    with pytest.raises(EtapaFalhou):
        executar_plano(p, t)
    dados = json.loads(p.read_text())
    dados["etapas"][0]["comando"] = [sys.executable, "-c", segunda]
    p.write_text(json.dumps(dados))
    assert executar_plano(p, t)["executadas"] == ["a"]
    assert len(set(alvo.read_text().splitlines())) == 1


def test_estranho_nao_aprova_em_nome_de_ninguem(tmp_path: Path, ana: tuple[Path, Path]) -> None:
    p, t = dois(tmp_path)
    executar_plano(p, t)
    assert aprovar(p, t, pessoa(tmp_path, "intruso"), ana[1]) == 1
    registrar_evento(t, etapa_id="apagar", chave_idempotencia="apagar", tipo="aprovado_humano", risco="irreversivel", detalhe="", ator="ana")
    assert executar_plano(p, t, aprovadores=ana[1])["aguardando_aprovacao"] == ["apagar"]


def test_sem_lista_de_aprovadores_nada_arriscado_roda(tmp_path: Path, ana: tuple[Path, Path]) -> None:
    p, t = dois(tmp_path)
    executar_plano(p, t)
    aprovar(p, t, *ana)
    assert executar_plano(p, t)["aguardando_aprovacao"] == ["apagar"]


@pytest.mark.parametrize("mudanca", [{"parametros": {"alvo": "tudo"}}, {"comando": ["rm"]}, {"risco": "alto"}])
def test_plano_trocado_depois_do_sim_perde_a_aprovacao(tmp_path: Path, ana: tuple[Path, Path], mudanca: dict) -> None:
    p, t = dois(tmp_path)
    executar_plano(p, t)
    aprovar(p, t, *ana)
    dados = json.loads(p.read_text())
    dados["etapas"][1].update(mudanca)
    p.write_text(json.dumps(dados))
    assert executar_plano(p, t, aprovadores=ana[1])["aguardando_aprovacao"] == ["apagar"]


def test_aprovacao_de_outra_trilha_nao_vale(tmp_path: Path, ana: tuple[Path, Path]) -> None:
    p, t = dois(tmp_path)
    executar_plano(p, t)
    aprovar(p, t, *ana)
    assinatura = json.loads(t.read_text().splitlines()[-1])["dados"]
    outra = tmp_path / "outra.jsonl"
    executar_plano(p, outra)
    registrar_evento(outra, etapa_id="apagar", chave_idempotencia="apagar", tipo="aprovado_humano", risco="irreversivel", detalhe="", ator="ana", dados=assinatura)
    assert executar_plano(p, outra, aprovadores=ana[1])["aguardando_aprovacao"] == ["apagar"]


def test_troca_de_arquivo_de_entrada_invalida_aprovacao(tmp_path: Path, ana: tuple[Path, Path]) -> None:
    entrada = tmp_path / "pacote.bin"
    entrada.write_text("versao aprovada", encoding="utf-8")
    p, t = plano(
        tmp_path,
        {"id": "ler", "acao": "ler", "risco": "baixo", "comando": anotar(tmp_path, "ler")},
        {"id": "apagar", "acao": "apagar", "risco": "irreversivel", "depende_de": ["ler"], "entradas": [str(entrada)], "comando": anotar(tmp_path, "apagar")},
    )
    executar_plano(p, t)
    assert aprovar(p, t, *ana) == 0
    entrada.write_text("versao trocada", encoding="utf-8")
    assert executar_plano(p, t, aprovadores=ana[1])["aguardando_aprovacao"] == ["apagar"]
    assert "apagar" not in efeitos(tmp_path)


def test_troca_de_ambiente_invalida_aprovacao(tmp_path: Path, ana: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TRILHA_DESTINO", "destino-aprovado")
    codigo = f"import os; open({str(tmp_path / 'destino')!r}, 'w').write(os.environ['TRILHA_DESTINO'])"
    p, t = plano(
        tmp_path,
        {"id": "ler", "acao": "ler", "risco": "baixo", "comando": anotar(tmp_path, "ler")},
        {"id": "apagar", "acao": "publicar", "risco": "irreversivel", "depende_de": ["ler"], "ambiente": ["TRILHA_DESTINO"], "comando": [sys.executable, "-c", codigo]},
    )
    executar_plano(p, t)
    assert aprovar(p, t, *ana) == 0
    monkeypatch.setenv("TRILHA_DESTINO", "destino-trocado")
    assert executar_plano(p, t, aprovadores=ana[1])["aguardando_aprovacao"] == ["apagar"]
    assert not (tmp_path / "destino").exists()


def test_valor_de_segredo_nao_entra_no_resumo_da_aprovacao(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from trilha_controle.aprovacao import resumo_etapa
    from trilha_controle.modelos import EtapaPlano, NivelRisco

    etapa = EtapaPlano(id="publicar", acao="publicar", risco=NivelRisco.ALTO, chave_idempotencia="publicar-v1", segredos=["TOKEN_PUBLICACAO"])
    monkeypatch.setenv("TOKEN_PUBLICACAO", "segredo-um")
    primeiro = resumo_etapa(etapa, tmp_path)
    monkeypatch.setenv("TOKEN_PUBLICACAO", "segredo-dois")
    segundo = resumo_etapa(etapa, tmp_path)
    assert primeiro == segundo


@pytest.mark.parametrize("queda", ["apos_ancora", "apos_linha"])
def test_recupera_gravacao_interrompida_da_trilha(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, queda: str) -> None:
    import trilha_controle.trilha as modulo_trilha

    trilha = tmp_path / "eventos.jsonl"
    modulo_trilha.registrar_evento(trilha, etapa_id="a", chave_idempotencia="a", tipo="nota", risco="baixo", detalhe="inicial")
    gravar_original = modulo_trilha._gravar_ancora
    chamadas = 0

    def interromper(caminho: Path, seq: int, resumo: str, pendente: dict | None = None) -> None:
        nonlocal chamadas
        chamadas += 1
        if queda == "apos_ancora" and chamadas == 1:
            gravar_original(caminho, seq, resumo, pendente)
            raise RuntimeError("queda simulada")
        if queda == "apos_linha" and chamadas == 2:
            raise RuntimeError("queda simulada")
        gravar_original(caminho, seq, resumo, pendente)

    monkeypatch.setattr(modulo_trilha, "_gravar_ancora", interromper)
    with pytest.raises(RuntimeError, match="queda simulada"):
        modulo_trilha.registrar_evento(trilha, etapa_id="b", chave_idempotencia="b", tipo="nota", risco="baixo", detalhe="pendente")
    monkeypatch.setattr(modulo_trilha, "_gravar_ancora", gravar_original)
    eventos = modulo_trilha.ler_eventos(trilha)
    assert [evento.detalhe for evento in eventos].count("pendente") == 1
    assert verificar_integridade(trilha)[0]


def test_verificar_recusa_conclusao_sem_inicio(tmp_path: Path) -> None:
    trilha = tmp_path / "eventos.jsonl"
    registrar_evento(trilha, etapa_id="publicar", chave_idempotencia="publicar-v1", tipo="concluida", risco="alto", detalhe="falso positivo")
    ok, motivo = verificar_integridade(trilha)
    assert not ok
    assert "sem início" in motivo


def test_aprovacao_nao_pode_anteceder_dependencia_concluida(tmp_path: Path, ana: tuple[Path, Path]) -> None:
    p, t = plano(
        tmp_path,
        {"id": "ler", "acao": "ler", "risco": "baixo", "comando": ["false"]},
        {"id": "apagar", "acao": "apagar", "risco": "irreversivel", "depende_de": ["ler"], "comando": anotar(tmp_path, "apagar")},
    )
    with pytest.raises(EtapaFalhou):
        executar_plano(p, t)
    assert aprovar(p, t, *ana) == 1
    assert "apagar" not in efeitos(tmp_path)


def test_erro_de_funcao_nao_vaza_mensagem_secreta(tmp_path: Path) -> None:
    marcador = "VALOR-SENSIVEL-NAO-REGISTRAR-8391"
    p, t = plano(tmp_path, {"id": "a", "acao": "x", "risco": "baixo"})

    def falhar(_: object) -> str:
        raise RuntimeError(marcador)

    with pytest.raises(EtapaFalhou) as erro:
        executar_plano(p, t, manipuladores={"x": falhar})
    assert marcador not in str(erro.value)
    assert marcador not in t.read_text(encoding="utf-8")


def test_entrada_relativa_e_a_que_o_comando_usa(tmp_path: Path, ana: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch) -> None:
    pasta = tmp_path / "planos"
    pasta.mkdir()
    script = tmp_path / "publicar.py"
    script.write_text(f"open({str(tmp_path / 'efeito')!r}, 'a').write('aprovado')")
    monkeypatch.chdir(tmp_path)
    p, t = plano(pasta, {"id": "apagar", "acao": "publicar", "risco": "alto", "entradas": ["publicar.py"], "comando": [sys.executable, "publicar.py"]})
    executar_plano(p, t)
    assert aprovar(p, t, *ana) == 0
    script.write_text(f"open({str(tmp_path / 'efeito')!r}, 'a').write('trocado')")
    assert executar_plano(p, t, aprovadores=ana[1])["aguardando_aprovacao"] == ["apagar"]
    assert efeitos(tmp_path) == []


def test_atalho_trocado_dentro_da_entrada_perde_a_aprovacao(tmp_path: Path, ana: tuple[Path, Path]) -> None:
    pacote = tmp_path / "pacote"
    pacote.mkdir()
    for nome in ("bom", "ruim"):
        (tmp_path / nome).write_text(nome)
    (pacote / "dado").symlink_to(tmp_path / "bom")
    p, t = plano(tmp_path, {"id": "apagar", "acao": "publicar", "risco": "alto", "entradas": [str(pacote)], "comando": anotar(tmp_path, "feito")})
    executar_plano(p, t)
    assert aprovar(p, t, *ana) == 0
    (pacote / "dado").unlink()
    (pacote / "dado").symlink_to(tmp_path / "ruim")
    assert executar_plano(p, t, aprovadores=ana[1])["aguardando_aprovacao"] == ["apagar"]


def test_nao_se_aprova_entrada_ausente(tmp_path: Path, ana: tuple[Path, Path]) -> None:
    p, t = plano(tmp_path, {"id": "apagar", "acao": "publicar", "risco": "alto", "entradas": [str(tmp_path / "nada")], "comando": anotar(tmp_path, "feito")})
    executar_plano(p, t)
    assert aprovar(p, t, *ana) == 1


def test_quem_assina_ve_parametros_e_valor_do_ambiente(tmp_path: Path, ana: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.setenv("TRILHA_DESTINO", "destino-visivel")
    monkeypatch.setenv("TRILHA_TOKEN", "valor-oculto")
    p, t = plano(tmp_path, {"id": "apagar", "acao": "publicar", "risco": "alto", "parametros": {"alvo": "alvo-visivel"},
                            "ambiente": ["TRILHA_DESTINO"], "segredos": ["TRILHA_TOKEN"], "comando": anotar(tmp_path, "feito")})
    executar_plano(p, t)
    assert aprovar(p, t, *ana) == 0
    tela = capsys.readouterr().out
    assert "destino-visivel" in tela and "alvo-visivel" in tela and "TRILHA_TOKEN" in tela
    assert "valor-oculto" not in tela


def test_etapa_trocada_depois_da_queda_nao_e_reconciliada(tmp_path: Path, ana: tuple[Path, Path]) -> None:
    etapa = {"id": "apagar", "acao": "publicar", "risco": "baixo", "parametros": {"versao": 1}, "comando": anotar(tmp_path, "v2"),
             "conferir": [sys.executable, "-c", "print('{\"estado\":\"presente\"}')"]}
    p, t = plano(tmp_path, etapa)

    def queda(_: object) -> str:
        raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        executar_plano(p, t, manipuladores={"publicar": queda})
    plano(tmp_path, {**etapa, "parametros": {"versao": 2}})
    resultado = executar_plano(p, t)
    assert resultado["reconciliadas"] == [] and resultado["aguardando_aprovacao"] == ["apagar"]
    assert aprovar(p, t, *ana, decisao="reconhecer_como_feito") == 1
    assert aprovar(p, t, *ana, decisao="executar_novamente") == 0
    assert executar_plano(p, t, aprovadores=ana[1])["executadas"] == ["apagar"]
    assert efeitos(tmp_path) == ["v2"]


def test_etapa_concluida_que_muda_e_recusada(tmp_path: Path) -> None:
    p, t = plano(tmp_path, {"id": "a", "acao": "x", "risco": "baixo", "comando": ["true"]})
    executar_plano(p, t)
    plano(tmp_path, {"id": "a", "acao": "x", "risco": "baixo", "comando": ["echo", "outra"]})
    with pytest.raises(PlanoDivergente):
        executar_plano(p, t)


def test_etapa_interrompida_no_meio_espera_pessoa(tmp_path: Path, ana: tuple[Path, Path]) -> None:
    p, t = plano(tmp_path, {"id": "apagar", "acao": "cobrar", "risco": "baixo", "comando": ["true"]})

    def queda(_: object) -> str:
        raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        executar_plano(p, t, manipuladores={"cobrar": queda})
    assert executar_plano(p, t)["aguardando_aprovacao"] == ["apagar"]
    assert aprovar(p, t, *ana) == 1
    assert aprovar(p, t, *ana, decisao="executar_novamente") == 0
    assert executar_plano(p, t, aprovadores=ana[1])["executadas"] == ["apagar"]


def _reescrever(t: Path) -> None:
    anterior, novas = HASH_GENESIS, []
    for linha in t.read_text().splitlines():
        d = json.loads(linha)
        d.pop("hash_atual")
        d.update(ator="intruso", hash_anterior=anterior)
        anterior = d["hash_atual"] = calcular_hash_evento(d)
        novas.append(json.dumps(d))
    t.write_text("\n".join(novas) + "\n")


def _acrescentar(t: Path) -> None:
    d = json.loads(t.read_text().splitlines()[-1])
    d.update(seq=d["seq"] + 1, tipo="aprovado_humano", hash_anterior=d.pop("hash_atual"))
    d["hash_atual"] = calcular_hash_evento(d)
    with t.open("a") as arq:
        arq.write(json.dumps(d) + "\n")


ATAQUES = {
    "editar": lambda t: t.write_text(t.read_text().replace('"executor"', '"intruso"', 1)),
    "cortar": lambda t: t.write_text("\n".join(t.read_text().splitlines()[:-1]) + "\n"),
    "esvaziar": lambda t: t.write_text(""),
    "apagar": lambda t: t.unlink(),
    "reescrever": _reescrever,
    "acrescentar": _acrescentar,
}


@pytest.mark.parametrize("ataque", ATAQUES)
def test_acusa_adulteracao_e_se_recusa_a_executar(tmp_path: Path, ataque: str) -> None:
    p, t = dois(tmp_path)
    executar_plano(p, t)
    assert verificar_integridade(t)[0]
    ATAQUES[ataque](t)
    assert main(["verificar", str(t)]) == 2
    with pytest.raises(TrilhaInvalida):
        executar_plano(p, t)
    assert efeitos(tmp_path) == ["ler"]


def _gravar(t: Path, i: int) -> None:
    registrar_evento(t, etapa_id=str(i), chave_idempotencia=str(i), tipo="nota", risco="baixo", detalhe="")


def _executar(p: Path, t: Path) -> None:
    executar_plano(p, t)


def test_gravacoes_e_execucoes_simultaneas(tmp_path: Path) -> None:
    p, t = plano(tmp_path, {"id": "a", "acao": "x", "risco": "baixo", "comando": anotar(tmp_path, "uma")})
    ctx = multiprocessing.get_context("fork")
    procs = [ctx.Process(target=_gravar, args=(t, i)) for i in range(8)] + [ctx.Process(target=_executar, args=(p, t)) for _ in range(4)]
    for x in procs:
        x.start()
    for x in procs:
        x.join()
    assert all(x.exitcode == 0 for x in procs)
    assert verificar_integridade(t)[0]
    assert efeitos(tmp_path) == ["uma"]


def test_simulacao_nao_grava_nem_executa(tmp_path: Path) -> None:
    p, t = dois(tmp_path)
    assert main(["executar", str(p), "--trilha", str(t), "--simular"]) == 3
    assert not t.exists()
    assert efeitos(tmp_path) == []


def test_plano_com_chave_repetida_e_recusado(tmp_path: Path) -> None:
    p, t = plano(tmp_path, {"id": "a", "acao": "x", "risco": "baixo"}, {"id": "a", "acao": "y", "risco": "baixo"})
    assert main(["executar", str(p), "--trilha", str(t)]) == 1


def retrato(raiz: Path) -> dict[str, tuple[bytes, int]]:
    """Todo arquivo e pasta sob a raiz: bytes e hora de modificação."""
    return {
        str(p.relative_to(raiz)): (p.read_bytes() if p.is_file() else b"", p.stat().st_mtime_ns)
        for p in sorted(raiz.rglob("*"))
    }


def nota(trilha: Path, chave: str, detalhe: str = "inicial") -> None:
    registrar_evento(trilha, etapa_id=chave, chave_idempotencia=chave, tipo="nota", risco="baixo", detalhe=detalhe)


def deixar_pendente(trilha: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[bytes, bytes]:
    """Simula queda antes de confirmar a âncora; devolve (linhas já confirmadas, linha pendente com LF)."""
    import trilha_controle.trilha as modulo

    nota(trilha, "a")
    antes = trilha.read_bytes()
    original = modulo._gravar_ancora

    def cair_na_confirmacao(caminho: Path, seq: int, resumo: str, pendente: dict | None = None) -> None:
        if pendente is None:
            raise RuntimeError("queda simulada")
        original(caminho, seq, resumo, pendente)

    with monkeypatch.context() as m:
        m.setattr(modulo, "_gravar_ancora", cair_na_confirmacao)
        with pytest.raises(RuntimeError, match="queda simulada"):
            nota(trilha, "b", "ação pendente")
    return antes, trilha.read_bytes()[len(antes):]


def pendencia_na_ancora(trilha: Path) -> bool:
    from trilha_controle.trilha import caminho_ancora

    return "pendente" in json.loads(caminho_ancora(trilha).read_text())


CORTES = {
    "nada": lambda linha: 0,
    "um_byte": lambda linha: 1,
    "no_meio_de_um_acento": lambda linha: linha.index("ç".encode()) + 1,
    "json_completo_sem_lf": lambda linha: len(linha) - 1,
    "linha_inteira": len,
}


@pytest.mark.parametrize("corte", CORTES)
def test_simulacao_nao_escreve_e_indica_a_pendencia(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, corte: str) -> None:
    from trilha_controle.trilha import caminho_ancora

    p, t = plano(tmp_path, {"id": "ler", "acao": "ler", "risco": "baixo", "comando": anotar(tmp_path, "ler")})
    antes, linha = deixar_pendente(t, monkeypatch)
    t.write_bytes(antes + linha[:CORTES[corte](linha)])
    caminho_ancora(t).with_suffix(".lock").write_text("marca")
    inicial = retrato(tmp_path)
    resumo = executar_plano(p, t, simular=True)
    assert retrato(tmp_path) == inicial
    assert resumo["simuladas"] == ["ler"]
    assert len(resumo["pendencias"]) == 1


def test_simulacao_sem_trilha_nao_cria_pasta_trava_nem_arquivo(tmp_path: Path) -> None:
    p, t = plano(tmp_path, {"id": "ler", "acao": "ler", "risco": "baixo", "comando": anotar(tmp_path, "ler")})
    inicial = retrato(tmp_path)
    assert main(["executar", str(p), "--trilha", str(t), "--simular"]) == 0
    assert retrato(tmp_path) == inicial


@pytest.mark.parametrize("corte", CORTES)
def test_recupera_cauda_compativel_e_termina_a_linha(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, corte: str) -> None:
    t = tmp_path / "eventos.jsonl"
    antes, linha = deixar_pendente(t, monkeypatch)
    t.write_bytes(antes + linha[:CORTES[corte](linha)])
    assert verificar_integridade(t)[0]
    assert t.read_bytes() == antes + linha
    assert not pendencia_na_ancora(t)
    nota(t, "c", "depois")
    ok, motivo = verificar_integridade(t)
    assert ok, motivo
    assert t.read_bytes().startswith(antes + linha)


@pytest.mark.parametrize("estrago", ["cauda_estranha", "json_alterado_sem_lf", "sobra_depois_da_linha", "anterior_sem_lf"])
def test_cauda_incompativel_falha_sem_escrever(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, estrago: str) -> None:
    t = tmp_path / "eventos.jsonl"
    antes, linha = deixar_pendente(t, monkeypatch)
    t.write_bytes({
        "cauda_estranha": antes + b'{"seq": 99',
        "json_alterado_sem_lf": antes + linha[:-1].replace(b"pendente", b"pendentX"),
        "sobra_depois_da_linha": antes + linha + b"{",
        "anterior_sem_lf": antes[:-1],
    }[estrago])
    inicial = retrato(tmp_path)
    assert not verificar_integridade(t)[0]
    with pytest.raises(TrilhaInvalida):
        nota(t, "c")
    atual = retrato(tmp_path)
    assert {k: v[0] for k, v in atual.items()} == {k: v[0] for k, v in inicial.items()}
    assert pendencia_na_ancora(t)


def test_sem_pendencia_linha_sem_lf_e_recusada(tmp_path: Path) -> None:
    t = tmp_path / "eventos.jsonl"
    nota(t, "a")
    t.write_bytes(t.read_bytes()[:-1])
    dados = t.read_bytes()
    with pytest.raises(TrilhaInvalida):
        nota(t, "b")
    assert t.read_bytes() == dados


@pytest.mark.parametrize("falha", ["ao_sincronizar", "ao_confirmar"])
def test_queda_durante_a_recuperacao_mantem_a_pendencia(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, falha: str) -> None:
    import trilha_controle.trilha as modulo

    t = tmp_path / "eventos.jsonl"
    antes, linha = deixar_pendente(t, monkeypatch)
    t.write_bytes(antes + linha[:-1])

    def cair(*_: object) -> None:
        raise OSError("queda simulada")

    with monkeypatch.context() as m:
        if falha == "ao_sincronizar":
            m.setattr(modulo.os, "fsync", cair)
        else:
            m.setattr(modulo, "_gravar_ancora", cair)
        with pytest.raises(OSError):
            modulo.ler_eventos(t)
    assert pendencia_na_ancora(t)
    assert verificar_integridade(t)[0]
    assert t.read_bytes() == antes + linha


@pytest.mark.parametrize("compativel", [True, False])
def test_queda_ao_gravar_a_conclusao_nao_repete_o_efeito(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, compativel: bool) -> None:
    import trilha_controle.trilha as modulo

    p, t = plano(tmp_path, {"id": "agir", "acao": "agir", "risco": "baixo", "comando": anotar(tmp_path, "agir")})
    original = modulo._gravar_ancora
    queda = {}

    def cair_ao_confirmar_conclusao(caminho: Path, seq: int, resumo: str, pendente: dict | None = None) -> None:
        if pendente is None and queda:
            raise RuntimeError("queda simulada")
        if pendente is not None and pendente["tipo"] == "concluida":
            queda["sim"] = True
        original(caminho, seq, resumo, pendente)

    with monkeypatch.context() as m:
        m.setattr(modulo, "_gravar_ancora", cair_ao_confirmar_conclusao)
        with pytest.raises(RuntimeError, match="queda simulada"):
            executar_plano(p, t)
    cortado = t.read_bytes()[:-20]
    t.write_bytes(cortado if compativel else cortado + b"X")
    if compativel:
        assert executar_plano(p, t)["idempotentes"] == ["agir"]
    else:
        with pytest.raises(TrilhaInvalida):
            executar_plano(p, t)
    assert efeitos(tmp_path) == ["agir"]


@pytest.mark.parametrize("simular", [True, False])
def test_conclusao_forjada_pendente_e_recusada_sem_escrever(tmp_path: Path, simular: bool) -> None:
    from trilha_controle.trilha import caminho_ancora

    p, t = plano(tmp_path, {"id": "agir", "acao": "agir", "risco": "baixo", "comando": anotar(tmp_path, "agir")})
    nota(t, "a")
    ultimo = json.loads(t.read_text().splitlines()[-1])
    forjado = {**ultimo, "seq": ultimo["seq"] + 1, "tipo": "concluida", "chave_idempotencia": "agir",
               "hash_anterior": ultimo["hash_atual"]}
    del forjado["hash_atual"]
    forjado["hash_atual"] = calcular_hash_evento(forjado)
    caminho_ancora(t).write_text(json.dumps(
        {"trilha": str(t.resolve()), "seq": forjado["seq"], "hash": forjado["hash_atual"], "pendente": forjado}))
    dados, ancora = t.read_bytes(), caminho_ancora(t).read_bytes()
    with pytest.raises(TrilhaInvalida, match="sem início"):
        executar_plano(p, t, simular=simular)
    assert (t.read_bytes(), caminho_ancora(t).read_bytes()) == (dados, ancora)
    assert efeitos(tmp_path) == []


LEGADO = Path(__file__).parent / "dados" / "legado"


def trilha_legada(tmp: Path, *linhas_extras: dict) -> Path:
    """Copia a trilha gravada pelo código de a563270 (sem campo de formato) e refaz a âncora dela."""
    from trilha_controle.trilha import caminho_ancora

    t = tmp / "legada.jsonl"
    eventos = [json.loads(linha) for linha in (LEGADO / "trilha.jsonl").read_text().splitlines()]
    for extra in linhas_extras:
        novo = {**eventos[-1], **extra, "seq": len(eventos) + 1, "hash_anterior": eventos[-1]["hash_atual"]}
        del novo["hash_atual"]
        eventos.append({**novo, "hash_atual": calcular_hash_evento(novo)})
    t.write_text("".join(json.dumps(e, ensure_ascii=False) + "\n" for e in eventos))
    ancora = caminho_ancora(t)
    ancora.parent.mkdir(parents=True, exist_ok=True)
    ancora.write_text(json.dumps({"trilha": str(t.resolve()), "seq": len(eventos), "hash": eventos[-1]["hash_atual"]}))
    return t


def test_le_trilha_legada_sem_migrar_e_respeita_a_aprovacao_antiga(tmp_path: Path) -> None:
    from trilha_controle.trilha import ler_eventos

    t = trilha_legada(tmp_path)
    original = t.read_bytes()
    assert "formato" not in ler_eventos(t)[0].dados
    assert t.read_bytes() == original
    resumo = executar_plano(LEGADO / "plano.json", t, aprovadores=LEGADO / "aprovadores")
    assert (resumo["idempotentes"], resumo["executadas"]) == (["a"], ["b"])
    assert t.read_bytes().startswith(original)
    assert "formato" not in ler_eventos(t)[0].dados


def test_trilha_nova_registra_o_formato(tmp_path: Path) -> None:
    t = tmp_path / "eventos.jsonl"
    nota(t, "a")
    assert json.loads(t.read_text().splitlines()[0])["dados"]["formato"] == 2


@pytest.mark.parametrize("formato", [3, "2", True, None])
def test_formato_desconhecido_e_recusado_sem_escrever(tmp_path: Path, formato: object) -> None:
    from trilha_controle.trilha import caminho_ancora

    t = tmp_path / "eventos.jsonl"
    nota(t, "a")
    evento = json.loads(t.read_text().splitlines()[0])
    evento["dados"]["formato"] = formato
    del evento["hash_atual"]
    evento["hash_atual"] = calcular_hash_evento(evento)
    t.write_text(json.dumps(evento) + "\n")
    caminho_ancora(t).write_text(json.dumps({"seq": 1, "hash": evento["hash_atual"]}))
    original = t.read_bytes()
    ok, motivo = verificar_integridade(t)
    assert not ok and "não suportado" in motivo
    assert t.read_bytes() == original


def test_conclusao_sem_inicio_em_trilha_legada_e_recusada_com_o_motivo(tmp_path: Path) -> None:
    t = trilha_legada(tmp_path, {"tipo": "concluida", "chave_idempotencia": "sem-inicio", "etapa_id": "z", "dados": {}})
    original = t.read_bytes()
    ok, motivo = verificar_integridade(t)
    assert not ok
    assert "'concluida' sem 'iniciada'" in motivo
    assert t.read_bytes() == original


# Processo sintético: grava o próprio PID e expira sozinho, mesmo se o teardown falhar.
SINTETICO = """
import os, signal, subprocess, sys, time
pasta, papel = sys.argv[1], sys.argv[2]
if papel.startswith("teimoso"):
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
open(os.path.join(pasta, papel + ".pid"), "w").write(str(os.getpid()))
if papel.startswith(("escapa", "deixa")):
    fora = papel.startswith("escapa")
    silencio = {} if fora else {"stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL}
    filho = "neto" if fora else "teimoso"
    subprocess.Popen([sys.executable, __file__, pasta, filho], start_new_session=fora, **silencio)
    while not os.path.exists(os.path.join(pasta, filho + ".pid")):
        time.sleep(0.01)
    open(os.path.join(pasta, "efeito"), "a").write("efeito\\n")
    if papel.endswith("sai0"):
        sys.exit(0)
    if papel.endswith("sai1"):
        sys.exit(1)
time.sleep(20)
"""


def procurar(script: str) -> list[int]:
    """PIDs vivos cuja linha de comando contém o caminho único do script deste teste."""
    tabela = subprocess.run(["ps", "-axww", "-o", "pid=,stat=,command="], capture_output=True, text=True, check=True)
    campos = (linha.split(None, 2) for linha in tabela.stdout.splitlines())
    return [int(c[0]) for c in campos if len(c) == 3 and not c[1].startswith("Z") and script in c[2]]


@pytest.fixture
def sintetico(tmp_path: Path):
    script = tmp_path / "sintetico.py"
    script.write_text(SINTETICO)
    yield lambda papel: [sys.executable, str(script), str(tmp_path), papel]
    # Não depende de arquivo de PID: o processo pode nem ter chegado a gravá-lo.
    limite = time.monotonic() + 5
    while restantes := procurar(str(script)):
        for pid in restantes:
            try:
                os.kill(pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
        assert time.monotonic() < limite, f"sobraram processos sintéticos: {restantes}"
        time.sleep(0.05)


def vivo(tmp: Path, papel: str) -> bool:
    return int((tmp / f"{papel}.pid").read_text()) in procurar(str(tmp / "sintetico.py"))


def tipos(t: Path) -> list[str]:
    return [json.loads(linha)["tipo"] for linha in t.read_text().splitlines()]


@pytest.mark.parametrize("papel", ["escapa", "escapa_sai0", "escapa_sai1"])
def test_descendente_fora_do_grupo_deixa_incerto_e_nao_repete(tmp_path: Path, sintetico, ana: tuple[Path, Path], papel: str) -> None:
    p, t = plano(tmp_path, {"id": "agir", "acao": "agir", "risco": "baixo", "limite_s": 1, "comando": sintetico(papel)})
    inicio = time.monotonic()
    with pytest.raises(EtapaFalhou, match="incerta"):
        executar_plano(p, t)
    assert time.monotonic() - inicio < 8
    assert tipos(t)[-1] == "incerta"
    assert vivo(tmp_path, "neto"), "processo fora do grupo não pode ser encerrado"
    assert executar_plano(p, t)["aguardando_aprovacao"] == ["agir"]
    assert (tmp_path / "efeito").read_text().split() == ["efeito"]
    with pytest.raises(Exception, match="decisão assinada"):
        from trilha_controle.executor import aprovar_etapa, carregar_plano

        aprovar_etapa(t, carregar_plano(p)[0], "ana", *ana)


def test_membro_do_grupo_que_ignora_sigterm_e_encerrado(tmp_path: Path, sintetico) -> None:
    p, t = plano(tmp_path, {"id": "agir", "acao": "agir", "risco": "baixo", "limite_s": 1, "comando": sintetico("deixa")})
    with pytest.raises(EtapaFalhou, match="incerta"):
        executar_plano(p, t)
    limite = time.monotonic() + 3
    while vivo(tmp_path, "teimoso") and time.monotonic() < limite:
        time.sleep(0.05)
    assert not vivo(tmp_path, "teimoso")


def test_falha_do_killpg_deixa_incerto(tmp_path: Path, sintetico, monkeypatch: pytest.MonkeyPatch) -> None:
    def negar(*_: object) -> None:
        raise PermissionError(1, "Operation not permitted")

    p, t = plano(tmp_path, {"id": "agir", "acao": "agir", "risco": "baixo", "limite_s": 1, "comando": sintetico("lento")})
    monkeypatch.setattr(os, "killpg", negar)
    with pytest.raises(EtapaFalhou, match="incerta"):
        executar_plano(p, t)
    assert tipos(t)[-1] == "incerta"
    assert executar_plano(p, t)["aguardando_aprovacao"] == ["agir"]


@pytest.mark.parametrize("erro", [OSError, ValueError, KeyboardInterrupt])
def test_erro_depois_de_iniciar_o_processo_deixa_incerto(
        tmp_path: Path, sintetico, monkeypatch: pytest.MonkeyPatch, erro: type[BaseException]) -> None:
    original = subprocess.Popen.communicate
    chamadas: list[int] = []

    def falhar_uma_vez(self, *args, **kwargs):
        chamadas.append(1)
        if len(chamadas) == 1:
            raise erro("falha depois de iniciar")
        return original(self, *args, **kwargs)

    p, t = plano(tmp_path, {"id": "agir", "acao": "agir", "risco": "baixo", "comando": sintetico("lento")})
    esperado = KeyboardInterrupt if erro is KeyboardInterrupt else EtapaFalhou
    with monkeypatch.context() as m:
        m.setattr(subprocess.Popen, "communicate", falhar_uma_vez)
        with pytest.raises(esperado):
            executar_plano(p, t)
    assert not procurar(str(tmp_path / "sintetico.py"))
    assert tipos(t)[-1] == ("iniciada" if erro is KeyboardInterrupt else "incerta")
    assert executar_plano(p, t)["aguardando_aprovacao"] == ["agir"]


def test_comando_morto_por_sinal_deixa_incerto(tmp_path: Path) -> None:
    morrer = [sys.executable, "-c", "import os, signal; os.kill(os.getpid(), signal.SIGKILL)"]
    p, t = plano(tmp_path, {"id": "agir", "acao": "agir", "risco": "baixo", "comando": morrer})
    with pytest.raises(EtapaFalhou, match="incerta"):
        executar_plano(p, t)
    assert tipos(t)[-1] == "incerta"
    assert executar_plano(p, t)["aguardando_aprovacao"] == ["agir"]


def test_comando_que_nem_inicia_continua_sendo_falha(tmp_path: Path) -> None:
    p, t = plano(tmp_path, {"id": "agir", "acao": "agir", "risco": "baixo", "comando": [str(tmp_path / "nao-existe")]})
    with pytest.raises(EtapaFalhou, match="falhou"):
        executar_plano(p, t)
    assert tipos(t)[-1] == "falha"
