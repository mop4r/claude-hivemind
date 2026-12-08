"""Configuracao do hivemind neste PC: ~/.claude-hivemind/config.json (de cada PC, nunca sobe para o repo).

Sem o arquivo vale o padrao: tudo ligado, rodada periodica a cada 10 min, idioma do sistema. O arquivo e escrito
pelo hivemind.py (assistente e monitor) e pode ser editado a mao: valor invalido vira o padrao, nunca erro."""
import json
import locale
import os
from pathlib import Path

import cerebro
import lugares

MAX_CONFIG = 64 * 1024
MAX_EXTRAS = 50
INTERVALO_MIN, INTERVALO_MAX = 2, 240
IDIOMAS = ("auto", "en", "pt")


def padrao():
    return {
        "areas": {a: True for a in cerebro.AREAS},
        "plugins": True,              # plugins e marketplaces iguais em todos os PCs
        "extras": [],                 # pastas relativas a home, ex.: "notes" ou "code/dotfiles"
        "interval_minutes": 10,       # rodada periodica durante a conversa (hook Stop)
        "language": "auto",
    }


def caminho() -> Path:
    return lugares.pasta() / "config.json"


def ler(f: Path = None):
    """Le e valida. Nunca levanta erro: o que nao vale vira o padrao."""
    f = f or caminho()
    cfg = padrao()
    try:
        if f.stat().st_size > MAX_CONFIG:
            return cfg
        d = json.loads(f.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return cfg
    if not isinstance(d, dict):
        return cfg
    areas = d.get("areas")
    if isinstance(areas, dict):
        for a in cerebro.AREAS:
            if isinstance(areas.get(a), bool):
                cfg["areas"][a] = areas[a]
    if isinstance(d.get("plugins"), bool):
        cfg["plugins"] = d["plugins"]
    extras = d.get("extras")
    if isinstance(extras, list):
        vistos = []
        for e in extras[:MAX_EXTRAS]:
            if cerebro.extra_valido(e) and e not in vistos:
                vistos.append(e)
        cfg["extras"] = vistos
    n = d.get("interval_minutes")
    if isinstance(n, int) and not isinstance(n, bool) and INTERVALO_MIN <= n <= INTERVALO_MAX:
        cfg["interval_minutes"] = n
    if d.get("language") in IDIOMAS:
        cfg["language"] = d["language"]
    return cfg


def gravar(cfg, f: Path = None):
    """Grava inteiro ou nao grava (temporario + replace)."""
    f = f or caminho()
    f.parent.mkdir(parents=True, exist_ok=True)
    tmp = f.with_name(f"{f.name}.{os.getpid()}.tmp")
    tmp.write_text(json.dumps(cfg, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    os.replace(tmp, f)


def idioma(cfg=None) -> str:
    """"pt" ou "en": o escolhido, ou o do sistema (portugues so se o sistema estiver em portugues)."""
    escolhido = (cfg or {}).get("language", "auto")
    if escolhido in ("en", "pt"):
        return escolhido
    for var in ("LC_ALL", "LC_MESSAGES", "LANG"):
        v = os.environ.get(var, "")
        if v:
            return "pt" if v.lower().startswith("pt") else "en"
    try:
        nome = locale.getlocale()[0] or ""
    except ValueError:
        nome = ""
    if not nome and os.name == "nt":
        try:
            import ctypes
            nome = locale.windows_locale.get(ctypes.windll.kernel32.GetUserDefaultUILanguage(), "")
        except (OSError, AttributeError):
            nome = ""
    return "pt" if nome.lower().startswith(("pt", "portuguese")) else "en"
