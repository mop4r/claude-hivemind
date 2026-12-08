"""Nucleo do sync: brain/, tres vias, partes, chaves de projeto entre sistemas, areas, setup do PC.
Rodar na raiz do repo: python -I -m unittest discover -s tests -v"""
import _isolar  # noqa: F401  (antes de importar o sync)
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import base  # noqa: E402
import cerebro  # noqa: E402
import partes  # noqa: E402
import setup_pc  # noqa: E402

HOST = "PC-TESTE"
PY = r"C:\Py\python.exe"


def sh(*cmd, cwd):
    r = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True)
    if r.returncode != 0:
        raise AssertionError(f"{cmd}: {r.stdout} {r.stderr}")
    return r.stdout


class Base(unittest.TestCase):
    usuario = "Ana Silva"

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.home = self.tmp / "Users" / self.usuario
        (self.home / ".claude" / "projects").mkdir(parents=True)
        self.repo = self.tmp / "repo"
        self.repo.mkdir()
        sh("git", "init", "-q", "-b", "main", cwd=self.repo)
        sh("git", "config", "user.email", "t@t", cwd=self.repo)
        sh("git", "config", "user.name", HOST, cwd=self.repo)
        sh("git", "config", "core.autocrlf", "false", cwd=self.repo)
        (self.repo / ".gitattributes").write_text("* -text\n", encoding="utf-8")
        sh("git", "add", "-A", cwd=self.repo)
        sh("git", "commit", "-q", "-m", "inicio", cwd=self.repo)
        self.ctx = cerebro.Ctx(self.home, self.repo, homes_extra=[str(self.home)])
        self.logs = []
        self._parte_original = partes.PARTE_BYTES

    def tearDown(self):
        partes.PARTE_BYTES = self._parte_original
        shutil.rmtree(self.tmp, ignore_errors=True)

    def log(self, msg):
        self.logs.append(msg)

    def local(self, rel, texto=None, mtime=None):
        p = self.home / rel
        if texto is not None:
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(texto.encode() if isinstance(texto, str) else texto)
            if mtime is not None:
                os.utime(p, (mtime, mtime))
        return p

    def repo_arq(self, rel, texto=None, commit=None, quando=None):
        p = self.repo / rel
        if texto is not None:
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(texto.encode() if isinstance(texto, str) else texto)
        if commit:
            env = dict(os.environ)
            if quando:
                d = f"@{int(quando)} -0300"
                env.update(GIT_AUTHOR_DATE=d, GIT_COMMITTER_DATE=d)
            subprocess.run(["git", "add", "-A"], cwd=self.repo, check=True)
            subprocess.run(["git", "commit", "-q", "-m", commit], cwd=self.repo, check=True, env=env)
        return p

    def rodada(self, estado=None, ctx=None):
        ctx = ctx or self.ctx
        estado = estado or base.Estado(ctx)
        cap = base.capturar(ctx, estado, HOST)
        res = base.Resumo()
        base.refletir(ctx, estado, res)
        estado.salvar()
        return cap, res

    def ler(self, p):
        return Path(p).read_text(encoding="utf-8")


class Partes(Base):
    def test_divide_e_junta_igual(self):
        partes.PARTE_BYTES = 10
        src = self.local("a.jsonl", "x" * 35)
        partes.gravar_no_repo(src, self.repo / "c/a.jsonl")
        self.assertEqual([p.name for p in partes.partes_de(self.repo / "c/a.jsonl")],
                         ["a.jsonl.parte-001", "a.jsonl.parte-002", "a.jsonl.parte-003", "a.jsonl.parte-004"])
        self.assertFalse((self.repo / "c/a.jsonl").exists())
        dst = self.home / "volta.jsonl"
        partes.gravar_no_local(self.repo / "c/a.jsonl", dst)
        self.assertEqual(dst.read_bytes(), src.read_bytes())
        self.assertEqual(partes.sha1(self.repo / "c/a.jsonl"), partes.sha1(src))

    def test_crescer_nao_reescreve_partes_antigas(self):
        partes.PARTE_BYTES = 10
        src = self.local("a.jsonl", "0123456789abcdefghij12")
        partes.gravar_no_repo(src, self.repo / "a.jsonl")
        p1 = partes.partes_de(self.repo / "a.jsonl")[0]
        antes = p1.stat().st_mtime_ns
        # sleep proposital: o mtime (ou o arquivo do processo filho) precisa de tempo para mudar
        time.sleep(0.05)  # o mtime e o que prova "nao regravou", e precisa de tempo para mudar
        with open(src, "ab") as f:
            f.write(b"maislinhas")
        partes.gravar_no_repo(src, self.repo / "a.jsonl")
        self.assertEqual(p1.stat().st_mtime_ns, antes)
        self.assertEqual(b"".join(partes.ler_blocos(self.repo / "a.jsonl")), src.read_bytes())

    def test_rodada_com_conversa_crescendo_grava_so_a_ultima_parte_pequena(self):
        """Partes grandes faziam cada rodada regravar a conversa inteira para guardar poucos KB novos, e o
        historico do repo crescia sem fim. Acrescentar no fim tem de gravar no maximo uma parte, e pequena."""
        self.assertLessEqual(partes.PARTE_BYTES, 8 * 2**20)
        partes.PARTE_BYTES = 1000
        src = self.local("conv.jsonl", "x" * 9500)
        logico = self.repo / "conv.jsonl"
        partes.gravar_no_repo(src, logico)
        antes = {p.name: p.stat().st_mtime_ns for p in partes.partes_de(logico)}
        # sleep proposital: o mtime (ou o arquivo do processo filho) precisa de tempo para mudar
        time.sleep(0.05)
        with open(src, "ab") as f:
            f.write(b"y" * 120)
        partes.gravar_no_repo(src, logico)
        depois = {p.name: p.stat().st_mtime_ns for p in partes.partes_de(logico)}
        regravadas = [n for n in depois if antes.get(n) != depois[n]]
        self.assertEqual(regravadas, ["conv.jsonl.parte-010"])
        self.assertEqual(b"".join(partes.ler_blocos(logico)), src.read_bytes())

    def test_voltar_abaixo_do_limite_remove_partes(self):
        partes.PARTE_BYTES = 10
        src = self.local("a.jsonl", "x" * 25)
        partes.gravar_no_repo(src, self.repo / "a.jsonl")
        src.write_text("curto")
        partes.gravar_no_repo(src, self.repo / "a.jsonl")
        self.assertEqual(partes.partes_de(self.repo / "a.jsonl"), [])
        self.assertEqual(self.ler(self.repo / "a.jsonl"), "curto")


class Chaves(Base):
    def test_chaves_relativas_a_home_entre_usuarios_e_sistemas(self):
        c = cerebro.Ctx(self.home, self.repo, homes_extra=[r"C:\Users\bruno", "/home/carla", "/Users/davi"],
                        renomes={"home-velho": "home-code"})
        cod = cerebro.codificar(str(self.home))
        self.assertEqual(c.chave(cod + "-code"), "home-code")
        self.assertEqual(c.chave(cod.upper() + "-code-app"), "home-code-app")
        self.assertEqual(c.chave("C--Users-bruno-velho"), "home-code")
        self.assertEqual(c.chave("-home-carla-code-app"), "home-code-app")      # Linux
        self.assertEqual(c.chave("-Users-davi-code-app"), "home-code-app")      # macOS
        self.assertEqual(c.chave("C--Users-bruno"), "home")
        self.assertEqual(c.chave("D--dados-x"), "abs-d--dados-x")

    def test_chave_volta_para_a_pasta_que_o_claude_code_daria_em_cada_sistema(self):
        linux = cerebro.Ctx(Path("/home/carla"), self.repo)
        self.assertEqual(linux.nome_canonico("home-code-app"), "-home-carla-code-app")
        win = cerebro.Ctx(Path(r"C:\Users\Ana Silva"), self.repo)
        self.assertEqual(win.nome_canonico("home-code-app"), "C--Users-Ana-Silva-code-app")

    def test_prefixo_parecido_nao_e_home(self):
        c = cerebro.Ctx(Path(r"C:\Users\bruno"), self.repo)
        self.assertEqual(c.chave("C--Users-bruno2-x"), "abs-c--users-bruno2-x")

    def test_renomes_em_cadeia(self):
        self.assertEqual(cerebro.aplicar_renomes("home-a-sub", {"home-a": "home-b", "home-b": "home-c"}), "home-c-sub")

    def test_pastas_temporarias_nao_sincronizam(self):
        for chave in ("home-appdata-local-temp-x", "abs--tmp-y", "abs--private-var-folders-z"):
            self.assertTrue(cerebro.chave_ignorada(chave), chave)

    def test_mapa_local_e_local_de_ida_e_volta(self):
        cod = cerebro.codificar(str(self.home))
        self.local(".claude/CLAUDE.md", "g")
        self.local(".claude/skills/minha/SKILL.md", "s")
        self.local(f".claude/projects/{cod}-code/memory/MEMORY.md", "m")
        self.local(f".claude/projects/{cod}-code/abc.jsonl", "{}")
        mapa = cerebro.mapa_local(self.ctx)
        esperado = {"brain/CLAUDE.md", "brain/skills/minha/SKILL.md",
                    "brain/memory/home-code/MEMORY.md", "brain/conversations/home-code/abc.jsonl"}
        self.assertEqual(set(mapa), esperado)
        for rel, (caminho, _t) in mapa.items():
            self.assertEqual(str(cerebro.local_de(self.ctx, rel)).lower(), str(caminho).lower())

    def test_skills_ignora_synced_lixo_e_links(self):
        self.local(".claude/skills/motion/SKILL.md", "terceiro")
        self.local(".claude/skills/synced/x/SKILL.md", "claude.ai")
        self.local(".claude/skills/motion/__pycache__/a.pyc", "lixo")
        alvo = self.local("outro/skill-de-fora/SKILL.md", "de outro dono")
        link = self.home / ".claude/skills/link"
        try:
            os.symlink(alvo.parent, link, target_is_directory=True)
        except OSError:
            if os.name != "nt":
                raise
            subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(alvo.parent)], capture_output=True, check=True)
        mapa = cerebro.mapa_local(self.ctx)
        self.assertEqual({r for r in mapa if r.startswith("brain/skills/")}, {"brain/skills/motion/SKILL.md"})

    def test_rel_do_repo_que_sairia_da_pasta_nao_vira_caminho(self):
        for rel in ("brain/skills/../../segredo", "brain/memory/../x/y", "brain/memory/home-x/../../../z",
                    "brain/conversations/..%2f/a.jsonl", "brain/memory/C:/x", "brain/memory/abs-/a"):
            self.assertIsNone(cerebro.local_de(self.ctx, rel), rel)

    def test_chave_invalida_do_repo_e_ignorada(self):
        self.repo_arq("brain/memory/home-x y/MEMORY.md", "- a\n")
        self.repo_arq("brain/memory/HOME-MAIUSCULA/MEMORY.md", "- b\n")
        cap, res = self.rodada()
        self.assertEqual(list((self.home / ".claude/projects").iterdir()), [])


class Areas(Base):
    def test_area_desligada_nao_sobe_nem_recebe(self):
        ctx = cerebro.Ctx(self.home, self.repo, homes_extra=[str(self.home)],
                          areas={"conversations": False, "skills": False})
        cod = cerebro.codificar(str(self.home))
        self.local(f".claude/projects/{cod}-code/s1.jsonl", "{}\n")
        self.local(f".claude/projects/{cod}-code/memory/MEMORY.md", "- m\n")
        self.local(".claude/skills/a/SKILL.md", "a")
        self.repo_arq("brain/skills/b/SKILL.md", "b do outro pc")
        cap, res = self.rodada(ctx=ctx)
        self.assertEqual(cap.enviados, ["brain/memory/home-code/MEMORY.md"])
        self.assertFalse((self.home / ".claude/skills/b").exists())
        self.assertFalse((self.repo / "brain/conversations").exists())

    def test_pasta_extra_sincroniza_dentro_da_home(self):
        ctx = cerebro.Ctx(self.home, self.repo, extras=["notas", "code/dotfiles"])
        self.local("notas/ideias.md", "x")
        self.local("code/dotfiles/.bashrc", "y")
        self.local("code/outra/z.txt", "fora")
        cap, _ = self.rodada(ctx=ctx)
        self.assertEqual(sorted(cap.enviados), ["brain/extras/code/dotfiles/.bashrc", "brain/extras/notas/ideias.md"])

    def test_pasta_extra_invalida_e_descartada(self):
        for ruim in ("../fora", "/etc", "C:/Windows", "a//b", ".claude", ".claude/projects", ".claude-hivemind/brain",
                     "a\\b", "", None, 3, "x" * 300):
            self.assertFalse(cerebro.extra_valido(ruim), ruim)
        self.assertTrue(cerebro.extra_valido("notas"))
        self.assertTrue(cerebro.extra_valido(".config/nvim"))


class TresVias(Base):
    REL = "brain/skills/minha/SKILL.md"
    LOC = ".claude/skills/minha/SKILL.md"

    def sincronizado(self, texto="v1"):
        """Local e repo iguais e base gravada."""
        self.local(self.LOC, texto)
        cap, _ = self.rodada()
        self.repo_arq(self.REL, commit="sync", quando=time.time() - 3600)
        return cap

    def test_pc_desatualizado_nao_sobrescreve_o_novo(self):
        # PC parado com copia velha nao pode desfazer a edicao de outro PC.
        self.sincronizado("velho")
        self.repo_arq(self.REL, "novo do outro pc", commit="outro pc")
        cap, res = self.rodada()
        self.assertEqual(cap.enviados, [])
        self.assertEqual(self.ler(self.repo / self.REL), "novo do outro pc")
        self.assertEqual(self.ler(self.home / self.LOC), "novo do outro pc")

    def test_edicao_local_sobe(self):
        self.sincronizado()
        self.local(self.LOC, "editado aqui")
        cap, _ = self.rodada()
        self.assertEqual(cap.enviados, [self.REL])
        self.assertEqual(self.ler(self.repo / self.REL), "editado aqui")

    def test_apagar_aqui_apaga_no_repo(self):
        self.sincronizado()
        (self.home / self.LOC).unlink()
        cap, _ = self.rodada()
        self.assertEqual(cap.apagados_repo, [self.REL])
        self.assertFalse((self.repo / self.REL).exists())

    def test_apagado_no_repo_sai_daqui_para_a_lixeira(self):
        self.sincronizado("guardar isto")
        (self.repo / self.REL).unlink()
        _, res = self.rodada()
        self.assertFalse((self.home / self.LOC).exists())
        guardados = list(self.ctx.lixeira.rglob("SKILL.md"))
        self.assertEqual([self.ler(p) for p in guardados], ["guardar isto"])

    def test_edicao_vence_apagamento(self):
        self.sincronizado()
        (self.home / self.LOC).unlink()
        self.repo_arq(self.REL, "editado no outro pc", commit="outro")
        self.rodada()
        self.assertEqual(self.ler(self.home / self.LOC), "editado no outro pc")

    def test_conflito_vence_mais_recente_local(self):
        self.sincronizado()
        self.repo_arq(self.REL, "outro pc", commit="outro", quando=time.time() - 600)
        self.local(self.LOC, "este pc depois", mtime=time.time())
        cap, _ = self.rodada()
        self.assertEqual(self.ler(self.repo / self.REL), "este pc depois")
        perdedora = list((self.repo / "brain/conflicts").rglob("SKILL.md"))
        self.assertEqual([self.ler(p) for p in perdedora], ["outro pc"])
        self.assertEqual(len(cap.conflitos), 1)

    def test_conflito_vence_mais_recente_remoto(self):
        self.sincronizado()
        self.local(self.LOC, "este pc antes", mtime=time.time() - 600)
        self.repo_arq(self.REL, "outro pc depois", commit="outro", quando=time.time())
        self.rodada()
        self.assertEqual(self.ler(self.home / self.LOC), "outro pc depois")
        perdedora = list((self.repo / "brain/conflicts").rglob("SKILL.md"))
        self.assertEqual([self.ler(p) for p in perdedora], ["este pc antes"])
        self.assertIn(HOST, str(perdedora[0]))

    def test_memory_md_junta_linhas(self):
        rel = "brain/memory/home-code/MEMORY.md"
        loc = f".claude/projects/{cerebro.codificar(str(self.home))}-code/memory/MEMORY.md"
        self.local(loc, "- a\n- b\n")
        self.rodada()
        self.repo_arq(rel, "- a\n- b\n- do outro\n", commit="outro")
        self.local(loc, "- a\n- b\n- daqui\n")
        self.rodada()
        esperado = {"- a", "- b", "- do outro", "- daqui"}
        self.assertEqual(set(self.ler(self.repo / rel).split("\n")) - {""}, esperado)
        self.assertEqual(set(self.ler(self.home / loc).split("\n")) - {""}, esperado)

    def test_estado_fica_na_pasta_do_hivemind_e_nao_no_claude(self):
        self.sincronizado()
        self.assertTrue((self.ctx.estado / "base.json").is_file())
        self.assertFalse(list((self.home / ".claude").glob(".sync-*")))


class Conversas(Base):
    def setUp(self):
        super().setUp()
        self.loc = f".claude/projects/{cerebro.codificar(str(self.home))}-code/s1.jsonl"
        self.rel = "brain/conversations/home-code/s1.jsonl"

    def test_nunca_encolhe(self):
        self.local(self.loc, "linha1\nlinha2\n")
        self.rodada()
        self.repo_arq(self.rel, "linha1\n", commit="versao curta de outro pc")
        self.local(self.loc, "linha1\nlinha2\nlinha3\n")
        self.rodada()
        self.assertEqual(self.ler(self.home / self.loc), "linha1\nlinha2\nlinha3\n")
        self.assertEqual(self.ler(self.repo / self.rel), "linha1\nlinha2\nlinha3\n")

    def test_repo_com_versao_menor_nao_encolhe_aqui_e_o_repo_volta_a_maior(self):
        self.local(self.loc, "linha1\nlinha2\n")
        self.rodada()
        self.repo_arq(self.rel, "linha1\n", commit="pc desatualizado")
        self.rodada()
        self.assertEqual(self.ler(self.home / self.loc), "linha1\nlinha2\n")
        self.assertEqual(self.ler(self.repo / self.rel), "linha1\nlinha2\n")

    def test_apagar_conversa_aqui_nao_apaga_no_repo(self):
        self.local(self.loc, "x\n")
        self.rodada()
        (self.home / self.loc).unlink()
        self.rodada()
        self.assertTrue((self.repo / self.rel).exists())
        self.assertTrue((self.home / self.loc).exists())  # volta do repo

    def test_conversa_grande_vai_em_partes_e_volta_igual(self):
        partes.PARTE_BYTES = 1000
        conteudo = b"".join(b'{"n": %d}\n' % i for i in range(500))
        self.local(self.loc, conteudo)
        self.rodada()
        self.assertGreater(len(partes.partes_de(self.repo / self.rel)), 1)
        (self.home / self.loc).unlink()
        estado = base.Estado(self.ctx)
        estado.base.pop(self.rel)
        base.refletir(self.ctx, estado, base.Resumo())
        self.assertEqual((self.home / self.loc).read_bytes(), conteudo)


class PrimeiraRodada(Base):
    REL = "brain/memory/home-code/nota.md"

    def loc(self):
        return f".claude/projects/{cerebro.codificar(str(self.home))}-code/memory/nota.md"

    def test_copia_velha_perde_para_o_repo_sem_conflito(self):
        self.repo_arq(self.REL, "versao antiga", commit="antiga")
        self.repo_arq(self.REL, "versao nova", commit="nova")
        self.local(self.loc(), "versao antiga", mtime=time.time())  # mtime novo nao engana
        cap, _ = self.rodada()
        self.assertEqual(cap.conflitos, [])
        self.assertEqual(self.ler(self.home / self.loc()), "versao nova")

    def test_copia_velha_de_arquivo_apagado_sai_daqui_para_a_lixeira(self):
        self.repo_arq(self.REL, "nota apagada depois", commit="criou")
        (self.repo / self.REL).unlink()
        self.repo_arq(self.REL, commit="apagou")
        self.local(self.loc(), "nota apagada depois")
        self.rodada()
        self.assertFalse((self.home / self.loc()).exists())
        self.assertTrue(list(self.ctx.lixeira.rglob("nota.md")))

    def test_edicao_genuina_sem_base_vira_conflito(self):
        self.repo_arq(self.REL, "do repo", commit="r", quando=time.time() - 600)
        self.local(self.loc(), "escrito so aqui", mtime=time.time())
        cap, _ = self.rodada()
        self.assertEqual(self.ler(self.repo / self.REL), "escrito so aqui")
        self.assertEqual(len(cap.conflitos), 1)


class SetupPC(Base):
    def test_funde_pasta_renomeada_na_canonica(self):
        ctx = cerebro.Ctx(self.home, self.repo, renomes={"home-velho": "home-code"})
        cod = ctx.home_cod_original()
        self.local(f".claude/projects/{cod}-velho/memory/MEMORY.md", "- velho\n")
        self.local(f".claude/projects/{cod}-velho/memory/so-la.md", "x")
        self.local(f".claude/projects/{cod}-velho/s1.jsonl", "{}\n")
        self.local(f".claude/projects/{cod}-code/memory/MEMORY.md", "- code\n")
        setup_pc.fundir_pastas_locais(ctx, self.log)
        ws = self.home / f".claude/projects/{cod}-code"
        self.assertFalse((self.home / f".claude/projects/{cod}-velho").exists())
        self.assertEqual(set(self.ler(ws / "memory/MEMORY.md").split("\n")) - {""}, {"- velho", "- code"})
        self.assertTrue((ws / "memory/so-la.md").exists())
        self.assertTrue((ws / "s1.jsonl").exists())

    def test_hooks_python_certo_e_timeout(self):
        app = self.tmp / "app"
        f = self.local(".claude/settings.json", json.dumps({"model": "opus", "hooks": {"SessionStart": [{"hooks": [
            {"type": "command", "command": f'python "{app / "scripts" / "sync.py"}" session-start', "timeout": 90}]}],
            "SessionEnd": [{"hooks": [{"type": "command", "command": "outro hook", "timeout": 5}]}]}}))
        setup_pc.hooks(self.ctx, PY, self.log, app=app)
        s = json.loads(self.ler(f))
        h = s["hooks"]["SessionStart"][0]["hooks"][0]
        self.assertEqual(h["command"], setup_pc.comando_hook(PY, app, "SessionStart"))
        self.assertEqual(h["timeout"], 300)
        self.assertEqual(s["hooks"]["SessionEnd"][0]["hooks"][0]["command"], "outro hook")
        self.assertEqual(s["model"], "opus")
        self.assertTrue((self.home / ".claude/settings.json.bak-hivemind").exists())

    def test_instalar_cria_os_tres_hooks_sem_apagar_o_resto(self):
        app = self.tmp / "app"
        f = self.local(".claude/settings.json", json.dumps({"theme": "dark", "hooks": {"Stop": [{"hooks": [{"type": "command", "command": "x"}]}]}}))
        setup_pc.instalar_hooks(self.ctx, PY, self.log, app=app)
        setup_pc.instalar_hooks(self.ctx, PY, self.log, app=app)  # idempotente
        s = json.loads(self.ler(f))
        self.assertEqual(s["theme"], "dark")
        self.assertEqual(s["hooks"]["Stop"][0]["hooks"][0]["command"], "x")
        for ev in ("SessionStart", "SessionEnd", "Stop"):
            cmds = [h["command"] for g in s["hooks"][ev] for h in g["hooks"] if setup_pc.eh_hook_do_hivemind(h["command"], app)]
            self.assertEqual(cmds, [setup_pc.comando_hook(PY, app, ev)])

    def test_plugins_somados_nos_dois_sentidos_e_instalados_sem_shell(self):
        cfg = self.repo / "brain/config/plugins.json"
        cfg.parent.mkdir(parents=True)
        cfg.write_text(json.dumps({"extraKnownMarketplaces": {"m1": {"source": {"repo": "a/m1"}}},
                                   "enabledPlugins": {"p1@m1": True, "x; rm -rf ~@m1": True}}))
        f = self.local(".claude/settings.json", json.dumps({"enabledPlugins": {"p2@m2": True},
                                                             "extraKnownMarketplaces": {"m2": {"source": {"repo": "a/m2"}}}}))
        original = setup_pc.shutil.which
        setup_pc.shutil.which = lambda _n: "claude"
        disparos = []
        try:
            setup_pc.plugins(self.ctx, self.log, disparar=disparos.append)
        finally:
            setup_pc.shutil.which = original
        s = json.loads(self.ler(f))
        self.assertEqual(set(s["enabledPlugins"]) - {"x; rm -rf ~@m1"}, {"p1@m1", "p2@m2"})
        self.assertEqual(set(json.loads(self.ler(cfg))["enabledPlugins"]) - {"x; rm -rf ~@m1"}, {"p1@m1", "p2@m2"})
        passos = disparos[0]
        self.assertIn(["claude", "plugin", "marketplace", "add", "a/m1"], passos)
        self.assertIn(["claude", "plugin", "install", "p1@m1"], passos)
        self.assertFalse(any("rm -rf" in " ".join(p) for p in passos))

    def test_passos_de_plugin_estranhos_nao_rodam(self):
        rodou = []
        original = setup_pc.subprocess.run
        setup_pc.subprocess.run = lambda p, **k: rodou.append(p) or subprocess.CompletedProcess(p, 0)
        try:
            setup_pc.rodar_passos_de_plugins(json.dumps([["claude", "plugin", "install", "a@b"], ["rm", "-rf", "/"],
                                                         ["claude", "config", "set", "x"], "texto"]), self.log)
        finally:
            setup_pc.subprocess.run = original
        self.assertEqual(rodou, [["claude", "plugin", "install", "a@b"]])


if __name__ == "__main__":
    unittest.main()
