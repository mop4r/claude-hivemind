"""PC que parou de sincronizar sem ninguém saber (13/11/2026): um README com edição local não commitada
no clone impedia o `git merge` (928 falhas em 9 dias), cada rodada terminava com "concluido", e quando o
merge enfim passou o push de 9 dias de conversas estourava o prazo e recomeçava do zero. Na resolução
automática, `.md` com acréscimo dos dois lados ficava só com um lado (o outro ia para conflitos/).
Rodar na raiz do repo: python -I -m unittest discover -s tests -v"""
import _isolar  # noqa: F401  (antes de importar o sync)
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import base  # noqa: E402
import cerebro  # noqa: E402
import sync  # noqa: E402

HOST = "PC-TESTE"


def sh(*cmd, cwd):
    r = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if r.returncode != 0:
        raise AssertionError(f"{cmd}: {r.stdout} {r.stderr}")
    return r.stdout


class ComOrigem(unittest.TestCase):
    """Um 'GitHub' (repo nu), o clone deste PC e o clone de outro PC, todos descartáveis."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.origem = self.tmp / "origem.git"
        sh("git", "init", "-q", "--bare", "-b", "main", str(self.origem), cwd=self.tmp)
        self.repo = self._clone("aqui")
        self.escrever(self.repo, ".gitattributes", "* -text\n")  # bytes exatos: write_text viraria CRLF no Windows
        self.escrever(self.repo, "README.md", "".join(f"linha {i}\n" for i in range(40)))
        self.escrever(self.repo, "brain/skills/x/references/regras.md", "# Regras\n- R1: a\n")
        self.escrever(self.repo, "brain/skills/x/scripts/a.py", "x = 1\n")
        self.commit(self.repo, "inicio")
        sh("git", "push", "-q", "origin", "HEAD:main", cwd=self.repo)
        self.outro = self._clone("outro")
        self.home = self.tmp / "home"
        (self.home / ".claude").mkdir(parents=True)
        self._orig = {n: getattr(sync, n) for n in ("REPO", "AVISOS_FILE", "FALHAS_FILE", "TRANSITO_FILE", "log", "criar_ctx")}
        sync.REPO = self.repo
        sync.AVISOS_FILE = self.home / ".claude" / ".sync-avisos.json"
        sync.FALHAS_FILE = self.home / ".claude" / ".sync-falhas.json"
        sync.TRANSITO_FILE = self.home / ".claude" / ".sync-transito.json"
        self.logs = []
        sync.log = self.logs.append
        sync.criar_ctx = lambda: cerebro.Ctx(self.home, self.repo, homes_extra=[str(self.home)])

    def tearDown(self):
        for n, v in self._orig.items():
            setattr(sync, n, v)
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _clone(self, nome):
        d = self.tmp / nome
        sh("git", "clone", "-q", str(self.origem), str(d), cwd=self.tmp)
        sh("git", "config", "user.email", "t@t", cwd=d)
        sh("git", "config", "user.name", nome, cwd=d)
        sh("git", "config", "core.autocrlf", "false", cwd=d)
        return d

    def escrever(self, repo, rel, texto):
        p = repo / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(texto.encode())
        return p

    def commit(self, repo, msg):
        sh("git", "add", "-A", cwd=repo)
        sh("git", "commit", "-q", "-m", msg, cwd=repo)

    def outro_publica(self, rel, texto, msg="auto-sync from OUTRO (periodico)"):
        self.escrever(self.outro, rel, texto)
        self.commit(self.outro, msg)
        sh("git", "push", "-q", "origin", "HEAD:main", cwd=self.outro)
        sh("git", "fetch", "-q", "origin", cwd=self.repo)

    def ler(self, rel):
        return (self.repo / rel).read_bytes().decode("utf-8")


class ArquivoSujoForaDoCerebro(ComOrigem):
    def test_edicao_local_pendente_nao_trava_o_merge_e_continua_la(self):
        readme = self.ler("README.md")
        self.escrever(self.repo, "README.md", readme.replace("linha 30\n", "linha 30\nedicao local pendente\n"))
        self.outro_publica("README.md", readme.replace("linha 5\n", "linha 5 mudada no outro PC\n"))
        self.outro_publica("brain/skills/x/references/regras.md", "# Regras\n- R1: a\n- R2: do outro PC\n")

        self.assertTrue(sync.mesclar(HOST, base.Resumo()))

        self.assertIn("R2: do outro PC", self.ler("brain/skills/x/references/regras.md"))
        self.assertIn("linha 5 mudada no outro PC", self.ler("README.md"))
        self.assertIn("edicao local pendente", self.ler("README.md"), "a edição local tem de sobreviver ao merge")
        self.assertEqual(sh("git", "rev-list", "--count", "HEAD..origin/main", cwd=self.repo).strip(), "0")
        self.assertEqual(sh("git", "stash", "list", cwd=self.repo).strip(), "")

    def test_edicao_pendente_vira_aviso_uma_vez_por_dia(self):
        self.escrever(self.repo, "README.md", self.ler("README.md") + "pendente\n")
        self.outro_publica("brain/skills/x/scripts/a.py", "x = 2\n")
        sync.mesclar(HOST, base.Resumo())
        sync.mesclar(HOST, base.Resumo())
        avisos = [a for a in base._ler_json(sync.AVISOS_FILE, []) if "README.md" in a]
        self.assertEqual(len(avisos), 1, avisos)

    def test_edicao_pendente_que_bate_com_o_remoto_fica_guardada_e_o_merge_passa(self):
        readme = self.ler("README.md")
        self.escrever(self.repo, "README.md", readme.replace("linha 5\n", "linha 5 daqui\n"))
        self.outro_publica("README.md", readme.replace("linha 5\n", "linha 5 do outro PC\n"))

        self.assertTrue(sync.mesclar(HOST, base.Resumo()))

        self.assertIn("linha 5 do outro PC", self.ler("README.md"))
        self.assertNotIn("<<<<<<<", self.ler("README.md"))
        self.assertEqual(sh("git", "status", "--porcelain", "--untracked-files=no", cwd=self.repo).strip(), "")
        guardado = sh("git", "stash", "show", "-p", "stash@{0}", cwd=self.repo)
        self.assertIn("linha 5 daqui", guardado, "a edição que não deu para reaplicar fica no stash, não some")
        self.assertTrue(any("stash" in a for a in base._ler_json(sync.AVISOS_FILE, [])))


class MarkdownEmConflitoJuntaOsDoisLados(ComOrigem):
    def test_regra_nova_dos_dois_lados_fica_no_arquivo(self):
        self.escrever(self.repo, "brain/skills/x/references/regras.md", "# Regras\n- R1: a\n- R2: daqui\n")
        self.commit(self.repo, "auto-sync from PC-TESTE (periodico)")
        self.outro_publica("brain/skills/x/references/regras.md", "# Regras\n- R1: a\n- R2: do outro PC\n")
        res = base.Resumo()

        self.assertTrue(sync.mesclar(HOST, res))

        texto = self.ler("brain/skills/x/references/regras.md")
        self.assertIn("- R2: daqui", texto)
        self.assertIn("- R2: do outro PC", texto)
        self.assertNotIn("<<<<<<<", texto)
        self.assertTrue(any("regras.md" in c and "merged" in c for c in res.conflitos), res.conflitos)

    def test_reescrita_dos_dois_lados_continua_vencendo_a_mais_recente(self):
        self.escrever(self.repo, "brain/skills/x/references/regras.md", "# Regras\n- R1: reescrita daqui\n")
        self.commit(self.repo, "auto-sync from PC-TESTE (periodico)")
        self.outro_publica("brain/skills/x/references/regras.md", "# Regras\n- R1: reescrita do outro PC\n")
        res = base.Resumo()

        self.assertTrue(sync.mesclar(HOST, res))

        texto = self.ler("brain/skills/x/references/regras.md")
        self.assertEqual(texto.count("- R1:"), 1, "duas reescritas da mesma linha não podem ficar as duas no arquivo")
        perdedor = "reescrita do outro PC" if "reescrita daqui" in texto else "reescrita daqui"
        guardados = [p.read_bytes().decode("utf-8") for p in (self.repo / "brain" / "conflicts").rglob("regras.md")]
        self.assertTrue(any(perdedor in g for g in guardados), guardados)

    def test_so_acrescentou(self):
        self.assertTrue(base.so_acrescentou(b"a\nb\n", b"a\nx\nb\ny\n"))
        self.assertTrue(base.so_acrescentou(b"a\r\nb\r\n", b"a\nb\nc\n"))
        self.assertFalse(base.so_acrescentou(b"a\nb\n", b"a\nB\n"))
        self.assertFalse(base.so_acrescentou(b"a\nb\n", b"b\na\n"))
        self.assertFalse(base.so_acrescentou(b"a\na\n", b"a\nx\n"))

    def test_conflito_com_edicao_pendente_no_clone_resolve_e_devolve_a_edicao(self):
        self.escrever(self.repo, "brain/skills/x/references/regras.md", "# Regras\n- R1: a\n- R2: daqui\n")
        self.commit(self.repo, "auto-sync from PC-TESTE (periodico)")
        self.escrever(self.repo, "README.md", self.ler("README.md") + "pendente\n")
        self.outro_publica("brain/skills/x/references/regras.md", "# Regras\n- R1: a\n- R2: do outro PC\n")

        self.assertTrue(sync.mesclar(HOST, base.Resumo()))

        self.assertIn("- R2: do outro PC", self.ler("brain/skills/x/references/regras.md"))
        self.assertIn("- R2: daqui", self.ler("brain/skills/x/references/regras.md"))
        self.assertTrue(self.ler("README.md").endswith("pendente\n"))
        self.assertEqual(sh("git", "stash", "list", cwd=self.repo).strip(), "")
        self.assertFalse((self.repo / ".git" / "MERGE_HEAD").exists())

    def test_codigo_em_conflito_continua_vencendo_um_lado_e_o_outro_fica_guardado(self):
        self.escrever(self.repo, "brain/skills/x/scripts/a.py", "x = 'daqui'\n")
        self.commit(self.repo, "auto-sync from PC-TESTE (periodico)")
        self.outro_publica("brain/skills/x/scripts/a.py", "x = 'do outro'\n")
        res = base.Resumo()

        self.assertTrue(sync.mesclar(HOST, res))

        texto = self.ler("brain/skills/x/scripts/a.py")
        self.assertIn(texto, ("x = 'daqui'\n", "x = 'do outro'\n"))
        perdedor = "x = 'do outro'\n" if texto == "x = 'daqui'\n" else "x = 'daqui'\n"
        guardados = [p.read_bytes().decode("utf-8") for p in (self.repo / "brain" / "conflicts").rglob("a.py")]
        self.assertIn(perdedor, guardados)


class FalhaVisivel(ComOrigem):
    def test_tres_falhas_seguidas_viram_aviso_e_sucesso_zera(self):
        for i in range(2):
            sync.registrar_resultado(False, "merge falhou: x", agora=f"2026-11-04T10:5{i}:00")
        self.assertEqual(base._ler_json(sync.AVISOS_FILE, []), [])
        e = sync.registrar_resultado(False, "merge falhou: x", agora="2026-11-04T11:10:00")
        self.assertEqual(e["falhas_seguidas"], 3)
        self.assertEqual(e["desde"], "2026-11-04T10:50:00")
        avisos = base._ler_json(sync.AVISOS_FILE, [])
        self.assertEqual(len(avisos), 1)
        self.assertIn("2026-11-04T10:50:00", avisos[0])
        self.assertIn("merge falhou: x", avisos[0])

        sync.registrar_resultado(False, "merge falhou: x", agora="2026-11-04T11:20:00")
        self.assertEqual(len(base._ler_json(sync.AVISOS_FILE, [])), 1, "não repete o aviso a cada rodada")

        e = sync.registrar_resultado(True, agora="2026-11-13T01:00:00")
        self.assertEqual(e, {"ultima_boa": "2026-11-13T01:00:00", "falhas_seguidas": 0})

    def test_falha_guarda_a_ultima_rodada_boa(self):
        sync.registrar_resultado(True, agora="2026-11-04T10:25:00")
        e = sync.registrar_resultado(False, "push falhou", agora="2026-11-04T10:50:00")
        self.assertEqual(e["ultima_boa"], "2026-11-04T10:25:00")

    def test_rodada_com_merge_falho_nao_se_diz_concluida(self):
        self.outro_publica("brain/skills/x/scripts/a.py", "x = 2\n")
        original = base.git

        def git_com_merge_quebrado(repo, *args, **kw):
            if args and args[0] == "merge" and "--abort" not in args:
                return subprocess.CompletedProcess(args, 1, "", "error: algo impede o merge")
            return original(repo, *args, **kw)
        base.git = git_com_merge_quebrado
        try:
            ok, erro = sync.passo_central("periodico", HOST, base.Resumo())
        finally:
            base.git = original
        self.assertFalse(ok)
        self.assertIn("merge", erro)
        self.assertIn("algo impede o merge", erro)
        self.assertEqual(sync.frase_final("periodico", ok, erro, 0, 0, {"falhas_seguidas": 4, "desde": "2026-11-04T10:50:00"}),
                         "sync[periodico]: NOT synced (merge failed: error: algo impede o merge); 4 round(s) in a row since "
                         "2026-11-04T10:50:00")

    def test_rodada_boa_envia_e_se_diz_concluida(self):
        self.escrever(self.repo, "brain/skills/x/scripts/b.py", "y = 1\n")
        self.commit(self.repo, "auto-sync from PC-TESTE (periodico)")
        ok, erro = sync.passo_central("periodico", HOST, base.Resumo())
        self.assertTrue(ok, erro)
        self.assertEqual(sh("git", "rev-parse", "HEAD", cwd=self.repo), sh("git", "rev-parse", "main", cwd=self.origem))
        self.assertTrue(sync.frase_final("periodico", ok, erro, 2, 0, {}).startswith("sync[periodico]: done"))

    def test_status_publicado_tem_ultima_boa_e_falhas(self):
        sync.registrar_resultado(True, agora="2026-11-04T10:25:00")
        sync.registrar_resultado(False, "push falhou", agora="2026-11-04T10:50:00")
        sync.gravar_status(sync.criar_ctx(), HOST, "periodico", base.Resumo())
        st = json.loads((self.repo / "brain" / "status" / f"{HOST}.json").read_text(encoding="utf-8"))
        self.assertEqual(st["ultima_boa"], "2026-11-04T10:25:00")
        self.assertEqual(st["falhas_seguidas"], 1)


class PushGrandeDemais(ComOrigem):
    def test_prazo_do_push_e_maior_fora_do_hook_de_conversa_e_cabe_na_trava(self):
        self.assertGreater(sync.prazo_push("periodico"), sync.prazo_push("session-end"))
        self.assertLess(sync.prazo_push("periodico"), sync.TRAVA_VELHA_S)

    def test_push_que_estoura_o_prazo_sobe_os_objetos_por_uma_branch_de_transito_uma_vez_so(self):
        lancados = []
        original_git, original_popen = base.git, sync._popen_segundo_plano
        base.git = lambda repo, *args, **kw: None if args[0] == "push" else original_git(repo, *args, **kw)
        sync._popen_segundo_plano = lambda args: lancados.append(args) or os.getpid()
        try:
            self.assertFalse(sync.enviar("periodico", HOST))
            self.assertFalse(sync.enviar("periodico", HOST))
        finally:
            base.git, sync._popen_segundo_plano = original_git, original_popen
        self.assertEqual(len(lancados), 1, "um envio de trânsito por vez")
        self.assertEqual(lancados[0][-3:], ["push", "origin", f"+HEAD:refs/heads/transit/{HOST}"])

    def test_depois_do_push_bom_a_branch_de_transito_e_apagada(self):
        sh("git", "push", "-q", "origin", f"HEAD:refs/heads/transit/{HOST}", cwd=self.repo)
        base._gravar_json(sync.TRANSITO_FILE, {"pid": 0, "quando": 0})
        self.escrever(self.repo, "brain/skills/x/scripts/b.py", "y = 1\n")
        self.commit(self.repo, "auto-sync from PC-TESTE (periodico)")
        self.assertTrue(sync.enviar("periodico", HOST))
        self.assertNotIn("transit", sh("git", "branch", "--list", cwd=self.origem))
        self.assertFalse(sync.TRANSITO_FILE.exists())


class CondensarPendentes(ComOrigem):
    """PC que ficou dias sem enviar: centenas de commits locais, cada um com mais uma versão inteira das
    mesmas conversas (13/11/2026: 471 commits = 6,2 GB a enviar, acima dos 2 GB que o GitHub aceita num push;
    condensados num commit só, com a mesma árvore, 228 MB)."""

    def acumular(self, n, assunto="auto-sync from PC-TESTE (periodico)"):
        for _ in range(n):
            self.linhas = getattr(self, "linhas", 1) + 1  # a conversa cresce uma linha por commit
            self.escrever(self.repo, "brain/conversations/p/c1.jsonl", "".join(f"linha {k}\n" for k in range(self.linhas)))
            self.commit(self.repo, assunto)

    def pendentes(self):
        return int(sh("git", "rev-list", "--count", "origin/main..HEAD", cwd=self.repo))

    def test_muitos_commits_locais_viram_um_com_a_mesma_arvore(self):
        self.acumular(sync.LIMITE_CONDENSAR + 5)
        self.outro_publica("brain/skills/x/scripts/a.py", "x = 2\n")
        self.assertTrue(sync.mesclar(HOST, base.Resumo()))
        arvore = sh("git", "rev-parse", "HEAD^{tree}", cwd=self.repo)
        self.escrever(self.repo, "README.md", self.ler("README.md") + "pendente\n")

        self.assertTrue(sync.condensar_pendentes(HOST))

        self.assertEqual(self.pendentes(), 1)
        self.assertEqual(sh("git", "rev-parse", "HEAD^{tree}", cwd=self.repo), arvore)
        self.assertEqual(sh("git", "rev-parse", "HEAD~1", cwd=self.repo), sh("git", "rev-parse", "origin/main", cwd=self.repo))
        self.assertTrue(self.ler("README.md").endswith("pendente\n"), "edição pendente fora de brain/ fica como estava")
        self.assertTrue(sync.enviar("periodico", HOST))
        self.assertEqual(sh("git", "show", "main:brain/conversations/p/c1.jsonl", cwd=self.origem).count("linha"),
                         sync.LIMITE_CONDENSAR + 6)

    def test_poucos_commits_ficam_como_estao(self):
        self.acumular(3)
        self.assertFalse(sync.condensar_pendentes(HOST))
        self.assertEqual(self.pendentes(), 3)

    def test_commit_feito_a_mao_no_meio_nao_e_condensado(self):
        self.acumular(sync.LIMITE_CONDENSAR)
        self.acumular(1, assunto="sync: corrige uma coisa a mao")
        self.acumular(5)
        self.assertFalse(sync.condensar_pendentes(HOST))
        self.assertEqual(self.pendentes(), sync.LIMITE_CONDENSAR + 6)

    def test_sem_a_master_remota_dentro_do_head_nao_condensa(self):
        self.acumular(sync.LIMITE_CONDENSAR + 1)
        self.outro_publica("brain/skills/x/scripts/a.py", "x = 2\n")  # ainda não juntado aqui
        self.assertFalse(sync.condensar_pendentes(HOST), "condensar sobre a main sem tê-la juntado desfaria o trabalho dos outros PCs")
        self.assertEqual(self.pendentes(), sync.LIMITE_CONDENSAR + 1)

    def test_passo_central_condensa_antes_de_enviar(self):
        self.acumular(sync.LIMITE_CONDENSAR + 2)
        self.outro_publica("brain/skills/x/scripts/a.py", "x = 2\n")
        antes = int(sh("git", "rev-list", "--count", "main", cwd=self.origem))
        ok, erro = sync.passo_central("periodico", HOST, base.Resumo())
        self.assertTrue(ok, erro)
        self.assertEqual(int(sh("git", "rev-list", "--count", "main", cwd=self.origem)), antes + 1)
        self.assertEqual(sh("git", "show", "main:brain/skills/x/scripts/a.py", cwd=self.origem), "x = 2\n")


class GravarJsonComArquivoOcupado(unittest.TestCase):
    """Duas sessões gravando o estado no mesmo instante: o os.replace dá 'Acesso negado' no Windows."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self._replace, self._dormir = os.replace, base._dormir
        base._dormir = lambda s: None

    def tearDown(self):
        os.replace, base._dormir = self._replace, self._dormir
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_tenta_de_novo_e_grava(self):
        falhas = [PermissionError(5, "Acesso negado"), PermissionError(5, "Acesso negado")]

        def replace(a, b):
            if falhas:
                raise falhas.pop()
            return self._replace(a, b)
        os.replace = replace
        f = self.tmp / "estado.json"
        base._gravar_json(f, {"a": 1})
        self.assertEqual(json.loads(f.read_text(encoding="utf-8")), {"a": 1})

    def test_desiste_com_o_erro_original_e_nao_deixa_temporario(self):
        def replace(a, b):
            raise PermissionError(5, "Acesso negado")
        os.replace = replace
        f = self.tmp / "estado.json"
        with self.assertRaises(PermissionError):
            base._gravar_json(f, {"a": 1})
        self.assertEqual(list(self.tmp.iterdir()), [])


if __name__ == "__main__":
    unittest.main()
