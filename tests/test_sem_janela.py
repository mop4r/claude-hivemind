"""Nenhuma janela de console pode aparecer por causa do sync (09/10/2026: janelas de git.exe abrindo e
fechando sozinhas na tela do usuário). A rodada periódica era lançada com DETACHED_PROCESS: o Python
ficava sem console e cada git que ele chamava ganhava um console novo, visível."""
import _isolar  # noqa: F401  (antes de importar o sync)
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"
sys.path.insert(0, str(SCRIPTS))
import sync  # noqa: E402

# O "git" da simulação: programa de console que só diz se a própria janela de console está visível.
NETO = ("import ctypes,sys;k=ctypes.windll.kernel32;u=ctypes.windll.user32;h=k.GetConsoleWindow();"
        "open(sys.argv[1],'w').write('visivel' if h and u.IsWindowVisible(h) else 'invisivel')")
# O processo do sync: importa _common (como sync.py) e chama o "git" sem flag nenhuma.
FILHO = ("import subprocess,sys;sys.path.insert(0,sys.argv[1]);import _common;"
         "subprocess.run([sys.executable,'-c',sys.argv[2],sys.argv[3]])")


@unittest.skipUnless(os.name == "nt", "janela de console é do Windows")
class SemJanela(unittest.TestCase):
    def neto_ficou(self, flags_do_filho):
        saida = Path(tempfile.mkdtemp()) / "neto.txt"
        p = subprocess.Popen([sys.executable, "-c", FILHO, str(SCRIPTS), NETO, str(saida)],
                             creationflags=flags_do_filho, stdin=subprocess.DEVNULL,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        p.wait(timeout=60)
        for _ in range(50):
            if saida.exists() and saida.read_text():
                return saida.read_text()
            # sleep proposital: o mtime (ou o arquivo do processo filho) precisa de tempo para mudar
            time.sleep(0.1)
        self.fail("o neto não escreveu o resultado")

    def test_rodada_em_segundo_plano_nao_abre_janela_para_o_git(self):
        self.assertEqual(self.neto_ficou(sync.kw_segundo_plano()["creationflags"]), "invisivel")

    def test_hook_sem_console_nao_abre_janela_para_o_git(self):
        # Claude Code pode rodar o hook sem console: cada git do sync herdaria console novo.
        self.assertEqual(self.neto_ficou(subprocess.DETACHED_PROCESS), "invisivel")


if __name__ == "__main__":
    unittest.main()
