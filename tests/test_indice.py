"""Conversas só no índice do git (indice.py, 02/12/2026): cada conversa existia duas vezes no PC (~/.claude e
brain/conversations no clone). Com o sparse-checkout elas ficam só no .git do clone, e o sync lê e grava no índice.
Cada teste usa um "GitHub" (repo nu) e clones descartáveis.
Rodar na raiz do repo: python -I -m unittest discover -s tests -v"""
import _isolar  # noqa: F401  (antes de importar o sync)
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import autorreparo  # noqa: E402
import base  # noqa: E402
import cerebro  # noqa: E402
import indice  # noqa: E402
import partes  # noqa: E402
import sync  # noqa: E402

HOST = "PC-TESTE"
CONV = "brain/conversations/home-workspace"


def sh(*cmd, cwd):
    r = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if r.returncode != 0:
        raise AssertionError(f"{cmd}: {r.stdout} {r.stderr}")
    return r.stdout


class ComOrigem(unittest.TestCase):
    def setUp(self):
        indice.esquecer_registro()
        self._parte = partes.PARTE_BYTES
        self.tmp = Path(tempfile.mkdtemp())
        self.origem = self.tmp / "origem.git"
        sh("git", "init", "-q", "--bare", "-b", "main", str(self.origem), cwd=self.tmp)
        self.repo = self._clone("aqui")
        self.escrever(self.repo, ".gitattributes", "* -text\n")
        self.escrever(self.repo, "brain/skills/x/SKILL.md", "skill\n")
        self.escrever(self.repo, f"{CONV}/c1.jsonl", "linha 1\n")
        self.commit(self.repo, "inicio")
        sh("git", "push", "-q", "origin", "HEAD:main", cwd=self.repo)
        self.outro = self._clone("outro")
        self.home = self.tmp / "home"
        (self.home / ".claude" / "projects").mkdir(parents=True)
        self.logs = []

    def tearDown(self):
        partes.PARTE_BYTES = self._parte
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
        p.write_bytes(texto.encode() if isinstance(texto, str) else texto)
        return p

    def commit(self, repo, msg):
        sh("git", "add", "-A", cwd=repo)
        sh("git", "commit", "-q", "-m", msg, cwd=repo)

    def ligar(self, repo):
        self.assertTrue(indice.garantir(repo, log=self.logs.append))
        return indice.registrar(repo)

    def no_indice(self, repo, rel):
        r = subprocess.run(["git", "-C", str(repo), "show", f":0:{rel}"], capture_output=True)
        return r.stdout if r.returncode == 0 else None

    def conversas_no_disco(self, repo):
        pasta = Path(repo) / "brain" / "conversations"
        return sorted(p.relative_to(repo).as_posix() for p in pasta.rglob("*") if p.is_file()) if pasta.is_dir() else []


class LigarModo(ComOrigem):
    def test_liga_tira_do_disco_e_mantem_no_indice_e_no_commit(self):
        self.ligar(self.repo)
        self.assertEqual(self.conversas_no_disco(self.repo), [])
        self.assertEqual(self.no_indice(self.repo, f"{CONV}/c1.jsonl"), b"linha 1\n")
        self.assertTrue((self.repo / "brain" / "skills" / "x" / "SKILL.md").is_file())   # o resto fica no disco
        sh("git", "add", "-A", "--", *base.pathspec_sem_conversas(self.repo), cwd=self.repo)
        self.assertEqual(sh("git", "status", "--porcelain", cwd=self.repo), "")         # nada parece apagado

    def test_add_do_sync_nunca_encena_apagar_conversa_mesmo_sem_sparse(self):
        """Trava de segurança: se o índice perder a marca skip-worktree (reset, reclone, git de fora) e o padrão
        do sparse sumir, um `add -A` comum encenaria o apagamento de todas as conversas; o do sync não as vê."""
        self.ligar(self.repo)
        (self.repo / ".git" / "info" / "sparse-checkout").write_text("/*\n", encoding="utf-8")
        sh("git", "update-index", "--no-skip-worktree", "--", f"{CONV}/c1.jsonl", cwd=self.repo)
        # o risco existe: sem a trava, um add comum encenaria o apagamento
        self.assertIn("remove", sh("git", "add", "-A", "--dry-run", "--", "brain", cwd=self.repo))
        indice.esquecer_registro()
        indice._ativos[str(self.repo.resolve())] = indice.Indice(self.repo)   # o processo ainda acha que está ativo
        sh("git", "add", "-A", "--", *base.pathspec_sem_conversas(self.repo), cwd=self.repo)
        self.assertNotIn("brain/conversations", sh("git", "diff", "--cached", "--name-only", cwd=self.repo))

    def test_idempotente_e_conversa_suja_adia(self):
        self.escrever(self.repo, f"{CONV}/c1.jsonl", "linha 1\nnao commitada\n")
        self.assertFalse(indice.garantir(self.repo, log=self.logs.append))
        self.assertTrue((self.repo / CONV / "c1.jsonl").is_file())     # nada se perde
        self.commit(self.repo, "pendente")
        self.assertTrue(indice.garantir(self.repo, log=self.logs.append))
        self.assertTrue(indice.garantir(self.repo, log=self.logs.append))
        self.assertEqual(self.conversas_no_disco(self.repo), [])

    def test_git_antigo_segue_com_copia_em_disco(self):
        orig = indice.versao_git
        indice.versao_git = lambda: (2, 30)
        try:
            self.assertFalse(indice.garantir(self.repo, log=self.logs.append))
        finally:
            indice.versao_git = orig
        self.assertTrue((self.repo / CONV / "c1.jsonl").is_file())
        self.assertIsNone(indice.registrar(self.repo))

    def test_cache_de_hash_convertido_ao_ligar(self):
        f = self.home / ".claude" / ".sync-hashcache.json"
        st = (self.repo / CONV / "c1.jsonl").stat()
        f.write_text(json.dumps({f"R:{CONV}/c1.jsonl": [[[st.st_size, st.st_mtime_ns]], "h-antigo"]}), encoding="utf-8")
        self.assertTrue(indice.garantir(self.repo, log=self.logs.append, arquivo_cache=f))
        novo = json.loads(f.read_text(encoding="utf-8"))[f"R:{CONV}/c1.jsonl"]
        self.assertEqual(novo, [["idx", [indice.blob_id(b"linha 1\n")]], "h-antigo"])


class PartesNoIndice(ComOrigem):
    def test_grava_le_mede_e_remove_com_partes(self):
        self.ligar(self.repo)
        partes.PARTE_BYTES = 10
        src = self.escrever(self.home, "a.jsonl", "0123456789abcdefghij12")
        logico = self.repo / CONV / "a.jsonl"
        partes.gravar_no_repo(src, logico)
        self.assertEqual(self.conversas_no_disco(self.repo), [])
        self.assertEqual(indice.registrar(self.repo).fisicos(f"{CONV}/a.jsonl"),
                         [f"{CONV}/a.jsonl.parte-001", f"{CONV}/a.jsonl.parte-002", f"{CONV}/a.jsonl.parte-003"])
        self.assertTrue(partes.existe(logico))
        self.assertEqual(partes.tamanho(logico), 22)
        self.assertEqual(partes.sha1(logico), partes.sha1(src))
        volta = self.home / "volta.jsonl"
        partes.gravar_no_local(logico, volta)
        self.assertEqual(volta.read_bytes(), src.read_bytes())
        partes.remover(logico)
        self.assertFalse(partes.existe(logico))

    def test_crescer_no_fim_muda_so_a_ultima_parte(self):
        ix = self.ligar(self.repo)
        partes.PARTE_BYTES = 10
        src = self.escrever(self.home, "a.jsonl", "x" * 25)
        partes.gravar_no_repo(src, self.repo / CONV / "a.jsonl")
        antes = dict(ix.oids())
        with open(src, "ab") as f:
            f.write(b"y")
        partes.gravar_no_repo(src, self.repo / CONV / "a.jsonl")
        mudaram = sorted(k for k, v in ix.oids().items() if antes.get(k) != v)
        self.assertEqual(mudaram, [f"{CONV}/a.jsonl.parte-003"])

    def test_voltar_abaixo_do_limite_tira_as_partes(self):
        ix = self.ligar(self.repo)
        partes.PARTE_BYTES = 10
        src = self.escrever(self.home, "a.jsonl", "x" * 25)
        partes.gravar_no_repo(src, self.repo / CONV / "a.jsonl")
        src.write_bytes(b"curto")
        partes.gravar_no_repo(src, self.repo / CONV / "a.jsonl")
        self.assertEqual(ix.fisicos(f"{CONV}/a.jsonl"), [f"{CONV}/a.jsonl"])
        self.assertEqual(self.no_indice(self.repo, f"{CONV}/a.jsonl"), b"curto")

    def test_mapa_repo_enxerga_as_conversas_do_indice(self):
        self.ligar(self.repo)
        partes.PARTE_BYTES = 10
        src = self.escrever(self.home, "b.jsonl", "x" * 25)
        partes.gravar_no_repo(src, self.repo / CONV / "b.jsonl")
        mapa = cerebro.mapa_repo(cerebro.Ctx(self.home, self.repo))
        self.assertEqual(mapa[f"{CONV}/b.jsonl"], "conversa")
        self.assertEqual(mapa[f"{CONV}/c1.jsonl"], "conversa")
        self.assertEqual(mapa["brain/skills/x/SKILL.md"], "normal")
        self.assertNotIn(f"{CONV}/b.jsonl.parte-001", mapa)


class MergeEntrePCs(ComOrigem):
    def _preparar_sync(self):
        self._orig = {n: getattr(sync, n) for n in ("REPO", "AVISOS_FILE", "FALHAS_FILE", "log", "criar_ctx")}
        sync.REPO = self.repo
        sync.AVISOS_FILE = self.home / ".claude" / ".sync-avisos.json"
        sync.FALHAS_FILE = self.home / ".claude" / ".sync-falhas.json"
        sync.log = self.logs.append
        sync.criar_ctx = lambda: cerebro.Ctx(self.home, self.repo, homes_extra=[str(self.home)])
        self.addCleanup(lambda: [setattr(sync, n, v) for n, v in self._orig.items()])

    def test_merge_sem_conflito_traz_conversa_sem_escrever_no_disco(self):
        self.ligar(self.repo)
        self._preparar_sync()
        self.escrever(self.outro, f"{CONV}/nova.jsonl", "do outro PC\n")
        self.commit(self.outro, "auto-sync from OUTRO (periodico)")
        sh("git", "push", "-q", "origin", "HEAD:main", cwd=self.outro)
        sh("git", "fetch", "-q", "origin", cwd=self.repo)
        self.assertTrue(sync.mesclar(HOST, base.Resumo()))
        self.assertEqual(self.conversas_no_disco(self.repo), [])
        self.assertEqual(b"".join(partes.ler_blocos(self.repo / CONV / "nova.jsonl")), b"do outro PC\n")

    def test_conflito_de_conversa_fica_a_maior_e_nada_sobra_no_disco(self):
        self.ligar(self.repo)
        self._preparar_sync()
        src = self.escrever(self.home, "c1.jsonl", "linha 1\ndeste PC, bem mais comprida\n")
        partes.gravar_no_repo(src, self.repo / CONV / "c1.jsonl")
        sh("git", "commit", "-q", "-m", "auto-sync from PC-TESTE (periodico)", cwd=self.repo)
        self.escrever(self.outro, f"{CONV}/c1.jsonl", "linha 1\noutro\n")
        self.commit(self.outro, "auto-sync from OUTRO (periodico)")
        sh("git", "push", "-q", "origin", "HEAD:main", cwd=self.outro)
        sh("git", "fetch", "-q", "origin", cwd=self.repo)
        self.assertTrue(sync.mesclar(HOST, base.Resumo()))
        self.assertEqual(self.no_indice(self.repo, f"{CONV}/c1.jsonl"), b"linha 1\ndeste PC, bem mais comprida\n")
        self.assertEqual(self.conversas_no_disco(self.repo), [])
        self.assertEqual(sh("git", "diff", "--name-only", "--diff-filter=U", cwd=self.repo), "")
        self.assertIn("Merge", sh("git", "log", "-1", "--format=%s", cwd=self.repo))
        self.assertEqual(sh("git", "status", "--porcelain", "--untracked-files=no", cwd=self.repo), "")

    def test_esquecer_conversa_tira_todas_as_partes_do_repo(self):
        self.ligar(self.repo)
        self._preparar_sync()
        partes.PARTE_BYTES = 10
        src = self.escrever(self.home, "sid-123.jsonl", "x" * 25)
        partes.gravar_no_repo(src, self.repo / CONV / "sid-123.jsonl")
        self.assertEqual(sync.esquecer_conversa("sid-123"), 3)
        self.assertFalse(partes.existe(self.repo / CONV / "sid-123.jsonl"))
        self.assertTrue(partes.existe(self.repo / CONV / "c1.jsonl"))
        self.assertTrue(src.is_file())                 # o PC não perde nada
        with self.assertRaises(SystemExit):
            sync.esquecer_conversa("../../etc")


class Reclone(ComOrigem):
    def test_reclone_mantem_modo_indice_e_nao_apaga_conversa(self):
        self.ligar(self.repo)
        avisos = []
        self.assertTrue(autorreparo.reclonar(self.repo, log=avisos.append))
        indice.esquecer_registro()
        self.assertTrue(indice.configurado(self.repo))
        self.assertEqual(self.conversas_no_disco(self.repo), [])
        sh("git", "add", "-A", "--", *base.pathspec_sem_conversas(self.repo), cwd=self.repo)
        self.assertEqual(sh("git", "status", "--porcelain", cwd=self.repo), "")
        self.assertEqual(self.no_indice(self.repo, f"{CONV}/c1.jsonl"), b"linha 1\n")
        for linha in avisos:
            if "git-corrompido" in linha:
                shutil.rmtree(Path(linha.split("ficou em ")[1].rstrip(")")).parent, ignore_errors=True)

    def test_parte_corrompida_tem_candidato_no_trecho_certo_do_arquivo_local(self):
        partes.PARTE_BYTES = 10
        proj = self.home / ".claude" / "projects" / "C--Users-x-workspace"
        self.escrever(proj, "s.jsonl", "0123456789abcdefghijKL")
        cands = autorreparo._candidatos(self.repo, self.home / ".claude", f"{CONV}/s.jsonl.parte-002")
        self.assertEqual(cands, [(proj / "s.jsonl", 10)])
        oid = indice.blob_id(b"abcdefghij")
        self.assertEqual(autorreparo._prefixo_que_bate(oid, "blob", 10, cands), b"abcdefghij")


if __name__ == "__main__":
    unittest.main()
