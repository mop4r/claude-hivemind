"""Testes da origem das conversas: só avisar "chegou conversa de outro PC" quando ela veio
mesmo de outra máquina. Rodar: python -I -m unittest discover -s tests -v (na raiz do repo).

Bug (09/10/2026): a conversa anterior DESTE PC era anunciada no SessionStart seguinte como
se tivesse vindo de outra máquina, porque o aviso só olhava "arquivo .jsonl que eu ainda não
tinha visto", sem nenhuma marca de qual PC criou a conversa."""
import _isolar  # noqa: F401  (antes de importar o sync)
import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import sync  # noqa: E402

ESTE = "DESKTOP-ESTE"
OUTRO = "DESKTOP-OUTRO"


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.home = self.tmp / "Users" / "Ana Silva"
        self.claude = self.home / ".claude"
        self.repo = self.tmp / "repo"
        (self.claude / "projects").mkdir(parents=True)
        self.repo.mkdir()
        self._orig = {k: getattr(sync, k) for k in
                      ("CLAUDE_HOME", "REPO", "SEEN_SESSIONS_FILE", "ARRIVALS_FILE", "ORIGINS_DIR", "HOME_DIR", "log")}
        sync.CLAUDE_HOME = self.claude
        sync.REPO = self.repo
        sync.SEEN_SESSIONS_FILE = self.claude / ".sync-seen-sessions.json"
        sync.ARRIVALS_FILE = self.claude / ".sync-sessoes-chegadas.json"
        sync.ORIGINS_DIR = self.repo / "origins"
        sync.HOME_DIR = self.home
        sync.log = lambda msg: None

    def tearDown(self):
        for k, v in self._orig.items():
            setattr(sync, k, v)
        shutil.rmtree(self.tmp, ignore_errors=True)

    # ---- ajudantes -------------------------------------------------------------------
    def conversa(self, sid, cwd=None, texto="oi", projeto="C--proj"):
        """Cria o .jsonl de uma conversa local, como o Claude Code grava."""
        d = self.claude / "projects" / projeto
        d.mkdir(parents=True, exist_ok=True)
        cwd = cwd or str(self.home / "workspace")
        linhas = [
            {"type": "summary", "cwd": cwd},
            {"type": "user", "cwd": cwd, "message": {"role": "user", "content": texto}},
        ]
        (d / f"{sid}.jsonl").write_text("\n".join(json.dumps(x) for x in linhas), encoding="utf-8")

    def chega_do_outro_pc(self, sid, registrar_origem=True, cwd=r"C:\Usersruno\code"):
        """Simula a rodada que reflete o repo no local: o .jsonl aparece aqui depois do
        snapshot e, se o outro PC já roda a versão nova, o manifesto dele vem junto."""
        antes = sync.local_session_files()
        self.conversa(sid, cwd=cwd, texto="conversa do outro pc")
        if registrar_origem:
            sync.ORIGINS_DIR.mkdir(exist_ok=True)
            arq = sync.ORIGINS_DIR / f"{OUTRO}.json"
            atuais = json.loads(arq.read_text(encoding="utf-8")) if arq.exists() else []
            arq.write_text(json.dumps(sorted(set(atuais) | {sid})), encoding="utf-8")
        sync.record_arrivals(antes)

    def rodada(self, atual=None):
        """Uma rodada session-start: reivindica as conversas deste PC e calcula o aviso."""
        sync.claim_local_sessions(ESTE)
        return sync.find_new_resumable_sessions(atual, ESTE)


class OrigemDasConversas(Base):
    def test_conversa_anterior_deste_pc_nao_vira_conversa_de_outro_pc(self):
        # Reprodução do bug: conversa A começa (ainda sem .jsonl), termina; conversa B começa.
        self.rodada(atual="A")
        self.conversa("A", texto="responda só: ok")
        avisos = self.rodada(atual="B")
        self.assertEqual(avisos, [])

    def test_varias_conversas_seguidas_deste_pc_nunca_avisam(self):
        for i in range(5):
            self.rodada(atual=f"s{i}")
            self.conversa(f"s{i}")
        self.assertEqual(self.rodada(atual="final"), [])

    def test_conversa_do_outro_pc_avisa_com_nome_do_pc(self):
        self.rodada(atual="x")
        self.chega_do_outro_pc("R1")
        avisos = self.rodada(atual="y")
        self.assertEqual([a["sessionId"] for a in avisos], ["R1"])
        self.assertEqual(avisos[0]["host"], OUTRO)

    def test_conversa_do_outro_pc_avisa_uma_vez_so(self):
        self.rodada(atual="x")
        self.chega_do_outro_pc("R1")
        self.assertEqual(len(self.rodada(atual="y")), 1)
        self.assertEqual(self.rodada(atual="z"), [])

    def test_outro_pc_com_versao_antiga_sem_manifesto_ainda_avisa(self):
        self.rodada(atual="x")
        self.chega_do_outro_pc("R2", registrar_origem=False)
        avisos = self.rodada(atual="y")
        self.assertEqual([a["sessionId"] for a in avisos], ["R2"])
        self.assertIsNone(avisos[0]["host"])

    def test_conversa_chegada_nunca_e_reivindicada_por_este_pc(self):
        self.rodada(atual="x")
        self.chega_do_outro_pc("R2", registrar_origem=False, cwd=str(self.home / "workspace"))
        self.rodada(atual="y")
        self.rodada(atual="z")
        self.assertNotIn("R2", sync.load_origins())

    def test_conversa_do_outro_pc_retomada_aqui_continua_sendo_do_outro_pc(self):
        self.rodada(atual="x")
        self.chega_do_outro_pc("R1")
        self.rodada(atual="R1")  # o usuário retomou R1 neste PC
        self.assertEqual(sync.load_origins()["R1"], OUTRO)

    def test_retomar_conversa_ja_avisada_nao_faz_ela_avisar_de_novo(self):
        # A lista de vistas era reescrita só com as conversas atuais menos a que está
        # começando: retomar R1 (já avisada) tirava R1 da lista e ela avisava de novo.
        self.rodada(atual="x")
        self.chega_do_outro_pc("R1")
        self.assertEqual(len(self.rodada(atual="y")), 1)
        self.rodada(atual="R1")
        self.assertEqual(self.rodada(atual="z"), [])

    def test_conversa_atual_nunca_avisa_nem_e_marcada_como_vista(self):
        self.rodada(atual="x")
        self.chega_do_outro_pc("R1")
        self.assertEqual(self.rodada(atual="R1"), [])
        # Não ficou marcada como vista: o aviso continua possível numa rodada futura.
        self.assertNotIn("R1", json.loads(sync.SEEN_SESSIONS_FILE.read_text(encoding="utf-8")))

    def test_cada_pc_grava_so_o_proprio_manifesto(self):
        self.conversa("A")
        sync.claim_local_sessions(ESTE)
        arquivos = sorted(p.name for p in sync.ORIGINS_DIR.iterdir())
        self.assertEqual(arquivos, [f"{ESTE}.json"])
        self.assertEqual(json.loads((sync.ORIGINS_DIR / f"{ESTE}.json").read_text(encoding="utf-8")), ["A"])

    def test_nao_reescreve_manifesto_quando_nada_mudou(self):
        self.conversa("A")
        sync.claim_local_sessions(ESTE)
        arq = sync.ORIGINS_DIR / f"{ESTE}.json"
        antes = arq.stat().st_mtime_ns
        sync.claim_local_sessions(ESTE)
        self.assertEqual(arq.stat().st_mtime_ns, antes)


class PrimeiraRodadaDaVersaoNova(Base):
    """Na primeira rodada não existe manifesto nem registro de chegadas: as conversas que já
    estão aqui são separadas pela pasta de trabalho (cwd). Os usuários do Windows são
    diferentes em cada PC (Ana Silva, bruno, Carla e Davi)."""

    def test_conversas_antigas_com_cwd_deste_pc_sao_reivindicadas(self):
        self.conversa("L1", cwd=str(self.home / "workspace"))
        sync.claim_local_sessions(ESTE)
        self.assertEqual(sync.load_origins().get("L1"), ESTE)

    def test_conversas_antigas_com_cwd_de_outro_usuario_nao_sao_reivindicadas(self):
        self.conversa("V1", cwd=r"C:\Usersruno\code")
        self.conversa("V2", cwd=r"C:\Users\Carla e Davi\code")
        sync.claim_local_sessions(ESTE)
        self.assertNotIn("V1", sync.load_origins())
        self.assertNotIn("V2", sync.load_origins())

    def test_cwd_com_maiusculas_ou_barras_diferentes_ainda_e_deste_pc(self):
        self.conversa("L2", cwd=str(self.home).lower().replace("\\", "/") + "/workspace")
        sync.claim_local_sessions(ESTE)
        self.assertEqual(sync.load_origins().get("L2"), ESTE)

    def test_prefixo_parecido_nao_conta_como_home(self):
        # "C:\Users\Ana Silva2" não é a home "C:\Users\Ana Silva".
        self.conversa("V3", cwd=str(self.home) + "2\\x")
        sync.claim_local_sessions(ESTE)
        self.assertNotIn("V3", sync.load_origins())


class TextoDoAviso(Base):
    def test_aviso_diz_de_qual_pc_veio(self):
        texto = sync.build_resume_context([
            {"sessionId": "R1", "project": "p", "cwd": r"C:\Usersruno", "preview": "abc", "host": OUTRO},
            {"sessionId": "R2", "project": "p", "cwd": None, "preview": "def", "host": None},
        ], ESTE)
        self.assertIn(f"from PC {OUTRO}", texto)
        self.assertIn("origin not recorded", texto)
        self.assertIn(ESTE, texto)


if __name__ == "__main__":
    unittest.main()
