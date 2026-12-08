"""O que e sincronizado e onde cada coisa fica, no PC e no repo (pasta brain/ do repo do cerebro).

Cada arquivo sincronizado tem um caminho no repo (posix, relativo a raiz do repo, sempre comecando por
"brain/") e um caminho local, calculado a partir da home do PC. As pastas de projeto do Claude Code
(~/.claude/projects/<cwd codificado>) viram chaves relativas a home ("home-code-app", "home-notas"), para a
mesma pasta de trabalho ter a mesma memoria em PCs com usuarios diferentes e em sistemas diferentes
(C:\\Users\\ana\\code\\app e /home/ana/code/app viram "home-code-app").

Areas (cada uma liga e desliga no config.json):
  brain/CLAUDE.md               ~/.claude/CLAUDE.md
  brain/skills/<nome>/          ~/.claude/skills/<nome> (pasta que e link fica de fora)
  brain/memory/<chave>/         ~/.claude/projects/<pasta>/memory/
  brain/conversations/<chave>/  ~/.claude/projects/<pasta>/ (jsonl e subpastas)
  brain/extras/<caminho>/       ~/<caminho>, pastas extras escolhidas pelo usuario
"""
import os
import re
import stat
from pathlib import Path

import indice
import partes

RAIZ = "brain"

# Fora de qualquer area: lixo de build, temporarios de escrita.
NOMES_IGNORADOS = {"__pycache__", "node_modules", ".pytest_cache", ".git", ".DS_Store"}
SUFIXOS_IGNORADOS = (".pyc", ".tmp-sync")
# ~/.claude/skills: o que o claude.ai gerencia sozinho.
CLAUDE_SKILLS_EXCLUIR = {"synced", ".trash"}
# Projetos de pastas temporarias (Windows, Linux, macOS): nao viram memoria nem conversa sincronizada.
CHAVES_IGNORADAS_PREFIXO = ("home-appdata-local-temp", "abs--tmp", "abs--var-folders", "abs--private-var-folders",
                            "abs--private-tmp")
# Chave de projeto valida (o que codificar() gera, com prefixo). Chave vinda do repo que nao casa e ignorada:
# nunca vira caminho local (protecao contra "..", separador e nome reservado).
RX_CHAVE = re.compile(r"(home|home-[a-z0-9-]{1,240}|abs-[a-z0-9-]{1,240})")
AREAS = ("claude_md", "skills", "memory", "conversations")


class Ctx:
    """Caminhos de um PC. Em teste, home e repo apontam para pastas temporarias.

    areas: {"claude_md": bool, "skills": bool, "memory": bool, "conversations": bool} (padrao: tudo ligado).
    extras: pastas relativas a home a sincronizar tambem (ja validadas pelo config.py)."""

    def __init__(self, home: Path, repo: Path, homes_extra=None, renomes=None, areas=None, extras=None,
                 pasta_hivemind=None):
        self.home = Path(home)
        self.repo = Path(repo)
        hm = Path(pasta_hivemind) if pasta_hivemind else self.home / ".claude-hivemind"
        self.estado = hm / "state"      # base de tres vias e caches deste PC
        self.lixeira = hm / "trash"     # o que o sync tira do lugar
        indice.registrar(self.repo)   # repo com conversas so no indice: partes.py passa a usa-lo
        self.claude = self.home / ".claude"
        self.projects = self.claude / "projects"
        homes = set(homes_extra or []) | {str(self.home)}
        # mais longa primeiro: "C:\Users\ana" nao pode engolir "C:\Users\ana2"
        self.homes_cod = sorted({codificar(h) for h in homes}, key=len, reverse=True)
        self.home_cod = codificar(str(self.home))
        self.renomes = renomes or {}
        self.areas = {a: True for a in AREAS}
        self.areas.update({k: bool(v) for k, v in (areas or {}).items() if k in AREAS})
        self.extras = [e for e in (extras or []) if extra_valido(e)]

    # ---- chaves de projeto ------------------------------------------------------------
    def chave(self, nome_pasta: str) -> str:
        n = nome_pasta.lower()
        k = None
        for h in self.homes_cod:
            if n == h:
                k = "home"
                break
            if n.startswith(h + "-"):
                k = "home-" + n[len(h) + 1:]
                break
        if k is None:
            k = "abs-" + n
        return aplicar_renomes(k, self.renomes)

    def pasta_local_da_chave(self, chave: str):
        """Pasta local de projeto para a chave: a que ja existe com essa chave e nome canonico, senao o nome que
        o Claude Code daria para ~/<resto>. None se a chave nao e valida."""
        if not chave_valida(chave):
            return None
        canonico = self.nome_canonico(chave)
        if self.projects.is_dir():
            for p in self.projects.iterdir():
                if p.is_dir() and p.name.lower() == canonico.lower():
                    return p
        return self.projects / canonico

    def nome_canonico(self, chave: str) -> str:
        if chave == "home":
            return self.home_cod_original()
        if chave.startswith("home-"):
            return self.home_cod_original() + "-" + chave[5:]
        return chave[4:] if chave.startswith("abs-") else chave

    def home_cod_original(self) -> str:
        return re.sub(r"[^A-Za-z0-9]", "-", str(self.home))

    # ---- areas ------------------------------------------------------------------------
    def areas_fixas(self):
        """(raiz no repo, raiz local, excluir no 1o nivel, tipo) das areas que nao sao projeto."""
        out = []
        if self.areas["claude_md"]:
            out.append((f"{RAIZ}/CLAUDE.md", self.claude / "CLAUDE.md", set(), "arquivo"))
        if self.areas["skills"]:
            out.append((f"{RAIZ}/skills", self.claude / "skills", CLAUDE_SKILLS_EXCLUIR, "pasta"))
        for e in self.extras:
            out.append((f"{RAIZ}/extras/{e}", self.home / e, set(), "pasta"))
        return out


def extra_valido(rel) -> bool:
    """Pasta extra: caminho relativo a home, posix, sem "..", sem comecar por ponto-pasta do proprio Claude ou do
    hivemind (sincronizar o cerebro dentro dele mesmo, ou ~/.claude inteiro, quebraria tudo)."""
    if not isinstance(rel, str) or not rel or len(rel) > 200 or "\\" in rel or rel.startswith("/") or ":" in rel:
        return False
    pedacos = rel.split("/")
    if any(p in ("", ".", "..") for p in pedacos):
        return False
    return pedacos[0].lower() not in (".claude", ".claude-hivemind")


def chave_valida(chave) -> bool:
    return isinstance(chave, str) and RX_CHAVE.fullmatch(chave) is not None


def codificar(caminho: str) -> str:
    """Como o Claude Code nomeia a pasta de projeto a partir do cwd, em minusculas."""
    return re.sub(r"[^A-Za-z0-9]", "-", str(caminho)).lower()


def aplicar_renomes(chave: str, renomes: dict) -> str:
    """renomes: {chave antiga: chave nova}, por prefixo ("home-velho" vale para "home-velho-x"). Aplica em
    cadeia, com limite para nao entrar em ciclo."""
    for _ in range(10):
        mudou = False
        for antigo, novo in renomes.items():
            a = antigo.lower()
            if chave == a or chave.startswith(a + "-"):
                chave = novo.lower() + chave[len(a):]
                mudou = True
                break
        if not mudou:
            break
    return chave


def chave_ignorada(chave: str) -> bool:
    return chave.startswith(CHAVES_IGNORADAS_PREFIXO)


def eh_juncao_ou_link(p: Path) -> bool:
    try:
        st = os.lstat(p)
    except OSError:
        return False
    if stat.S_ISLNK(st.st_mode):
        return True
    attrs = getattr(st, "st_file_attributes", 0)
    return bool(attrs & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400))


def _ignorado(nome: str) -> bool:
    return nome in NOMES_IGNORADOS or nome.endswith(SUFIXOS_IGNORADOS)


def _andar(raiz: Path, excluir_topo=frozenset(), excluir_sub=frozenset()):
    """Arquivos sob raiz (relativos, posix). excluir_topo vale so para o 1o nivel. Link e juncao nunca sao
    seguidos (nem pasta, nem arquivo): o que esta em outro lugar e de outro dono."""
    if not raiz.is_dir() or eh_juncao_ou_link(raiz):
        return
    for dirpath, dirnames, filenames in os.walk(raiz, followlinks=False):
        rel_dir = Path(dirpath).relative_to(raiz)
        topo = rel_dir == Path(".")
        dirnames[:] = [d for d in dirnames
                       if not _ignorado(d) and d not in excluir_sub and not (topo and d in excluir_topo)
                       and not eh_juncao_ou_link(Path(dirpath) / d)]
        for f in filenames:
            if _ignorado(f) or (topo and f in excluir_topo) or eh_juncao_ou_link(Path(dirpath) / f):
                continue
            yield (rel_dir / f).as_posix() if not topo else f


# ---- mapas -------------------------------------------------------------------------------
# Entrada de mapa: rel do repo -> (caminho local, tipo). tipo: "normal" | "conversa".

def mapa_local(ctx: Ctx):
    mapa = {}
    for repo_raiz, local_raiz, excluir, tipo in ctx.areas_fixas():
        if tipo == "arquivo":
            if local_raiz.is_file() and not eh_juncao_ou_link(local_raiz):
                mapa[repo_raiz] = (local_raiz, "normal")
            continue
        for rel in _andar(local_raiz, excluir_topo=excluir):
            mapa[f"{repo_raiz}/{rel}"] = (local_raiz / rel, "normal")
    if ctx.projects.is_dir() and (ctx.areas["memory"] or ctx.areas["conversations"]):
        for proj in sorted(ctx.projects.iterdir()):
            if not proj.is_dir() or eh_juncao_ou_link(proj):
                continue
            chave = ctx.chave(proj.name)
            if chave_ignorada(chave) or not chave_valida(chave):
                continue
            if ctx.areas["memory"]:
                for rel in _andar(proj / "memory"):
                    mapa[f"{RAIZ}/memory/{chave}/{rel}"] = (proj / "memory" / rel, "normal")
            if ctx.areas["conversations"]:
                for rel in _andar(proj, excluir_topo={"memory"}):
                    mapa[f"{RAIZ}/conversations/{chave}/{rel}"] = (proj / rel, "conversa")
    return mapa


def _areas_do_repo(ctx: Ctx):
    out = []
    if ctx.areas["claude_md"]:
        out.append("CLAUDE.md")
    if ctx.areas["skills"]:
        out.append("skills")
    out.extend(f"extras/{e}" for e in ctx.extras)
    if ctx.areas["memory"]:
        out.append("memory")
    if ctx.areas["conversations"]:
        out.append("conversations")
    return out


def mapa_repo(ctx: Ctx):
    """rel logico -> tipo, para tudo o que esta nas areas sincronizadas do repo (partes juntadas num nome logico
    so). Area desligada neste PC fica de fora: o PC nao recebe nem apaga nada dela."""
    base = ctx.repo / RAIZ
    out = {}
    ix = indice.registrar(ctx.repo)
    for area in _areas_do_repo(ctx):
        p = base / area
        if area == "conversations" and ix is not None:
            for fisico in ix.oids():
                rel = fisico[len(indice.PREFIXO):]
                if any(_ignorado(x) for x in rel.split("/")):
                    continue
                nome = partes.nome_logico(rel) if partes.is_parte(rel) else rel
                out[f"{RAIZ}/conversations/{nome}"] = "conversa"
            continue
        if p.is_file():
            out[f"{RAIZ}/{area}"] = "normal"
            continue
        for rel in _andar(p):
            nome = partes.nome_logico(rel) if partes.is_parte(rel) else rel
            out[f"{RAIZ}/{area}/{nome}"] = "conversa" if area == "conversations" else "normal"
    return out


def _dentro(base: Path, alvo: Path) -> bool:
    try:
        alvo.resolve().relative_to(base.resolve())
        return True
    except (ValueError, OSError):
        return False


def local_de(ctx: Ctx, rel: str):
    """Caminho local de um rel do repo (inclusive de arquivo que ainda nao existe aqui). None quando o rel nao e de
    nenhuma area ligada, ou quando o caminho sairia da raiz local da area (rel vindo do repo e dado de fora)."""
    if any(p in ("", ".", "..") for p in rel.split("/")):
        return None
    for repo_raiz, local_raiz, _excluir, tipo in ctx.areas_fixas():
        if tipo == "arquivo" and rel == repo_raiz:
            return local_raiz
        if tipo == "pasta" and rel.startswith(repo_raiz + "/"):
            alvo = local_raiz / rel[len(repo_raiz) + 1:]
            return alvo if _dentro(local_raiz, alvo) else None
    for area, sub in (("memory", "memory"), ("conversations", None)):
        prefixo = f"{RAIZ}/{area}/"
        if rel.startswith(prefixo) and ctx.areas[area]:
            chave, _, resto = rel[len(prefixo):].partition("/")
            if not resto or chave_ignorada(chave):
                return None
            pasta = ctx.pasta_local_da_chave(chave)
            if pasta is None:
                return None
            raiz = (pasta / sub) if sub else pasta
            alvo = raiz / resto
            return alvo if _dentro(raiz, alvo) else None
    return None
