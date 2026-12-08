"""Instalador sem perguntas (hivemind.py --create/--join/--status/--uninstall) com homes temporarias e um repo
central local no lugar do GitHub; e as pecas do instalar.py e do atualizar.py."""
import _isolar  # noqa: F401  (antes de importar o sync)
import hashlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

APP = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(APP / "scripts"))
import atualizar  # noqa: E402
import instalar  # noqa: E402


def sh(*cmd, cwd=None):
    r = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True)
    if r.returncode != 0:
        raise AssertionError(f"{cmd}: {r.stdout} {r.stderr}")
    return r.stdout


class InstaladorDePontaAPonta(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.origem = self.tmp / "origem.git"
        sh("git", "init", "-q", "--bare", "-b", "main", str(self.origem))

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def pc(self, nome):
        home = self.tmp / nome / "home"
        (home / ".claude").mkdir(parents=True, exist_ok=True)
        return home

    def hivemind(self, home, *args):
        env = dict(os.environ, HOME=str(home), USERPROFILE=str(home), HIVEMIND_HOME=str(home / ".claude-hivemind"),
                   LANG="en_US.UTF-8")
        env.pop("HIVEMIND_BRAIN", None)
        return subprocess.run([sys.executable, "-I", str(APP / "scripts" / "hivemind.py"), *args], env=env,
                              capture_output=True, text=True, timeout=600, stdin=subprocess.DEVNULL)

    def test_criar_entrar_sincronizar_e_desinstalar(self):
        a, b = self.pc("a"), self.pc("b")
        (a / ".claude" / "CLAUDE.md").write_text("# do A\n", encoding="utf-8")
        (a / ".claude" / "settings.json").write_text(json.dumps({"theme": "dark"}), encoding="utf-8")
        r = self.hivemind(a, "--create", str(self.origem))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        s = json.loads((a / ".claude" / "settings.json").read_text(encoding="utf-8"))
        self.assertEqual(s["theme"], "dark")
        self.assertEqual(set(s["hooks"]), {"SessionStart", "SessionEnd", "Stop"})
        self.assertTrue((a / ".claude-hivemind" / "pc.json").is_file())
        nomes = sh("git", "--git-dir", str(self.origem), "ls-tree", "-r", "--name-only", "main").split()
        self.assertIn("brain/CLAUDE.md", nomes)
        self.assertIn(".gitattributes", nomes)

        r = self.hivemind(a, "--create", str(self.origem))
        self.assertNotEqual(r.returncode, 0, "criar de novo por cima de um cerebro existente tem de recusar")

        r = self.hivemind(b, "--join", str(self.origem))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual((b / ".claude" / "CLAUDE.md").read_text(encoding="utf-8"), "# do A\n")

        st = json.loads(self.hivemind(b, "--status", "--json").stdout)
        self.assertTrue(st["instalado"])
        self.assertTrue(st["hooks"])
        self.assertEqual(st["falhas_seguidas"], 0)
        self.assertEqual(len(st["pcs"]), 2)

        r = self.hivemind(b, "--uninstall")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        s = json.loads((b / ".claude" / "settings.json").read_text(encoding="utf-8"))
        self.assertNotIn("hooks", s)
        self.assertTrue((b / ".claude" / "CLAUDE.md").exists(), "desinstalar nunca apaga o ~/.claude")
        r = self.hivemind(b, "--uninstall", "--remove-data")
        self.assertFalse((b / ".claude-hivemind").exists())

    def test_sem_terminal_o_assistente_e_o_monitor_saem_sem_travar(self):
        a = self.pc("a")
        r = self.hivemind(a)   # stdin fechado: o menu nao pode repetir a pergunta para sempre
        self.assertEqual(r.returncode, 0, r.stdout[-500:])
        self.assertFalse((a / ".claude" / "settings.json").exists())
        self.assertEqual(self.hivemind(a, "--create", str(self.origem)).returncode, 0)
        r = self.hivemind(a)
        self.assertEqual(r.returncode, 0, r.stdout[-500:])
        self.assertIn("claude-hivemind", r.stdout)

    def test_criar_em_repo_que_nao_esta_vazio_recusa(self):
        semente = self.tmp / "semente"
        sh("git", "init", "-q", "-b", "main", str(semente))
        (semente / "x.txt").write_text("x", encoding="utf-8")
        sh("git", "-c", "user.email=t@t", "-c", "user.name=t", "add", "-A", cwd=semente)
        sh("git", "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-q", "-m", "x", cwd=semente)
        sh("git", "push", "-q", str(self.origem), "HEAD:main", cwd=semente)
        a = self.pc("a")
        r = self.hivemind(a, "--create", str(self.origem))
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("not empty", r.stdout)
        self.assertFalse((a / ".claude" / "settings.json").exists(), "nada ligado quando a criacao falha")

    def test_entrar_em_repo_estranho_sem_yes_nao_liga(self):
        semente = self.tmp / "semente"
        sh("git", "init", "-q", "-b", "main", str(semente))
        (semente / "codigo.py").write_text("x", encoding="utf-8")
        sh("git", "-c", "user.email=t@t", "-c", "user.name=t", "add", "-A", cwd=semente)
        sh("git", "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-q", "-m", "x", cwd=semente)
        sh("git", "push", "-q", str(self.origem), "HEAD:main", cwd=semente)
        a = self.pc("a")
        r = self.hivemind(a, "--join", str(self.origem))
        self.assertNotEqual(r.returncode, 0)
        self.assertFalse((a / ".claude-hivemind" / "brain").exists())


class Pecas(unittest.TestCase):
    def test_url_valida(self):
        for boa in ("https://github.com/a/b.git", "git@github.com:a/b.git", "C:/x/y.git"):
            self.assertTrue(instalar.url_valida(boa), boa)
        for ruim in ("", "--upload-pack=x", "https://a b", "x\ny", None, "a" * 400):
            self.assertFalse(instalar.url_valida(ruim), ruim)

    def test_pc_id(self):
        pid = instalar.novo_pc_id("Meu PC (casa)")
        self.assertRegex(pid, r"^Meu-PC--casa-[0-9a-f]{4}$")
        self.assertRegex(instalar.novo_pc_id("..."), r"^pc-[0-9a-f]{4}$")

    def test_repo_publico_recusado_antes_do_push(self):
        tmp = Path(tempfile.mkdtemp())
        try:
            brain = tmp / "brain"
            chamadas = []

            def rodar(cmd, **k):
                chamadas.append(cmd)
                return subprocess.run(cmd, capture_output=True, text=True, timeout=60)
            with self.assertRaises(instalar.ErroInstalacao) as e:
                instalar.criar_cerebro(brain, "https://github.com/ana/brain.git", "pc-1234", tmp / "state",
                                       rodar=rodar, http=lambda url: (200, b'{"private": false}'))
            self.assertEqual(str(e.exception), "public")
            self.assertFalse(any("push" in c for c in chamadas))
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_nome_de_repo_invalido(self):
        with self.assertRaises(instalar.ErroInstalacao):
            instalar.criar_repo_no_github("--public", rodar=lambda *a, **k: None)


class Atualizar(unittest.TestCase):
    def pacote(self, arquivos):
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as z:
            for nome, dado in arquivos.items():
                z.writestr(nome, dado)
        return buf.getvalue()

    def resposta(self, corpo):
        class R(io.BytesIO):
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False
        return lambda req, timeout: R(corpo)

    def test_release_e_hash(self):
        dado = self.pacote({"claude-hivemind/scripts/hivemind.py": "x"})
        digest = hashlib.sha256(dado).hexdigest()
        rel = json.dumps({"tag_name": "v0.2.0", "assets": [
            {"name": "claude-hivemind-v0.2.0.zip", "digest": f"sha256:{digest}",
             "browser_download_url": "https://github.com/mop4r/claude-hivemind/releases/download/v0.2.0/x.zip"}]})
        r = atualizar.release_mais_nova(abrir=self.resposta(rel.encode()))
        self.assertTrue(atualizar.ha_versao_nova("0.1.0", r))
        self.assertFalse(atualizar.ha_versao_nova("0.2.0", r))
        self.assertEqual(atualizar.baixar(r, abrir=self.resposta(dado)), dado)
        with self.assertRaises(atualizar.ErroAtualizacao):
            atualizar.baixar(r, abrir=self.resposta(dado + b"x"))

    def test_aplicar_recusa_caminho_suspeito_e_pasta_errada(self):
        tmp = Path(tempfile.mkdtemp())
        try:
            app = tmp / "app"
            (app / "scripts").mkdir(parents=True)
            (app / "scripts" / "hivemind.py").write_text("velho", encoding="utf-8")
            ruim = self.pacote({"claude-hivemind/scripts/hivemind.py": "x", "claude-hivemind/../fora.txt": "x"})
            with self.assertRaises(atualizar.ErroAtualizacao):
                atualizar.aplicar(ruim, str(app))
            bom = self.pacote({"claude-hivemind/scripts/hivemind.py": "novo", "claude-hivemind/outra/coisa.txt": "x"})
            self.assertEqual(atualizar.aplicar(bom, str(app)), 1)
            self.assertEqual((app / "scripts" / "hivemind.py").read_text(encoding="utf-8"), "novo")
            self.assertFalse((app / "outra").exists())
            with self.assertRaises(atualizar.ErroAtualizacao):
                atualizar.aplicar(bom, str(tmp / "nao-e-app"))
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
