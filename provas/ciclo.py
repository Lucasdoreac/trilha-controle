"""Uma tarefa real do demonstrador, pausa assinada e duas retomadas."""
import os
import subprocess
import sys
import tempfile
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
os.environ["PYTHONDONTWRITEBYTECODE"] = "1"
sys.dont_write_bytecode = True
clone = Path(os.environ.get("HARNESS2_FONTE", "/private/tmp/harness2-trilha-controle"))
sys.path.insert(0, str(clone))
from harness2.demo import DemoAdapter, DemoProposer
from harness2.core.library import Library
from trilha_controle.cli import main
from trilha_controle.harness2 import executar_tarefa
from trilha_controle.trilha import TrilhaInvalida, ler_eventos


def provar(pasta, modo):
    os.environ["TRILHA_CONTROLE_ESTADO"] = str(pasta / "estado")
    adapter = DemoAdapter(pasta)
    prop = DemoProposer(adapter.spec.channels["proposer"])
    lib = Library(pasta / "biblioteca", "accounting", adapter.substrate.surface())
    controle = pasta / "controle"
    aut = pasta / "aprovadores"
    trilha = controle / "trilha.jsonl"

    def rodar():
        return executar_tarefa("ledger-1", 2, adapter=adapter, prop=prop,
                               runs_root=adapter.spec.runs_root, biblioteca=lib,
                               modo=modo, controle=controle, aprovadores=aut)

    assert rodar()["aguardando_aprovacao"] == ["adotar"]
    assert not lib.dir.exists()
    antes = adapter.execution_count, len(prop._calls)
    assert antes[0] == 8
    chave = pasta / "descartavel"
    subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(chave)], check=True)
    aut.write_text("teste " + chave.with_suffix(".pub").read_text())
    assert main(["aprovar", str(controle / "plano.json"), "--trilha", str(trilha),
                 "--etapa", "adotar", "--por", "teste", "--chave", str(chave), "--aprovadores", str(aut)]) == 0
    assert rodar()["executadas"] == ["adotar"]
    assert lib.context_dir() and lib.entries() == ["ledger-1"]
    assert lib.tree_of("ledger-1")["scripts/summarize.py"].count("if amount > 0") == 0
    gravacao = lib.index.stat().st_mtime_ns
    eventos = ler_eventos(trilha)
    assert rodar()["executadas"] == []
    assert lib.index.stat().st_mtime_ns == gravacao and ler_eventos(trilha) == eventos
    assert antes == (adapter.execution_count, len(prop._calls))
    fases = Counter(e.etapa_id.split("-")[0] for e in eventos if e.tipo == "concluida")
    assert fases == {"proposta": 4, "sondagem": 8, "composição": 2, "adotar": 1, "escolha": 1}
    (lib.entry_dir("ledger-1") / "EXPERIENCE.md").write_text("Lição trocada.")
    try:
        rodar()
    except TrilhaInvalida:
        pass
    else:
        raise AssertionError("A retomada aceitou uma experiência adulterada.")
    print(modo, dict(fases), len(eventos), "eventos íntegros")


if __name__ == "__main__":
    for modo in ("agg", "seq"):
        with tempfile.TemporaryDirectory() as pasta:
            provar(Path(pasta), modo)
