"""Autorreparo do repo de sync (21/10/2026): num PC com RAM instável (telas azuis) 14 objetos soltos
corromperam; todo fetch falhava ("fetch-pack: invalid index-pack output") e deixava um tmp_pack_* de
~200 MB a cada 10 min, até a .git chegar a 25 GB. Os objetos eram versões antigas de .jsonl de conversa,
que só crescem no fim: dá para reconstruí-los cortando o arquivo atual no tamanho do cabeçalho."""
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
import autorreparo  # noqa: E402


def git(repo, *args, entrada=None):
    r = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, input=entrada)
    return r


def novo_repo(raiz):
    raiz.mkdir(parents=True)
    git(raiz, "init", "-q", "-b", "main")
    git(raiz, "config", "user.email", "t@t")
    git(raiz, "config", "user.name", "t")
    git(raiz, "config", "gc.auto", "0")
    git(raiz, "config", "core.autocrlf", "false")
    return raiz


def commitar(repo, rel, conteudo):
    f = repo / rel
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_bytes(conteudo)
    git(repo, "add", "--", rel)
    git(repo, "commit", "-q", "-m", f"v {len(conteudo)}")
    return git(repo, "rev-parse", f"HEAD:{rel}").stdout.decode().strip()


def corromper(repo, oid):
    """Estraga o meio do objeto solto e preserva o começo (o cabeçalho zlib continua legível)."""
    p = repo / ".git" / "objects" / oid[:2] / oid[2:]
    os.chmod(p, 0o666)
    b = bytearray(p.read_bytes())
    for i in range(len(b) // 2, len(b) - 4):
        b[i] ^= 0x5A
    p.write_bytes(bytes(b))


def fsck_ok(repo):
    return git(repo, "fsck", "--full", "--no-dangling").returncode == 0


def linhas(n, ini=0):
    return b"".join(b'{"i": %d, "texto": "%s"}\n' % (i, b"x" * 300) for i in range(ini, ini + n))


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.repo = novo_repo(self.tmp / "repo")
        self.home = self.tmp / "claude"
        (self.home / "projects").mkdir(parents=True)
        self.logs = []

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def reparar(self):
        return autorreparo.reparar(self.repo, self.home, log=self.logs.append, gc=False, remoto=False)


class TmpPacks(Base):
    def test_apaga_tmp_pack_velho_e_mantem_o_recente(self):
        pack = self.repo / ".git" / "objects" / "pack"
        pack.mkdir(parents=True, exist_ok=True)
        velho, novo = pack / "tmp_pack_velho", pack / "tmp_pack_novo"
        velho.write_bytes(b"x" * 10)
        novo.write_bytes(b"y" * 10)
        uma_hora_atras = time.time() - 3600
        os.utime(velho, (uma_hora_atras, uma_hora_atras))
        self.assertEqual(autorreparo.limpar_tmp_packs(self.repo), 1)
        self.assertFalse(velho.exists())
        self.assertTrue(novo.exists())


class Compactacao(Base):
    """Objetos soltos nunca eram empacotados: o gc automático do git só age com 6.700 deles, e cada
    versão de conversa é um solto inteiro. Em 04/11/2026 a .git chegou a 32 GB (28 GB soltos)."""

    def _soltos(self):
        return autorreparo.contar_soltos(self.repo)

    def test_compacta_quando_passa_do_limite_e_nao_perde_nada(self):
        for i in range(5):
            commitar(self.repo, "brain/conversations/a.jsonl", linhas(50 + i * 10))
        n, _ = self._soltos()
        self.assertGreaterEqual(n, 10)
        r = autorreparo.compactar_se_preciso(self.repo, limite_kib=10**9, limite_n=5)
        self.assertEqual(r, (n, r[1]))
        self.assertEqual(self._soltos()[0], 0)
        self.assertTrue(fsck_ok(self.repo))
        log = git(self.repo, "log", "--oneline").stdout.decode().splitlines()
        self.assertEqual(len(log), 5)

    def test_abaixo_do_limite_nao_roda_gc(self):
        commitar(self.repo, "a.txt", b"oi\n")
        antes = self._soltos()
        self.assertIsNone(autorreparo.compactar_se_preciso(self.repo, limite_kib=10**9, limite_n=10**6))
        self.assertEqual(self._soltos(), antes)

    def test_limite_por_tamanho(self):
        commitar(self.repo, "grande.bin", os.urandom(300 * 1024))
        r = autorreparo.compactar_se_preciso(self.repo, limite_kib=100, limite_n=10**6)
        self.assertIsNotNone(r)
        self.assertEqual(self._soltos()[0], 0)

    def test_repo_inexistente_nao_quebra(self):
        self.assertIsNone(autorreparo.compactar_se_preciso(self.tmp / "nao-existe"))

    def test_sync_so_compacta_na_rodada_periodica(self):
        import sync
        chamadas = []
        orig = (autorreparo.compactar_se_preciso, sync.REPO)
        try:
            sync.REPO = self.repo
            autorreparo.compactar_se_preciso = lambda repo, **k: chamadas.append(repo) or (2000, 3 * 1024 * 1024)
            for label in ("session-start", "session-end", "manual", "autorreparo"):
                self.assertIsNone(sync.compactar_repo(label))
            self.assertEqual(chamadas, [])
            self.assertEqual(sync.compactar_repo("periodico"), (2000, 3 * 1024 * 1024))
            self.assertEqual(chamadas, [self.repo])
        finally:
            autorreparo.compactar_se_preciso, sync.REPO = orig


class Sinal(unittest.TestCase):
    def test_reconhece_as_mensagens_de_corrupcao_do_git(self):
        for msg in ["fatal: loose object 3dc6 (stored in .git/objects/3d/c6) is corrupt",
                    "error: inflate: data stream error (incorrect data check)",
                    "fatal: fetch-pack: invalid index-pack output",
                    "error: corrupt loose object '3dc62f95ac0c77e7be70e1d40305350be5f45f43'"]:
            self.assertTrue(autorreparo.sinal_de_corrupcao(msg), msg)

    def test_falta_de_rede_nao_e_corrupcao(self):
        self.assertFalse(autorreparo.sinal_de_corrupcao("fatal: unable to access 'https://github.com/x': Could not resolve host"))
        self.assertFalse(autorreparo.sinal_de_corrupcao(""))


class Reparo(Base):
    rel = "brain/conversations/home-workspace/abc.jsonl"

    def test_repara_versao_antiga_do_jsonl_pelo_arquivo_atual_do_repo(self):
        v1 = linhas(200)
        oid = commitar(self.repo, self.rel, v1)
        commitar(self.repo, self.rel, v1 + linhas(50, 200))
        corromper(self.repo, oid)
        self.assertFalse(fsck_ok(self.repo))
        r = self.reparar()
        self.assertEqual(r["reparados"], [oid])
        self.assertTrue(fsck_ok(self.repo))
        self.assertEqual(git(self.repo, "cat-file", "blob", oid).stdout, v1)

    def test_repara_pela_copia_viva_em_claude_projects(self):
        v1 = linhas(200)
        oid = commitar(self.repo, self.rel, v1)
        atual = v1 + linhas(80, 200)
        viva = self.home / "projects" / "C--Users-x-workspace" / "abc.jsonl"
        viva.parent.mkdir(parents=True)
        viva.write_bytes(atual)
        (self.repo / self.rel).write_bytes(b"outra coisa\n")   # a cópia do repo não serve
        corromper(self.repo, oid)
        r = self.reparar()
        self.assertEqual(r["reparados"], [oid])
        self.assertTrue(fsck_ok(self.repo))

    def test_remove_objeto_corrompido_que_nenhum_commit_usa(self):
        commitar(self.repo, self.rel, linhas(5))
        solto = git(self.repo, "hash-object", "-w", "--stdin", entrada=linhas(300, 1000)).stdout.decode().strip()
        corromper(self.repo, solto)
        r = self.reparar()
        self.assertEqual(r["removidos"], [solto])
        self.assertTrue(fsck_ok(self.repo))

    def test_sem_copia_so_relata_e_nao_apaga(self):
        oid = commitar(self.repo, self.rel, linhas(200))
        commitar(self.repo, self.rel, b"reescrito do zero\n" + linhas(10, 900))
        corromper(self.repo, oid)
        r = self.reparar()
        self.assertEqual(r["sem_copia"], [oid])
        self.assertTrue((self.repo / ".git" / "objects" / oid[:2] / oid[2:]).exists())

    def test_repo_saudavel_nao_faz_nada(self):
        commitar(self.repo, self.rel, linhas(10))
        r = self.reparar()
        self.assertEqual((r["reparados"], r["removidos"], r["sem_copia"]), ([], [], []))


def corromper_pack(repo):
    """Estraga o meio do maior pack (22/10/2026: o gc do reparo gravou um pack de 650 MB já ruim)."""
    pack = max((repo / ".git" / "objects" / "pack").glob("*.pack"), key=lambda p: p.stat().st_size)
    os.chmod(pack, 0o666)
    b = bytearray(pack.read_bytes())
    for i in range(len(b) // 3, 2 * len(b) // 3):
        b[i] ^= 0x5A
    pack.write_bytes(bytes(b))


class PackCorrompido(unittest.TestCase):
    """Pack corrompido não tem conserto objeto a objeto: um objeto-base ruim estraga a cadeia de
    deltas inteira (170 blobs em 22/10). O que vale está no GitHub (já enviado) e na árvore de
    trabalho (o que este PC ainda não enviou): troca-se a .git por um clone novo."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.origem = self.tmp / "origem.git"
        git(self.tmp, "init", "-q", "--bare", "-b", "main", str(self.origem))
        self.outro = self._clonar("outro")
        commitar(self.outro, "a.txt", linhas(400))
        commitar(self.outro, "b.txt", linhas(400, 5000))
        commitar(self.outro, "conflito.txt", b"base\n")
        git(self.outro, "push", "-q", "origin", "HEAD:main")
        self.repo = self._clonar("repo")
        # este PC: commit que não subiu (push falhando) + arquivo ainda sem commit
        commitar(self.repo, "a.txt", linhas(400) + b"local\n")
        commitar(self.repo, "conflito.txt", b"local\n")
        (self.repo / "novo.txt").write_bytes(b"sem commit\n")
        # o outro PC sobe mudanças depois do último fetch deste
        commitar(self.outro, "b.txt", linhas(400, 5000) + b"remoto\n")
        commitar(self.outro, "conflito.txt", b"remoto\n")
        git(self.outro, "push", "-q", "origin", "HEAD:main")
        git(self.repo, "repack", "-adq")
        corromper_pack(self.repo)
        self.home = self.tmp / "claude"
        (self.home / "projects").mkdir(parents=True)
        self.logs = []

    def _clonar(self, nome):
        destino = self.tmp / nome
        git(self.tmp, "-c", "core.autocrlf=false", "clone", "-q", str(self.origem), str(destino))
        for k, v in (("user.email", "t@t"), ("user.name", "t"), ("gc.auto", "0"), ("core.autocrlf", "false")):
            git(destino, "config", k, v)
        return destino

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_reclona_e_preserva_o_que_so_existe_neste_pc(self):
        self.assertFalse(fsck_ok(self.repo))
        r = autorreparo.reparar(self.repo, self.home, log=self.logs.append, gc=False, remoto=True)
        self.assertTrue(r["reclonado"], self.logs)
        self.assertTrue(fsck_ok(self.repo))
        topo = git(self.repo, "rev-parse", "origin/main").stdout
        self.assertEqual(git(self.repo, "rev-parse", "HEAD").stdout, topo)
        # o que este PC não tinha enviado continua na árvore, para o sync commitar
        self.assertTrue((self.repo / "a.txt").read_bytes().endswith(b"local\n"))
        self.assertEqual((self.repo / "novo.txt").read_bytes(), b"sem commit\n")
        # a mudança do outro PC não é revertida
        self.assertTrue((self.repo / "b.txt").read_bytes().endswith(b"remoto\n"))
        # mexido nos dois lados: fica o local e a versão remota vai para conflitos/
        self.assertEqual((self.repo / "conflito.txt").read_bytes(), b"local\n")
        guardada = list((self.repo / "brain" / "conflicts").rglob("conflito.txt"))
        self.assertEqual([p.read_bytes() for p in guardada], [b"remoto\n"])
        self.assertEqual(git(self.repo, "config", "user.name").stdout.strip(), b"t")

    def test_sem_remoto_nao_reclona(self):
        r = autorreparo.reparar(self.repo, self.home, log=self.logs.append, gc=False, remoto=False)
        self.assertFalse(r["reclonado"])


class NoSync(Base):
    def test_buscar_aciona_o_reparo_quando_o_fetch_acusa_corrupcao(self):
        import sync
        chamadas = []
        orig = (sync.base.git, autorreparo.reparar, sync.REPO)
        falha = subprocess.CompletedProcess([], 128, "", "fatal: fetch-pack: invalid index-pack output")
        try:
            sync.REPO = self.repo
            sync.base.git = lambda *a, **k: falha
            autorreparo.reparar = lambda *a, **k: chamadas.append(a) or {"reparados": [], "removidos": [], "sem_copia": []}
            sync.buscar(timeout=5)
        finally:
            sync.base.git, autorreparo.reparar, sync.REPO = orig
        self.assertEqual(len(chamadas), 1)

    def test_push_e_repetido_depois_de_reparo_direto(self):
        # 22/10/2026: cada rodada gravava um blob novo (conversa grande) e a RAM o corrompia; o
        # push falhava, o reparo vinha depois e a rodada seguinte já tinha outro objeto ruim.
        import sync
        pushes = []

        def git_falso(repo, *args, **k):
            if args[:1] == ("push",):
                pushes.append(args)
                ok = len(pushes) > 1
                return subprocess.CompletedProcess([], 0 if ok else 1, "", "" if ok else "error: object abc is corrupt")
            return subprocess.CompletedProcess([], 0, "", "")
        orig = (sync.base.git, sync.acionar_reparo)
        try:
            sync.base.git = git_falso
            sync.acionar_reparo = lambda: True
            self.assertTrue(sync.enviar("teste", "pc-teste"))
        finally:
            sync.base.git, sync.acionar_reparo = orig
        self.assertEqual(len(pushes), 2)

    def test_no_hook_de_conversa_o_reparo_vai_para_segundo_plano(self):
        # 22/10/2026: o fsck do reparo levava ~3 min dentro do SessionStart, o hook era morto e
        # nenhum aviso (conversas de outro PC, conflitos, skill derivada) chegava ao Claude.
        import sync
        chamadas, disparos = [], []
        orig = (sync.base.git, autorreparo.reparar, sync.REPO, sync._popen_segundo_plano, sync.REPARO_SEGUNDO_PLANO)
        falha = subprocess.CompletedProcess([], 128, "", "fatal: fetch-pack: invalid index-pack output")
        try:
            sync.REPO = self.repo
            sync.base.git = lambda *a, **k: falha
            autorreparo.reparar = lambda *a, **k: chamadas.append(a) or {"reparados": [], "removidos": [], "sem_copia": []}
            sync._popen_segundo_plano = lambda args: disparos.append(args)
            sync.REPARO_SEGUNDO_PLANO = True
            sync.buscar(timeout=5)
        finally:
            (sync.base.git, autorreparo.reparar, sync.REPO, sync._popen_segundo_plano, sync.REPARO_SEGUNDO_PLANO) = orig
        self.assertEqual(chamadas, [])
        self.assertEqual(len(disparos), 1)
        self.assertEqual(disparos[0][-1], "autorreparo")


if __name__ == "__main__":
    unittest.main()
