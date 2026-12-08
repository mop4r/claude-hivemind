"""Ponte cérebro -> TagTeam: quando chegam conversas novas ou atualizadas de outro PC
(inclusive na rodada periódica), dispara o sincronizar.py completo em segundo plano."""
import _isolar  # noqa: F401  (antes de importar o sync)
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import base  # noqa: E402
import cerebro  # noqa: E402
import sync  # noqa: E402


class PonteTagTeam(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.home = self.tmp / "home"
        self.repo = self.tmp / "repo"
        (self.home / ".claude" / "projects").mkdir(parents=True)
        self.repo.mkdir()
        self.ctx = cerebro.Ctx(self.home, self.repo, homes_extra=[str(self.home)])
        self.scripts = self.home / ".claude" / "skills" / "tagteam" / "scripts"

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _instalar_skill(self, com_rodar=True):
        self.scripts.mkdir(parents=True, exist_ok=True)
        (self.scripts / "sincronizar.py").write_text("# sinc\n", encoding="utf-8")
        if com_rodar:
            (self.scripts / "rodar.py").write_text("# rodar\n", encoding="utf-8")

    def test_detecta_so_conversas_jsonl(self):
        self.assertFalse(sync.tem_conversa_recebida([]))
        self.assertFalse(sync.tem_conversa_recebida(["brain/CLAUDE.md", "brain/memory/home-workspace/MEMORY.md"]))
        self.assertFalse(sync.tem_conversa_recebida(["brain/conversations/home-workspace/anexo.txt"]))
        self.assertTrue(sync.tem_conversa_recebida(["brain/CLAUDE.md", "brain/conversations/home-workspace/s1.jsonl"]))

    def test_nao_dispara_sem_conversa_ou_sem_skill(self):
        chamadas = []
        self.assertFalse(sync.disparar_tagteam(self.ctx, ["brain/conversations/home-workspace/s1.jsonl"],
                                               popen=chamadas.append))
        self.assertEqual(chamadas, [])

        self._instalar_skill(com_rodar=True)
        self.assertFalse(sync.disparar_tagteam(self.ctx, ["brain/skills/antigravity/SKILL.md"],
                                               popen=chamadas.append))
        self.assertEqual(chamadas, [])

    def test_dispara_pelo_rodar_py_quando_existe_e_direto_sem_ele(self):
        self._instalar_skill(com_rodar=True)
        chamadas = []
        self.assertTrue(sync.disparar_tagteam(self.ctx, ["brain/conversations/home-workspace/s1.jsonl"],
                                              popen=chamadas.append))
        self.assertEqual(len(chamadas), 1)
        self.assertEqual(chamadas[0][-3:], ["-I", str(self.scripts / "rodar.py"), "sincronizar.py"])

        (self.scripts / "rodar.py").unlink()
        chamadas.clear()
        self.assertTrue(sync.disparar_tagteam(self.ctx, ["brain/conversations/home-workspace/s1.jsonl"],
                                              popen=chamadas.append))
        self.assertEqual(chamadas[0][-2:], ["-I", str(self.scripts / "sincronizar.py")])

    def test_erro_ao_disparar_nao_quebra_a_rodada(self):
        self._instalar_skill(com_rodar=True)

        def falhar(_cmd):
            raise OSError("sem permissao")

        self.assertFalse(sync.disparar_tagteam(self.ctx, ["brain/conversations/home-workspace/s1.jsonl"], popen=falhar))

    def test_conversa_maior_no_repo_em_conflito_entra_em_recebidos(self):
        self._instalar_skill(com_rodar=True)
        rel = "brain/conversations/home-workspace/s1.jsonl"
        local = cerebro.local_de(self.ctx, rel)
        local.parent.mkdir(parents=True, exist_ok=True)
        local.write_text('{"a":1}\n', encoding="utf-8")
        repo_arq = self.repo / rel
        repo_arq.parent.mkdir(parents=True, exist_ok=True)
        repo_arq.write_text('{"a":1}\n{"b":2}\n{"c":3}\n', encoding="utf-8")
        estado = base.Estado(self.ctx)
        estado.tem_base = True
        estado.base[rel] = "hash-antigo"

        cap = base.capturar(self.ctx, estado, "PC-A")
        self.assertIn(rel, cap.recebidos)
        chamadas = []
        self.assertTrue(sync.disparar_tagteam(self.ctx, cap.recebidos, popen=chamadas.append))
        self.assertEqual(len(chamadas), 1)


if __name__ == "__main__":
    unittest.main()
