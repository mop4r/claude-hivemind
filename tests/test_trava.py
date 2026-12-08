"""Trava do sync quando uma rodada morre no meio (09/10/2026, 16:06: a janela fechou durante o hook,
o processo morreu segurando .sync.lock e o index.lock do git, e as rodadas seguintes foram puladas
por 15 min)."""
import _isolar  # noqa: F401  (antes de importar o sync)
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import sync  # noqa: E402


def pid_morto():
    p = subprocess.Popen([sys.executable, "-c", "pass"])
    p.wait()
    return p.pid


class Trava(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self._orig = (sync.LOCK_FILE, sync.REPO)
        sync.LOCK_FILE = self.tmp / ".sync.lock"
        sync.REPO = self.tmp / "repo"
        (sync.REPO / ".git").mkdir(parents=True)

    def tearDown(self):
        sync.LOCK_FILE, sync.REPO = self._orig
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_trava_de_processo_morto_e_liberada_na_hora(self):
        sync.LOCK_FILE.write_text(f"{pid_morto()} 2026-10-09T16:06:42")
        self.assertTrue(sync.adquirir_trava())

    def test_trava_de_processo_vivo_segura(self):
        sync.LOCK_FILE.write_text(f"{os.getpid()} agora")
        self.assertFalse(sync.adquirir_trava())

    def test_trava_ilegivel_recente_segura(self):
        sync.LOCK_FILE.write_text("lixo")
        self.assertFalse(sync.adquirir_trava())

    def test_index_lock_largado_sai_quando_temos_a_trava(self):
        idx = sync.REPO / ".git" / "index.lock"
        idx.write_text("")
        velho = time.time() - 60
        os.utime(idx, (velho, velho))
        self.assertTrue(sync.adquirir_trava())
        self.assertFalse(idx.exists())

    def test_index_lock_recente_fica(self):
        idx = sync.REPO / ".git" / "index.lock"
        idx.write_text("")
        self.assertTrue(sync.adquirir_trava())
        self.assertTrue(idx.exists())

    def test_periodico_dispara_se_a_trava_e_de_processo_morto(self):
        sync.LOCK_FILE.write_text(f"{pid_morto()} 2026-10-09T16:06:42")
        marca_orig = sync.MARCA_RODADA
        sync.MARCA_RODADA = self.tmp / ".marca"
        disparos = []
        try:
            self.assertTrue(sync.periodico(agora=time.time(), disparar=lambda: disparos.append(1)))
        finally:
            sync.MARCA_RODADA = marca_orig
        self.assertEqual(disparos, [1])


if __name__ == "__main__":
    unittest.main()
