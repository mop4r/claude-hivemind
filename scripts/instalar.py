"""Logica do instalador (o hivemind.py e so a tela): criar o cerebro, entrar num cerebro, ligar e desligar, ler o
estado para o monitor. Tudo aqui e testavel sem terminal: comandos externos passam por `rodar`, que o teste troca."""
import datetime
import json
import os
import re
import secrets
import shutil
import socket
import stat
import subprocess
import sys
from pathlib import Path

import base
import cerebro
import config
import lugares
import privacidade
import setup_pc

GIT_MINIMO = (2, 28)
NOME_REPO = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,99}")
TIMEOUT_GIT_S = 600

README_CEREBRO = """# Claude Code brain

This **private** repository is the shared memory of [claude-hivemind](https://github.com/mop4r/claude-hivemind):
your Claude Code conversations, memories, skills and `CLAUDE.md`, kept the same on every PC you use.

- **Keep it private.** Conversations often contain passwords, keys and personal data. claude-hivemind checks once a
  day and stops sending anything if this repository becomes public.
- Do not edit files here by hand: each PC writes its own changes and the sync merges them.
- `brain/conflicts/` keeps the losing version of every conflict, by date and PC.
- `brain/status/` shows the last round of each PC.
"""


class ErroInstalacao(RuntimeError):
    pass


def rodar(cmd, cwd=None, timeout=TIMEOUT_GIT_S, entrada=None):
    """Comando externo como lista, com prazo; nunca levanta erro de processo (devolve CompletedProcess ou None)."""
    try:
        return subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, timeout=timeout, input=entrada,
                              encoding="utf-8", errors="replace")
    except (OSError, subprocess.TimeoutExpired):
        return None


def apagar_arvore(p: Path):
    """rmtree que tambem apaga arquivo somente leitura (os objetos do git no Windows). Devolve se sumiu."""
    def tirar_somente_leitura(func, caminho, _exc):
        try:
            os.chmod(caminho, stat.S_IWRITE)
            func(caminho)
        except OSError:
            pass
    if sys.version_info >= (3, 12):
        shutil.rmtree(p, onexc=tirar_somente_leitura)
    else:
        shutil.rmtree(p, onerror=tirar_somente_leitura)
    return not Path(p).exists()


def _ok(r):
    return r is not None and r.returncode == 0


def versao_git(rodar=rodar):
    r = rodar(["git", "--version"], timeout=30)
    m = re.search(r"(\d+)\.(\d+)", r.stdout) if _ok(r) else None
    return (int(m[1]), int(m[2])) if m else None


def estado_gh(rodar=rodar):
    """"ausente", "deslogado" ou "ok" para o GitHub CLI."""
    if not shutil.which("gh"):
        return "ausente"
    r = rodar(["gh", "auth", "status", "--hostname", "github.com"], timeout=30)
    return "ok" if _ok(r) else "deslogado"


def url_valida(url) -> bool:
    """URL de remoto que vai para o git como argumento: sem espaco, sem controle, sem comecar por '-'."""
    return (isinstance(url, str) and 0 < len(url) <= 300 and not url.startswith("-")
            and not any(c.isspace() or ord(c) < 32 for c in url))


def novo_pc_id(hostname=None):
    nome = re.sub(r"[^A-Za-z0-9._-]", "-", hostname or socket.gethostname() or "pc").strip("-.")[:40] or "pc"
    if not nome[0].isalnum():
        nome = "pc-" + nome
    return f"{nome}-{secrets.token_hex(2)}"


def garantir_pc(pasta: Path):
    """pc.json com o id deste PC (gerado uma vez; reinstalar mantem o mesmo)."""
    f = pasta / "pc.json"
    d = base._ler_json(f, {})
    if isinstance(d, dict) and isinstance(d.get("id"), str) and base.RX_PC.fullmatch(d["id"]):
        return d["id"]
    pid = novo_pc_id()
    base._gravar_json(f, {"id": pid, "criado": datetime.datetime.now().isoformat(timespec="seconds")})
    return pid


def configurar_clone(brain: Path, pc: str, rodar=rodar):
    for k, v in (("user.name", f"claude-hivemind ({pc})"), ("user.email", "claude-hivemind@localhost.invalid"),
                 ("core.autocrlf", "false"), ("core.longpaths", "true")):
        rodar(["git", "-C", str(brain), "config", k, v], timeout=30)


def criar_repo_no_github(nome, rodar=rodar):
    """Cria o repo privado pelo GitHub CLI e devolve a URL https dele."""
    if not NOME_REPO.fullmatch(nome or ""):
        raise ErroInstalacao("invalid repository name")
    r = rodar(["gh", "repo", "create", nome, "--private", "--disable-wiki", "--disable-issues",
               "--description", "Claude Code brain (claude-hivemind). Keep it private."], timeout=120)
    if not _ok(r):
        raise ErroInstalacao("gh repo create failed: " + ((r.stderr or r.stdout).strip()[-300:] if r else "timeout"))
    m = re.search(r"https://github\.com/[A-Za-z0-9._-]+/[A-Za-z0-9._-]+", r.stdout + r.stderr)
    if not m:
        raise ErroInstalacao("gh did not return the repository URL")
    rodar(["gh", "auth", "setup-git"], timeout=60)   # o git usa o login do gh para o push
    return m[0] + ".git"


def _pasta_vazia(p: Path):
    return not p.exists() or (p.is_dir() and not any(p.iterdir()))


def conferir_privado(brain: Path, estado: Path, rodar=rodar, http=None):
    """Recusa seguir com repo publico. Devolve o resultado da conferencia."""
    r = privacidade.conferir(brain, estado, log=lambda m: None, http=http)
    if r == privacidade.PUBLICO:
        raise ErroInstalacao("public")
    return r


def criar_cerebro(brain: Path, url: str, pc: str, estado: Path, rodar=rodar, http=None):
    """Primeiro PC: repo local novo com .gitattributes e README, remoto apontado, privacidade conferida e o primeiro
    push. O remoto tem de estar vazio."""
    if not url_valida(url):
        raise ErroInstalacao("invalid repository URL")
    if not _pasta_vazia(brain):
        raise ErroInstalacao(f"{brain} already exists and is not empty")
    brain.mkdir(parents=True, exist_ok=True)
    g = lambda *a, **k: rodar(["git", "-C", str(brain), *a], **k)  # noqa: E731
    if not _ok(g("init", "-q", "-b", lugares.BRANCH)):
        raise ErroInstalacao("git init failed")
    configurar_clone(brain, pc, rodar)
    g("remote", "add", "origin", url)
    (brain / ".gitattributes").write_text("* -text\n", encoding="utf-8", newline="\n")
    (brain / "README.md").write_text(README_CEREBRO, encoding="utf-8", newline="\n")
    g("add", ".gitattributes", "README.md")
    if not _ok(g("commit", "-q", "-m", "claude-hivemind brain")):
        raise ErroInstalacao("first commit failed")
    conferir_privado(brain, estado, rodar, http)
    remoto = g("ls-remote", "--heads", "origin", timeout=120)
    if not _ok(remoto):
        raise ErroInstalacao("cannot reach the repository: " + ((remoto.stderr or "").strip()[-300:] if remoto else "timeout"))
    if remoto.stdout.strip():
        raise ErroInstalacao("not-empty")
    p = g("push", "-q", "-u", "origin", lugares.BRANCH, timeout=300)
    if not _ok(p):
        raise ErroInstalacao("first push failed: " + ((p.stderr or "").strip()[-300:] if p else "timeout"))


def entrar_no_cerebro(brain: Path, url: str, pc: str, estado: Path, rodar=rodar, http=None):
    """Outro PC: clona o cerebro que ja existe. Devolve "vazio" (repo sem nada ainda), "cerebro" ou "estranho" (repo
    com arquivos que nao parecem de um cerebro: quem chama pergunta antes de seguir)."""
    if not url_valida(url):
        raise ErroInstalacao("invalid repository URL")
    if not _pasta_vazia(brain):
        raise ErroInstalacao(f"{brain} already exists and is not empty")
    brain.parent.mkdir(parents=True, exist_ok=True)
    r = rodar(["git", "clone", "-q", "--", url, str(brain)], timeout=3600)
    if not _ok(r):
        apagar_arvore(brain)
        raise ErroInstalacao("git clone failed: " + ((r.stderr or "").strip()[-300:] if r else "timeout"))
    configurar_clone(brain, pc, rodar)
    try:
        conferir_privado(brain, estado, rodar, http)
    except ErroInstalacao:
        apagar_arvore(brain)
        raise
    nomes = {p.name for p in brain.iterdir() if p.name != ".git"}
    if not nomes:
        rodar(["git", "-C", str(brain), "symbolic-ref", "HEAD", f"refs/heads/{lugares.BRANCH}"], timeout=30)
        return "vazio"
    return "cerebro" if (cerebro.RAIZ in nomes or "README.md" in nomes) and nomes <= {cerebro.RAIZ, "README.md", ".gitattributes"} else "estranho"


def ligar(pasta: Path, python: str, cfg=None, app: Path = None, log=lambda m: None):
    """Grava config.json (se veio), garante o pc.json e liga os hooks no settings.json."""
    if cfg is not None:
        config.gravar(cfg, pasta / "config.json")
    garantir_pc(pasta)
    ctx = cerebro.Ctx(lugares.home(), lugares.brain(), pasta_hivemind=pasta)
    if not setup_pc.instalar_hooks(ctx, python, log, app=app):
        raise ErroInstalacao("settings-invalid")


def desligar(pasta: Path, apagar_pasta=False, log=lambda m: None):
    """Tira os hooks do hivemind. Com apagar_pasta, apaga tambem ~/.claude-hivemind (clone, estado, lixeira e o
    codigo). Nada do ~/.claude e apagado, e o repo no GitHub fica como esta."""
    ctx = cerebro.Ctx(lugares.home(), lugares.brain(), pasta_hivemind=pasta)
    if not setup_pc.remover_hooks(ctx, log):
        raise ErroInstalacao("settings-invalid")
    if apagar_pasta and pasta.is_dir() and pasta.name == ".claude-hivemind":
        if not apagar_arvore(pasta):
            raise ErroInstalacao(f"could not delete everything in {pasta} (a file may be in use)")


def instalado(pasta: Path = None) -> bool:
    brain = lugares.brain()
    return (brain / ".git").is_dir()


def _ler_marca(f: Path):
    try:
        return float(f.read_text(encoding="utf-8").strip())
    except (OSError, ValueError):
        return None


def estado(pasta: Path = None):
    """O que o monitor mostra."""
    pasta = pasta or lugares.pasta()
    brain = lugares.brain()
    st = pasta / "state"
    url = privacidade._sem_credencial(privacidade._url_remota(brain)) if (brain / ".git").is_dir() else ""
    falhas = base._ler_json(st / "failures.json", {})
    falhas = falhas if isinstance(falhas, dict) else {}
    pcs = []
    for f in sorted((brain / cerebro.RAIZ / "status").glob("*.json")):
        d = base._ler_json(f, {})
        if isinstance(d, dict):
            pcs.append({"id": f.stem, "nome": str(d.get("nome") or "")[:64], "sistema": str(d.get("sistema") or "")[:20],
                        "quando": str(d.get("quando") or "")[:19], "versao": str(d.get("versao") or "")[:20],
                        "falhas": int(d.get("falhas_seguidas") or 0) if str(d.get("falhas_seguidas") or "0").isdigit() else 0})
    conflitos = 0
    raiz_conf = brain / cerebro.RAIZ / "conflicts"
    if raiz_conf.is_dir():
        conflitos = sum(1 for p in raiz_conf.rglob("*") if p.is_file())
    pc = base._ler_json(pasta / "pc.json", {})
    return {
        "instalado": (brain / ".git").is_dir(),
        "pc": pc.get("id") if isinstance(pc, dict) else None,
        "url": url,
        "privacidade": privacidade.ultimo(st),
        "ultima_rodada": _ler_marca(st / "last-round"),
        "ultima_boa": falhas.get("ultima_boa"),
        "falhas_seguidas": int(falhas.get("falhas_seguidas") or 0),
        "erro": str(falhas.get("erro") or "")[:300],
        "pcs": pcs,
        "conflitos": conflitos,
        "versao": base.VERSAO,
        "hooks": hooks_ligados(),
    }


def hooks_ligados():
    ctx = cerebro.Ctx(lugares.home(), lugares.brain())
    _f, s = setup_pc._settings(ctx)
    if not isinstance(s, dict):
        return False
    eventos = s.get("hooks") if isinstance(s.get("hooks"), dict) else {}
    achados = set()
    for ev, grupos in eventos.items():
        for g in grupos if isinstance(grupos, list) else []:
            for h in (g.get("hooks") or []) if isinstance(g, dict) else []:
                if isinstance(h, dict) and setup_pc.eh_hook_do_hivemind(h.get("command", "")):
                    achados.add(ev)
    return set(setup_pc.EVENTOS) <= achados


def sincronizar_agora(python=None, rodar=rodar):
    """Uma rodada completa agora (a mesma dos hooks), esperando terminar."""
    r = rodar([python or sys.executable, "-I", str(setup_pc.script_sync()), "manual"], timeout=3600)
    return _ok(r)


def ultimas_linhas_do_log(n=30):
    try:
        linhas = lugares.arquivo_log().read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return []
    return linhas[-n:]


def json_status():
    return json.dumps(estado(), ensure_ascii=False, indent=2, default=str)

