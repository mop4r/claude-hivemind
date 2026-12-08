"""Repo do cerebro privado (privacidade.py) e config.json (config.py)."""
import _isolar  # noqa: F401  (antes de importar o sync)
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import config  # noqa: E402
import privacidade as pv  # noqa: E402


class Identificar(unittest.TestCase):
    def test_formatos_de_url(self):
        casos = {
            "https://github.com/ana/claude-brain.git": ("github.com", "ana", "claude-brain"),
            "https://github.com/ana/claude-brain": ("github.com", "ana", "claude-brain"),
            "https://x-access-token:abc@github.com/ana/b.git": ("github.com", "ana", "b"),
            "git@github.com:ana/claude-brain.git": ("github.com", "ana", "claude-brain"),
            "ssh://git@github.com/ana/claude-brain.git": ("github.com", "ana", "claude-brain"),
            "https://gitlab.com/ana/brain.git": ("gitlab.com", "ana", "brain"),
            "git@gitlab.com:ana/brain.git": ("gitlab.com", "ana", "brain"),
        }
        for url, esperado in casos.items():
            self.assertEqual(pv.identificar(url), esperado, url)

    def test_outros_servicos_e_lixo(self):
        for url in ("https://gitea.example.com/a/b.git", "C:/repos/brain.git", "", "https://github.com/a",
                    "https://github.com/../x", "https://gitlab.com/grupo/sub/projeto.git"):
            self.assertIsNone(pv.identificar(url), url)


class Consultar(unittest.TestCase):
    def test_respostas(self):
        def http(status, corpo=b""):
            return lambda url: (status, corpo)
        self.assertEqual(pv.consultar("github.com", "a", "b", http(404)), pv.PRIVADO)
        self.assertEqual(pv.consultar("github.com", "a", "b", http(200, b'{"private": false}')), pv.PUBLICO)
        self.assertEqual(pv.consultar("github.com", "a", "b", http(200, b"nao e json")), pv.PUBLICO)
        self.assertEqual(pv.consultar("github.com", "a", "b", http(403)), pv.DESCONHECIDO)   # limite da API
        self.assertEqual(pv.consultar("github.com", "a", "b", http(None)), pv.DESCONHECIDO)  # sem rede
        self.assertEqual(pv.consultar("gitlab.com", "a", "b", http(200, b'{"visibility": "public"}')), pv.PUBLICO)

    def test_url_consultada_sem_token(self):
        urls = []
        pv.consultar("gitlab.com", "ana", "meu.brain", lambda u: urls.append(u) or (404, b""))
        self.assertEqual(urls, ["https://gitlab.com/api/v4/projects/ana%2Fmeu.brain"])


class Conferir(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.repo = self.tmp / "repo"
        subprocess.run(["git", "init", "-q", "-b", "main", str(self.repo)], check=True)
        self.url("https://github.com/ana/claude-brain.git")
        self.estado = self.tmp / "state"
        self.consultas = []

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def url(self, u):
        subprocess.run(["git", "-C", str(self.repo), "remote", "remove", "origin"], capture_output=True)
        subprocess.run(["git", "-C", str(self.repo), "remote", "add", "origin", u], check=True)

    def http(self, status, corpo=b""):
        def f(url):
            self.consultas.append(url)
            return status, corpo
        return f

    def conferir(self, agora, status, corpo=b""):
        return pv.conferir(self.repo, self.estado, log=lambda m: None, agora=agora, http=self.http(status, corpo))

    def test_privado_fica_guardado_um_dia(self):
        self.assertEqual(self.conferir(1000, 404), pv.PRIVADO)
        self.assertEqual(self.conferir(1000 + 3600, 200), pv.PRIVADO)
        self.assertEqual(len(self.consultas), 1)
        self.assertEqual(self.conferir(1000 + 25 * 3600, 200), pv.PUBLICO)

    def test_publico_bloqueia_e_sem_rede_nao_desbloqueia(self):
        self.assertEqual(self.conferir(1000, 200), pv.PUBLICO)
        self.assertEqual(self.conferir(1000 + 3600, None), pv.PUBLICO)
        self.assertEqual(self.conferir(1000 + 7200, 403), pv.PUBLICO)
        self.assertEqual(self.conferir(1000 + 9000, 404), pv.PRIVADO)

    def test_publico_e_reconferido_em_minutos(self):
        self.conferir(1000, 200)
        self.conferir(1000 + 11 * 60, 404)
        self.assertEqual(len(self.consultas), 2)

    def test_trocar_de_repo_confere_de_novo(self):
        self.conferir(1000, 404)
        self.url("https://github.com/ana/outro.git")
        self.assertEqual(self.conferir(1010, 200), pv.PUBLICO)

    def test_servico_que_nao_da_para_conferir_avisa_uma_vez(self):
        self.url("https://gitea.example.com/ana/brain.git")
        self.assertEqual(self.conferir(1000, 200), pv.NAO_CONFERE)
        self.assertEqual(self.consultas, [])
        self.assertEqual(len(pv.avisos(self.estado)), 1)
        self.assertEqual(pv.avisos(self.estado), [])

    def test_aviso_de_publico_se_repete_e_estado_sem_credencial(self):
        self.url("https://usuario:segredo@github.com/ana/claude-brain.git")
        self.conferir(1000, 200)
        self.assertEqual(len(pv.avisos(self.estado)), 1)
        self.assertEqual(len(pv.avisos(self.estado)), 1)
        self.assertNotIn("segredo", (self.estado / "privacy.json").read_text(encoding="utf-8"))


class Config(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.f = self.tmp / "config.json"

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_sem_arquivo_e_o_padrao(self):
        self.assertEqual(config.ler(self.f), config.padrao())

    def test_valor_invalido_vira_padrao(self):
        self.f.write_text(json.dumps({"areas": {"conversations": "sim", "skills": False, "outra": True},
                                      "plugins": 1, "extras": ["notas", "../fora", "notas", 5],
                                      "interval_minutes": 0, "language": "fr"}), encoding="utf-8")
        cfg = config.ler(self.f)
        self.assertTrue(cfg["areas"]["conversations"])
        self.assertFalse(cfg["areas"]["skills"])
        self.assertNotIn("outra", cfg["areas"])
        self.assertTrue(cfg["plugins"])
        self.assertEqual(cfg["extras"], ["notas"])
        self.assertEqual(cfg["interval_minutes"], 10)
        self.assertEqual(cfg["language"], "auto")

    def test_json_quebrado_ou_enorme(self):
        self.f.write_text("{", encoding="utf-8")
        self.assertEqual(config.ler(self.f), config.padrao())
        self.f.write_text(" " * (config.MAX_CONFIG + 1), encoding="utf-8")
        self.assertEqual(config.ler(self.f), config.padrao())

    def test_gravar_e_ler_ida_e_volta(self):
        cfg = config.padrao()
        cfg["extras"] = ["notas"]
        cfg["interval_minutes"] = 30
        config.gravar(cfg, self.f)
        self.assertEqual(config.ler(self.f), cfg)

    def test_idioma(self):
        self.assertEqual(config.idioma({"language": "pt"}), "pt")
        self.assertEqual(config.idioma({"language": "en"}), "en")
        self.assertIn(config.idioma({"language": "auto"}), ("pt", "en"))


if __name__ == "__main__":
    unittest.main()
