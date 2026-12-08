"""Envio periódico durante a conversa (hook Stop, no máximo a cada 10 min, em segundo plano).
Fechar a janela no X não roda o SessionEnd (06/10/2026: 5 inícios, 0 fins no sync.log)."""
import _isolar  # noqa: F401  (antes de importar o sync)
import io
import os
import json
import shutil
import sys
import tempfile
import time
import unittest
from contextlib import redirect_stdout
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import cerebro  # noqa: E402
import setup_pc  # noqa: E402
import sync  # noqa: E402

PY = r"C:\Py\python.exe"


class Decisao(unittest.TestCase):
    def test_sem_marca_dispara(self):
        self.assertTrue(sync.deve_disparar_periodico(1000.0, None, None))

    def test_menos_de_10_min_nao_dispara(self):
        self.assertFalse(sync.deve_disparar_periodico(1000.0 + 599, 1000.0, None))

    def test_mais_de_10_min_dispara(self):
        self.assertTrue(sync.deve_disparar_periodico(1000.0 + 601, 1000.0, None))

    def test_trava_ocupada_nao_dispara(self):
        self.assertFalse(sync.deve_disparar_periodico(10_000.0, None, 10_000.0 - 30))

    def test_trava_velha_dispara(self):
        self.assertTrue(sync.deve_disparar_periodico(10_000.0, None, 10_000.0 - sync.TRAVA_VELHA_S - 1))


class Periodico(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self._orig = (sync.MARCA_RODADA, sync.LOCK_FILE)
        sync.MARCA_RODADA = self.tmp / ".sync-ultima-rodada"
        sync.LOCK_FILE = self.tmp / ".sync.lock"
        self.disparos = []

    def tearDown(self):
        sync.MARCA_RODADA, sync.LOCK_FILE = self._orig
        shutil.rmtree(self.tmp, ignore_errors=True)

    def chamar(self, agora):
        saida = io.StringIO()
        with redirect_stdout(saida):
            r = sync.periodico(agora=agora, disparar=lambda: self.disparos.append(agora))
        self.assertEqual(saida.getvalue(), "")  # hook Stop nunca imprime (JSON poderia bloquear o Claude)
        return r

    def test_duas_respostas_seguidas_disparam_uma_vez(self):
        self.assertTrue(self.chamar(5000.0))
        self.assertFalse(self.chamar(5000.0 + 30))
        self.assertEqual(self.disparos, [5000.0])
        self.assertAlmostEqual(float(sync.MARCA_RODADA.read_text()), 5000.0)

    def test_dispara_de_novo_depois_de_10_min(self):
        self.chamar(5000.0)
        self.chamar(5000.0 + 601)
        self.assertEqual(len(self.disparos), 2)

    def test_rodada_recente_de_inicio_de_sessao_adia_o_periodico(self):
        sync.marcar_rodada(agora=9000.0)
        self.assertFalse(self.chamar(9000.0 + 60))
        self.assertEqual(self.disparos, [])

    def test_trava_ocupada_nao_dispara(self):
        sync.LOCK_FILE.write_text(f"{os.getpid()} agora")  # processo vivo
        self.assertFalse(self.chamar(time.time()))
        self.assertEqual(self.disparos, [])

    def test_marca_corrompida_dispara(self):
        sync.MARCA_RODADA.write_text("lixo")
        self.assertTrue(self.chamar(5000.0))


class HookStop(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.home = self.tmp / "home"
        (self.home / ".claude").mkdir(parents=True)
        self.repo = self.tmp / "repo"
        (self.repo / "scripts").mkdir(parents=True)
        (self.repo / "scripts" / "sync.py").write_text("")
        self.ctx = cerebro.Ctx(self.home, self.repo)
        self.f = self.home / ".claude" / "settings.json"

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def settings(self):
        return json.loads(self.f.read_text(encoding="utf-8"))

    def do_hivemind(self, s, ev="Stop"):
        return [h for g in s.get("hooks", {}).get(ev, []) for h in g["hooks"]
                if setup_pc.eh_hook_do_hivemind(h["command"], self.repo)]

    def test_hooks_corrige_o_que_existe_e_nao_recria_o_que_o_usuario_tirou(self):
        self.f.write_text(json.dumps({"hooks": {"SessionStart": [{"hooks": [
            {"type": "command", "command": setup_pc.comando_hook(PY, self.repo, "SessionStart"), "timeout": 300}]}]}}))
        setup_pc.hooks(self.ctx, PY, lambda m: None, app=self.repo)
        self.assertEqual(self.do_hivemind(self.settings()), [])

    def test_preserva_outro_hook_stop_e_e_idempotente(self):
        self.f.write_text(json.dumps({"hooks": {"Stop": [{"hooks": [{"type": "command", "command": "som de aviso"}]}]}}))
        for _ in range(3):
            setup_pc.instalar_hooks(self.ctx, PY, lambda m: None, app=self.repo)
        s = self.settings()
        comandos = [h["command"] for g in s["hooks"]["Stop"] for h in g["hooks"]]
        self.assertIn("som de aviso", comandos)
        self.assertEqual(len(self.do_hivemind(s)), 1)

    def test_corrige_comando_antigo_do_stop(self):
        antigo = f'python "{self.repo / "scripts" / "sync.py"}" periodico'
        self.f.write_text(json.dumps({"hooks": {"Stop": [{"hooks": [{"type": "command", "command": antigo, "timeout": 60}]}]}}))
        setup_pc.hooks(self.ctx, PY, lambda m: None, app=self.repo)
        stop = self.do_hivemind(self.settings())
        self.assertEqual([h["command"] for h in stop], [setup_pc.comando_hook(PY, self.repo, "Stop")])
        self.assertEqual(stop[0]["timeout"], 15)

    def test_instalar_liga_os_tres(self):
        setup_pc.instalar_hooks(self.ctx, PY, lambda m: None, app=self.repo)
        s = self.settings()
        for ev, rotulo in (("SessionStart", "session-start"), ("SessionEnd", "session-end"), ("Stop", "periodico")):
            cmds = [h["command"] for g in s["hooks"][ev] for h in g["hooks"]]
            self.assertEqual(cmds, [setup_pc.comando_hook(PY, self.repo, ev)], ev)
            self.assertTrue(cmds[0].endswith(rotulo))

    def test_remover_tira_so_os_do_hivemind(self):
        self.f.write_text(json.dumps({"model": "x", "hooks": {"Stop": [{"hooks": [{"type": "command", "command": "som"}]}]}}))
        setup_pc.instalar_hooks(self.ctx, PY, lambda m: None, app=self.repo)
        setup_pc.remover_hooks(self.ctx, lambda m: None, app=self.repo)
        s = self.settings()
        self.assertEqual(s["model"], "x")
        self.assertEqual(s["hooks"], {"Stop": [{"hooks": [{"type": "command", "command": "som"}]}]})

    def test_remover_sem_outros_hooks_tira_a_chave(self):
        setup_pc.instalar_hooks(self.ctx, PY, lambda m: None, app=self.repo)
        setup_pc.remover_hooks(self.ctx, lambda m: None, app=self.repo)
        self.assertNotIn("hooks", self.settings())

    def test_settings_invalido_nao_e_tocado(self):
        self.f.write_text("{ isto nao e json")
        self.assertFalse(setup_pc.instalar_hooks(self.ctx, PY, lambda m: None, app=self.repo))
        self.assertEqual(self.f.read_text(), "{ isto nao e json")

    def test_outro_sync_py_nao_e_confundido_com_o_do_hivemind(self):
        self.assertFalse(setup_pc.eh_hook_do_hivemind('python "C:/outro/scripts/sync.py" x', self.repo))
        self.assertTrue(setup_pc.eh_hook_do_hivemind('python "/home/a/.claude-hivemind/app/scripts/sync.py" x', self.repo))


if __name__ == "__main__":
    unittest.main()
