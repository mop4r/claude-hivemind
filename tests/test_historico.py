"""Histórico enxuto (historico.py, 02/12/2026): o GitHub passa a ter um commit só com o estado atual e cada PC
adota a main reescrita sem perder o que ainda não tinha enviado, depois apaga o histórico velho do .git.
Rodar na raiz do repo: python -I -m unittest discover -s tests -v"""
import _isolar  # noqa: F401  (antes de importar o sync)
import hashlib
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import base  # noqa: E402
import cerebro  # noqa: E402
import historico  # noqa: E402
import indice  # noqa: E402
import sync  # noqa: E402

HOST = "PC-TESTE"
SKILL = "brain/skills/x/SKILL.md"
CONV = "brain/conversations/home-workspace/c1.jsonl"


def sh(*cmd, cwd):
    r = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, encoding="utf-8", errors="replace", check=False)
    if r.returncode != 0:
        raise AssertionError(f"{cmd}: {r.stdout} {r.stderr}")
    return r.stdout.strip()


class ComOrigem(unittest.TestCase):
    def setUp(self):
        indice.esquecer_registro()
        self.tmp = Path(tempfile.mkdtemp())
        self.origem = self.tmp / "origem.git"
        sh("git", "init", "-q", "--bare", "-b", "main", str(self.origem), cwd=self.tmp)
        self.a = self._clone("a")
        self.escrever(self.a, ".gitattributes", "* -text\n")
        self.escrever(self.a, SKILL, "versao 1\n")
        self.escrever(self.a, CONV, "linha 1\n")
        for i in range(5):   # histórico com várias versões
            self.escrever(self.a, CONV, "linha 1\n" * (i + 2))
            self.commit(self.a, f"auto-sync from A ({i})")
        sh("git", "push", "-q", "origin", "HEAD:main", cwd=self.a)
        self.b = self._clone("b")
        self.home = self.tmp / "home"
        (self.home / ".claude").mkdir(parents=True)
        self.logs = []

    def tearDown(self):
        indice.esquecer_registro()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _clone(self, nome):
        d = self.tmp / nome
        sh("git", "-c", "core.autocrlf=false", "clone", "-q", str(self.origem), str(d), cwd=self.tmp)
        sh("git", "config", "user.email", "t@t", cwd=d)
        sh("git", "config", "user.name", nome, cwd=d)
        sh("git", "config", "core.autocrlf", "false", cwd=d)
        return d

    def escrever(self, repo, rel, texto):
        p = Path(repo) / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(texto.encode())
        return p

    def commit(self, repo, msg):
        sh("git", "add", "-A", cwd=repo)
        sh("git", "commit", "-q", "-m", msg, cwd=repo)

    def status_prontos(self, repo, *hosts, versao=historico.PROTOCOLO):
        pasta = Path(repo) / "brain" / "status"
        pasta.mkdir(parents=True, exist_ok=True)
        for h in hosts:
            (pasta / f"{h}.json").write_text(json.dumps({"host": h, "historico": versao}), encoding="utf-8")
        self.commit(repo, "status")
        sh("git", "push", "-q", "origin", "HEAD:main", cwd=repo)

    def compactar_por_a(self):
        sh("git", "fetch", "-q", "origin", cwd=self.a)
        sh("git", "merge", "-q", "--ff-only", "origin/main", cwd=self.a)
        return historico.compactar(self.a, self.a / "brain" / "status", "A", log=self.logs.append)


class Compactar(ComOrigem):
    def test_espera_todos_os_pcs_anunciarem(self):
        self.status_prontos(self.a, "A")
        self.status_prontos(self.a, "VELHO", versao=0)
        antes = sh("git", "rev-parse", "origin/main", cwd=self.a)
        self.assertFalse(self.compactar_por_a())
        self.assertIn("VELHO", self.logs[-1])
        self.assertEqual(sh("git", "ls-remote", str(self.origem), "refs/heads/main", cwd=self.tmp).split()[0], antes)

    def test_um_commit_so_com_a_mesma_arvore_e_sem_branch_de_transito(self):
        self.status_prontos(self.a, "A", "B")
        sh("git", "push", "-q", "origin", "HEAD:refs/heads/transito/B", cwd=self.a)
        arvore = sh("git", "rev-parse", "HEAD^{tree}", cwd=self.a)
        self.assertTrue(self.compactar_por_a())
        topo = sh("git", "ls-remote", str(self.origem), "refs/heads/main", cwd=self.tmp).split()[0]
        self.assertEqual(sh("git", "--git-dir", str(self.origem), "rev-list", "--count", topo, cwd=self.tmp), "1")
        self.assertEqual(sh("git", "--git-dir", str(self.origem), "rev-parse", topo + "^{tree}", cwd=self.tmp), arvore)
        self.assertEqual(sh("git", "ls-remote", "--heads", str(self.origem), "transito/*", cwd=self.tmp), "")
        self.assertEqual(sh("git", "rev-parse", "HEAD", cwd=self.a), topo)       # o próprio clone já está nele
        self.assertEqual(sh("git", "status", "--porcelain", cwd=self.a), "")

    def test_podar_apaga_o_historico_velho_do_clone(self):
        self.status_prontos(self.a, "A")
        velho = sh("git", "rev-parse", "HEAD~3", cwd=self.a)
        self.assertTrue(self.compactar_por_a())
        self.assertTrue(historico.podar(self.a, log=self.logs.append))
        r = subprocess.run(["git", "-C", str(self.a), "cat-file", "-e", velho], capture_output=True, check=False)
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(sh("git", "rev-list", "--count", "HEAD", cwd=self.a), "1")


class Adotar(ComOrigem):
    def _ligar_sync(self, repo):
        self._orig = {n: getattr(sync, n) for n in ("REPO", "AVISOS_FILE", "FALHAS_FILE", "log", "criar_ctx")}
        sync.REPO = repo
        sync.AVISOS_FILE = self.home / ".claude" / ".sync-avisos.json"
        sync.FALHAS_FILE = self.home / ".claude" / ".sync-falhas.json"
        sync.log = self.logs.append
        sync.criar_ctx = lambda: cerebro.Ctx(self.home, repo, homes_extra=[str(self.home)])
        self.addCleanup(lambda: [setattr(sync, n, v) for n, v in self._orig.items()])

    def test_pc_sem_pendencia_passa_a_usar_a_master_nova_e_recebe_o_que_mudou(self):
        self.status_prontos(self.a, "A", "B")
        sh("git", "fetch", "-q", "origin", cwd=self.b)
        sh("git", "merge", "-q", "--ff-only", "origin/main", cwd=self.b)
        self.assertTrue(self.compactar_por_a())
        self.escrever(self.a, SKILL, "versao 2 depois da compactacao\n")
        self.commit(self.a, "auto-sync from A")
        sh("git", "push", "-q", "origin", "HEAD:main", cwd=self.a)
        self._ligar_sync(self.b)
        res = base.Resumo()
        res.origem_antes = sh("git", "rev-parse", "origin/main", cwd=self.b)
        sh("git", "fetch", "-q", "origin", cwd=self.b)
        self.assertTrue(historico.reescrito(self.b))
        self.assertTrue(sync.mesclar(HOST, res))
        self.assertEqual(res.base_esquecer, {})
        self.assertEqual((self.b / SKILL).read_text(encoding="utf-8"), "versao 2 depois da compactacao\n")
        self.assertFalse(historico.reescrito(self.b))
        self.assertEqual(sh("git", "rev-list", "--count", "HEAD", cwd=self.b), "2")

    def test_pc_com_commit_nao_enviado_nao_perde_a_edicao(self):
        """A edição que só este PC tinha commitado não pode ser sobrescrita pelo reflexo depois da adoção."""
        self.status_prontos(self.a, "A", "B")
        sh("git", "fetch", "-q", "origin", cwd=self.b)
        sh("git", "merge", "-q", "--ff-only", "origin/main", cwd=self.b)
        origem_antes = sh("git", "rev-parse", "origin/main", cwd=self.b)
        # B: edição local já capturada e commitada, ainda não enviada (base = versão local)
        local = self.escrever(self.home, ".claude/skills/x/SKILL.md", "edicao de B nao enviada\n")
        self.escrever(self.b, SKILL, "edicao de B nao enviada\n")
        self.commit(self.b, "auto-sync from B")
        self.assertTrue(self.compactar_por_a())
        self._ligar_sync(self.b)
        res = base.Resumo()
        res.origem_antes = origem_antes
        sh("git", "fetch", "-q", "origin", cwd=self.b)
        self.assertTrue(sync.mesclar(HOST, res))
        self.assertEqual(res.base_esquecer, {SKILL: hashlib.sha1(b"versao 1\n").hexdigest()})   # a versão antes da edição
        ctx = cerebro.Ctx(self.home, self.b, homes_extra=[str(self.home)])
        estado = base.Estado(ctx)
        estado.base[SKILL] = estado.hash_local(local)    # como a rodada que commitou deixou
        sync._esquecer_base(estado, res)
        base.refletir(ctx, estado, base.Resumo())
        self.assertEqual(local.read_text(encoding="utf-8"), "edicao de B nao enviada\n")
        cap = base.capturar(ctx, estado, HOST)                 # e a próxima captura sobe de novo, sem conflito
        self.assertEqual((cap.enviados, cap.conflitos), ([SKILL], []))
        self.assertEqual((self.b / SKILL).read_text(encoding="utf-8"), "edicao de B nao enviada\n")

    def test_adocao_em_modo_indice_nao_traz_conversa_ao_disco(self):
        self.status_prontos(self.a, "A", "B")
        sh("git", "fetch", "-q", "origin", cwd=self.b)
        sh("git", "merge", "-q", "--ff-only", "origin/main", cwd=self.b)
        self.assertTrue(indice.garantir(self.b, log=self.logs.append))
        origem_antes = sh("git", "rev-parse", "origin/main", cwd=self.b)
        self.assertTrue(self.compactar_por_a())
        sh("git", "fetch", "-q", "origin", cwd=self.b)
        self.assertEqual(historico.adotar(self.b, origem_antes, log=self.logs.append), {})
        self.assertFalse((self.b / CONV).exists())
        self.assertEqual(sh("git", "show", f":0:{CONV}", cwd=self.b), ("linha 1\n" * 6).strip())  # sh() tira o \n final
        sh("git", "add", "-A", "--", *base.pathspec_sem_conversas(self.b), cwd=self.b)
        self.assertEqual(sh("git", "status", "--porcelain", cwd=self.b), "")


if __name__ == "__main__":
    unittest.main()
