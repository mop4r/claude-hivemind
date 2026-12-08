"""Deixa cada PC igual, a cada rodada e sem pedir nada (idempotente): git do repo do cerebro configurado, pastas de
projeto renomeadas juntadas na canonica, hooks do hivemind com o Python certo e plugins iguais em todos os PCs.

O settings.json do Claude Code nunca e sincronizado inteiro: aqui so se mexe nos tres hooks do hivemind e nas
chaves extraKnownMarketplaces/enabledPlugins (so soma)."""
import contextlib
import datetime
import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

import base
import cerebro
import lugares


def configurar_repo(ctx, log):
    base.git(ctx.repo, "config", "core.autocrlf", "false")
    base.git(ctx.repo, "config", "core.longpaths", "true")
    # Queda de energia no meio de uma gravacao deixava objeto solto pela metade: o git so considera o objeto
    # gravado depois de chegar ao disco.
    base.git(ctx.repo, "config", "core.fsync", "committed")
    base.git(ctx.repo, "config", "core.fsyncMethod", "batch")
    trava = ctx.repo / ".git" / "index.lock"
    with contextlib.suppress(OSError):  # melhor esforco: falhar aqui nao muda o resultado
        if time.time() - trava.stat().st_mtime > 600:
            trava.unlink()
            log("setup: stale index.lock removed")


def fundir_pastas_locais(ctx, log, estado=None):
    """Pasta de projeto cuja chave mudou (renomeada pelo renames.json, ou com o nome em outra caixa) e juntada na
    pasta canonica e removida. MEMORY.md junta as linhas; arquivo diferente nos dois lados fica o mais novo, e o
    outro vai para a lixeira. Arquivo de memoria que e copia exata de uma versao antiga do repo e descartado: o
    repo ja tem a versao certa, e junta-lo faria voltar linha apagada em outro PC."""
    if not ctx.projects.is_dir():
        return
    for proj in sorted(ctx.projects.iterdir()):
        if not proj.is_dir() or cerebro.eh_juncao_ou_link(proj):
            continue
        chave = ctx.chave(proj.name)
        if cerebro.chave_ignorada(chave) or not cerebro.chave_valida(chave):
            continue
        canonico = ctx.nome_canonico(chave)
        if proj.name.lower() == canonico.lower():
            continue
        destino = ctx.pasta_local_da_chave(chave)
        if destino is None:
            continue
        _fundir(ctx, proj, destino, estado)
        shutil.rmtree(proj, ignore_errors=True)
        log(f"setup: project folder {proj.name} merged into {destino.name}")


def _fundir(ctx, origem: Path, destino: Path, estado=None):
    for dirpath, _dirs, arquivos in os.walk(origem):
        for nome in arquivos:
            src = Path(dirpath) / nome
            rel = src.relative_to(origem)
            dst = destino / rel
            if estado is not None and src.suffix != ".jsonl" and base.eh_copia_velha(estado, src):
                continue
            dst.parent.mkdir(parents=True, exist_ok=True)
            if not dst.exists():
                shutil.move(str(src), str(dst))
                continue
            a, b = dst.read_bytes(), src.read_bytes()
            if a == b:
                continue
            if nome == "MEMORY.md":
                dst.write_bytes(base.juntar_linhas(a, b))
                continue
            if src.suffix == ".jsonl":
                if len(b) > len(a):
                    shutil.copyfile(src, dst)
                continue
            velho, novo = (src, dst) if src.stat().st_mtime <= dst.stat().st_mtime else (dst, src)
            guarda = ctx.lixeira / f"merged-folders-{datetime.date.today():%Y-%m-%d}" / origem.name / rel
            guarda.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(velho, guarda)
            if novo is src:
                shutil.copyfile(src, dst)


# ---- settings.json ----------------------------------------------------------------------------

def _settings(ctx):
    f = ctx.claude / "settings.json"
    try:
        return f, json.loads(f.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return f, {}
    except (OSError, ValueError):
        return f, None  # JSON invalido ou ilegivel: nao mexer


def _gravar_settings(f: Path, dado: dict):
    texto = json.dumps(dado, ensure_ascii=False, indent=2) + "\n"
    json.loads(texto)
    f.parent.mkdir(parents=True, exist_ok=True)
    if f.exists():
        shutil.copyfile(f, f.with_name(f.name + ".bak-hivemind"))
    tmp = f.with_name(f"{f.name}.{os.getpid()}.tmp-sync")  # por processo: duas rodadas nao pisam no mesmo tmp
    tmp.write_text(texto, encoding="utf-8")
    os.replace(tmp, f)


# Evento -> (rotulo do sync.py, timeout do hook). Stop roda ao fim de cada resposta do Claude e so dispara o sync
# em segundo plano (no maximo a cada 10 min): fechar a janela no X nao roda o SessionEnd, e sem ele a conversa so
# subia quando o Claude abria de novo no mesmo PC.
EVENTOS = {"SessionStart": ("session-start", 300), "SessionEnd": ("session-end", 300), "Stop": ("periodico", 15)}
MARCA = "claude-hivemind"


def script_sync(app: Path = None) -> Path:
    return Path(app or lugares.APP) / "scripts" / "sync.py"


def comando_hook(python: str, app: Path, evento: str) -> str:
    return f'"{python}" -I "{script_sync(app)}" {EVENTOS[evento][0]}'


def _norm(x) -> str:
    return str(x).replace("\\", "/").lower()


def eh_hook_do_hivemind(cmd: str, app: Path = None) -> bool:
    """O comando roda o sync.py do hivemind (desta instalacao ou de uma anterior em outro lugar)?"""
    if not isinstance(cmd, str) or "sync.py" not in cmd:
        return False
    if MARCA in _norm(cmd):
        return True
    alvo = _norm(script_sync(app).resolve())
    for pedaco in re.findall(r'"([^"]*sync\.py)"|(\S*sync\.py)', cmd):
        caminho = pedaco[0] or pedaco[1]
        try:
            if _norm(Path(caminho).resolve()) == alvo:
                return True
        except OSError:
            continue
    return False


def _ajustar_hooks(s: dict, python: str, app: Path, criar=()):
    """Corrige os hooks do hivemind que ja existem (Python, caminho, timeout) e cria os que faltam em `criar`.
    Hook de outra ferramenta nunca e tocado."""
    mudou = False
    eventos = s.get("hooks")
    if not isinstance(eventos, dict):
        eventos = {}
        s["hooks"] = eventos
    for evento, (_rotulo, timeout) in EVENTOS.items():
        grupos = eventos.get(evento) if isinstance(eventos.get(evento), list) else []
        achou = False
        for grupo in grupos:
            for h in (grupo.get("hooks") or []) if isinstance(grupo, dict) else []:
                cmd = h.get("command", "") if isinstance(h, dict) else ""
                if not eh_hook_do_hivemind(cmd, app):
                    continue
                achou = True
                certo = comando_hook(python, app, evento)
                if cmd != certo:
                    h["command"] = certo
                    mudou = True
                if h.get("timeout") != timeout:
                    h["timeout"] = timeout
                    mudou = True
        if not achou and evento in criar:
            eventos[evento] = grupos + [
                {"hooks": [{"type": "command", "command": comando_hook(python, app, evento), "timeout": timeout}]}]
            mudou = True
    return mudou


def hooks(ctx, python: str, log, app: Path = None):
    """A cada rodada: os hooks que existem apontam para o Python e o app certos (o Python pode ter mudado de
    lugar numa atualizacao). Nao recria hook que o usuario tirou: desligar e pelo hivemind.py."""
    f, s = _settings(ctx)
    if s is None:
        log("setup: settings.json is invalid; hooks not checked")
        return
    if _ajustar_hooks(s, python, app or lugares.APP):
        _gravar_settings(f, s)
        log("setup: hivemind hooks updated in settings.json")


def instalar_hooks(ctx, python: str, log, app: Path = None):
    """Liga os tres hooks do hivemind. Nao mexe em mais nada; se ja existem, so garante o comando certo."""
    f, s = _settings(ctx)
    if s is None:
        log("install: settings.json is invalid; nothing done")
        return False
    _ajustar_hooks(s, python, app or lugares.APP, criar=tuple(EVENTOS))
    _gravar_settings(f, s)
    log("install: hivemind hooks enabled on this PC")
    return True


def remover_hooks(ctx, log, app: Path = None):
    """Desinstalar: tira so os hooks do hivemind; grupo que fica vazio sai, evento que fica vazio sai."""
    f, s = _settings(ctx)
    if s is None:
        log("uninstall: settings.json is invalid; hooks not removed")
        return False
    eventos = s.get("hooks")
    if not isinstance(eventos, dict):
        return True
    mudou = False
    for evento in list(eventos):
        grupos = eventos[evento] if isinstance(eventos[evento], list) else []
        novos = []
        for grupo in grupos:
            if not isinstance(grupo, dict):
                novos.append(grupo)
                continue
            hs = [h for h in grupo.get("hooks") or []
                  if not (isinstance(h, dict) and eh_hook_do_hivemind(h.get("command", ""), app))]
            if len(hs) != len(grupo.get("hooks") or []):
                mudou = True
            if hs:
                novos.append({**grupo, "hooks": hs})
        if novos:
            eventos[evento] = novos
        else:
            del eventos[evento]
            mudou = True
    if not eventos:
        del s["hooks"]
    if mudou:
        _gravar_settings(f, s)
        log("uninstall: hivemind hooks removed from settings.json")
    return True


# ---- plugins ----------------------------------------------------------------------------------

ID_PLUGIN = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,99}@[A-Za-z0-9][A-Za-z0-9._-]{0,99}")
REPO_GITHUB = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,99}/[A-Za-z0-9][A-Za-z0-9._-]{0,99}")


def plugins(ctx, log, disparar=None):
    """brain/config/plugins.json = marketplaces e plugins ativos em qualquer PC (so soma). Cada PC recebe o que
    falta no settings.json; plugin ainda nao instalado e instalado em segundo plano pelo CLI do Claude Code (vale
    na proxima sessao)."""
    f_cfg = ctx.repo / cerebro.RAIZ / "config" / "plugins.json"
    cfg = base._ler_json(f_cfg, None)
    if not isinstance(cfg, dict):
        cfg = {}
    cfg = {"extraKnownMarketplaces": dict(cfg.get("extraKnownMarketplaces") or {}),
           "enabledPlugins": dict(cfg.get("enabledPlugins") or {})}
    f, s = _settings(ctx)
    if s is None:
        return
    novo_cfg = json.loads(json.dumps(cfg))
    for k, v in (s.get("extraKnownMarketplaces") or {}).items():
        novo_cfg["extraKnownMarketplaces"].setdefault(k, v)
    for k, v in (s.get("enabledPlugins") or {}).items():
        if v:
            novo_cfg["enabledPlugins"][k] = True
    if novo_cfg != cfg or not f_cfg.exists():
        base._gravar_json(f_cfg, novo_cfg)
    mudou = False
    for k, v in novo_cfg["extraKnownMarketplaces"].items():
        if k not in s.setdefault("extraKnownMarketplaces", {}):
            s["extraKnownMarketplaces"][k] = v
            mudou = True
    for k in novo_cfg["enabledPlugins"]:
        if k not in s.setdefault("enabledPlugins", {}):
            s["enabledPlugins"][k] = True
            mudou = True
    if mudou:
        _gravar_settings(f, s)
        log("setup: plugins/marketplaces added to settings.json")
    passos = passos_de_plugins(ctx, novo_cfg)
    if passos:
        (disparar or _disparar_plugins)(passos)
        log(f"setup: installing plugins in the background: {len(passos)} step(s)")


def passos_de_plugins(ctx, cfg, claude=None):
    """Comandos (listas de argumentos) para instalar o que falta. O nome e o repo vem do repo do cerebro (dado de
    fora deste PC): so os formatos nome@marketplace e dono/repo passam."""
    instalados = base._ler_json(ctx.claude / "plugins" / "installed_plugins.json", {})
    instalados = instalados.get("plugins", {}) if isinstance(instalados, dict) else {}
    faltam = [p for p in cfg["enabledPlugins"] if p not in instalados and ID_PLUGIN.fullmatch(str(p))]
    claude = claude or shutil.which("claude")
    if not faltam or not claude:
        return []
    conhecidos = base._ler_json(ctx.claude / "plugins" / "known_marketplaces.json", {})
    conhecidos = conhecidos if isinstance(conhecidos, dict) else {}
    passos = []
    for p in faltam:
        mk = p.split("@", 1)[1]
        fonte = (cfg["extraKnownMarketplaces"].get(mk) or {})
        repo = (fonte.get("source") or {}).get("repo") if isinstance(fonte, dict) else None
        add = [claude, "plugin", "marketplace", "add", repo] if isinstance(repo, str) and REPO_GITHUB.fullmatch(repo) else None
        if mk not in conhecidos and add and add not in passos:
            passos.append(add)
        passos.append([claude, "plugin", "install", p])
    return passos


def _disparar_plugins(passos):
    """Roda os passos em segundo plano, um depois do outro, por um processo Python proprio (sem shell)."""
    flags = 0
    kw = {}
    if os.name == "nt":
        flags = subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW  # nunca DETACHED: abre janela
    else:
        kw["start_new_session"] = True
    subprocess.Popen([sys.executable, "-I", str(script_sync()), "instalar-plugins", json.dumps(passos)],
                     creationflags=flags, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                     stdin=subprocess.DEVNULL, close_fds=True, **kw)


def rodar_passos_de_plugins(passos_json: str, log):
    """O processo de fundo de _disparar_plugins. Cada passo com prazo; falha vai para o log e segue."""
    try:
        passos = json.loads(passos_json)
    except ValueError:
        return
    if not isinstance(passos, list):
        return
    for p in passos[:50]:
        if not (isinstance(p, list) and len(p) <= 6 and all(isinstance(x, str) for x in p)):
            continue
        if p[1:3] != ["plugin", "install"] and p[1:4] != ["plugin", "marketplace", "add"]:
            continue   # so os dois comandos que passos_de_plugins monta
        try:
            r = subprocess.run(p, capture_output=True, text=True, timeout=600, encoding="utf-8", errors="replace")
            log(f"plugins: {' '.join(p[1:])} -> {r.returncode}")
        except (OSError, subprocess.TimeoutExpired) as e:
            log(f"plugins: {' '.join(p[1:])} failed: {type(e).__name__}")


def antes(ctx, log, estado=None):
    """Roda antes da captura."""
    configurar_repo(ctx, log)
    fundir_pastas_locais(ctx, log, estado)


def depois(ctx, log, python=None, com_plugins=True):
    """Roda depois do reflexo."""
    hooks(ctx, python or sys.executable, log)
    if com_plugins:
        plugins(ctx, log)
