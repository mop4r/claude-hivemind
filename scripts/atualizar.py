"""Atualizar o claude-hivemind pela release mais nova do GitHub, so quando a pessoa pede (nada consulta a rede
sozinho para isso).

A release traz o pacote claude-hivemind-vX.Y.Z.zip (pasta claude-hivemind/ com scripts/, README e LICENSE); o GitHub
publica o SHA-256 de cada pacote (campo "digest"), e o download so e aplicado se o hash bater. Instalacao feita com
git clone nao e tocada: para ela, git pull.
"""
import hashlib
import io
import json
import os
import re
import shutil
import tempfile
import urllib.request
import zipfile

URL_RELEASE = "https://api.github.com/repos/mop4r/claude-hivemind/releases/latest"
HOST_PACOTE = ("https://github.com/", "https://objects.githubusercontent.com/")
TIMEOUT_S = 20
MAX_JSON = 2 * 1024 * 1024
MAX_PACOTE = 20 * 1024 * 1024
MAX_ARQUIVOS = 500
PREFIXO = "claude-hivemind/"
PACOTE_RE = re.compile(r"^claude-hivemind-v?\d+\.\d+\.\d+\.zip$")
DIGEST_RE = re.compile(r"^sha256:([0-9a-f]{64})$")
VERSAO_RE = re.compile(r"^v?(\d+)\.(\d+)\.(\d+)$")
PASTAS_DO_PACOTE = ("scripts/",)
ARQUIVOS_DO_PACOTE = ("README.md", "README.pt-BR.md", "LICENSE", "HOW-IT-WORKS.md", "SECURITY.md")
MARCA = "scripts/hivemind.py"


class ErroAtualizacao(RuntimeError):
    pass


def versao(texto):
    """(maior, menor, correcao) de "v0.3.0" ou "0.3.0"; None se nao for uma versao."""
    m = VERSAO_RE.match(str(texto or "").strip())
    return tuple(int(x) for x in m.groups()) if m else None


def _ler(url, maximo, abrir):
    # so URL https fixa (API do GitHub) ou de pacote conferida em HOST_PACOTE
    with abrir(urllib.request.Request(url, headers={"Accept": "application/vnd.github+json",
                                                    "User-Agent": "claude-hivemind-updater"}), timeout=TIMEOUT_S) as r:
        dado = r.read(maximo + 1)
    if len(dado) > maximo:
        raise ErroAtualizacao("response larger than expected")
    return dado


def release_mais_nova(abrir=urllib.request.urlopen):
    """{"versao": "v0.2.0", "url": <pacote>, "sha256": <hex>, "notas": <texto>} da ultima release, ou erro."""
    try:
        dado = json.loads(_ler(URL_RELEASE, MAX_JSON, abrir))
    except (OSError, ValueError) as e:
        raise ErroAtualizacao(f"could not reach GitHub ({type(e).__name__})") from e
    tag = dado.get("tag_name") if isinstance(dado, dict) else None
    if not versao(tag):
        raise ErroAtualizacao("the latest release has no valid version")
    for a in dado.get("assets") or []:
        if not isinstance(a, dict) or not PACOTE_RE.match(str(a.get("name", ""))):
            continue
        url, digest = str(a.get("browser_download_url", "")), DIGEST_RE.match(str(a.get("digest", "")))
        if url.startswith(HOST_PACOTE) and digest:
            return {"versao": tag, "url": url, "sha256": digest.group(1), "notas": str(dado.get("body") or "")[:4000]}
    raise ErroAtualizacao("the latest release has no claude-hivemind-<version>.zip package with a SHA-256")


def ha_versao_nova(atual, release):
    return (versao(release["versao"]) or (0, 0, 0)) > (versao(atual) or (0, 0, 0))


def baixar(release, abrir=urllib.request.urlopen):
    """Bytes do pacote, conferidos pelo SHA-256 que o GitHub publicou."""
    if not str(release.get("url", "")).startswith(HOST_PACOTE):
        raise ErroAtualizacao("package URL is not on GitHub")
    try:
        dado = _ler(release["url"], MAX_PACOTE, abrir)
    except OSError as e:
        raise ErroAtualizacao(f"download failed ({type(e).__name__})") from e
    if hashlib.sha256(dado).hexdigest() != release["sha256"]:
        raise ErroAtualizacao("the downloaded package does not match the release SHA-256; nothing was changed")
    return dado


def _membros(z):
    """[(nome dentro de claude-hivemind/, ZipInfo)] so do que o pacote traz, sem caminho absoluto nem '..'."""
    saida = []
    infos = z.infolist()
    if len(infos) > MAX_ARQUIVOS:
        raise ErroAtualizacao("package has too many files")
    for info in infos:
        nome = info.filename.replace("\\", "/")
        if info.is_dir() or not nome.startswith(PREFIXO):
            continue
        rel = nome[len(PREFIXO):]
        partes = rel.split("/")
        if not rel or rel.startswith("/") or ":" in rel or ".." in partes:
            raise ErroAtualizacao(f"suspicious path in the package: {nome[:80]}")
        if rel in ARQUIVOS_DO_PACOTE or rel.startswith(PASTAS_DO_PACOTE):
            saida.append((rel, info))
    if MARCA not in {r for r, _i in saida}:
        raise ErroAtualizacao("the package does not look like claude-hivemind")
    return saida


def eh_pasta_do_app(pasta):
    """A pasta e uma instalacao do claude-hivemind pelo pacote (tem o hivemind.py e nao e um clone do git)."""
    return os.path.isfile(os.path.join(pasta, *MARCA.split("/"))) and not os.path.isdir(os.path.join(pasta, ".git"))


def aplicar(dado, pasta_app):
    """Extrai num temporario e copia por cima do app (arquivo por arquivo: um hook rodando nao impede). Devolve
    quantos arquivos foram escritos."""
    if os.path.isdir(os.path.join(pasta_app, ".git")):
        raise ErroAtualizacao("installed with git: update with 'git pull' in the app folder")
    if not eh_pasta_do_app(pasta_app):
        raise ErroAtualizacao("this folder is not a claude-hivemind installation; nothing was changed")
    with zipfile.ZipFile(io.BytesIO(dado)) as z:
        membros = _membros(z)
        temp = tempfile.mkdtemp(prefix="claude-hivemind-new-")
        try:
            for rel, info in membros:
                destino = os.path.join(temp, *rel.split("/"))
                os.makedirs(os.path.dirname(destino), exist_ok=True)
                with z.open(info) as origem, open(destino, "wb") as saida:
                    shutil.copyfileobj(origem, saida)
            for rel, _info in membros:
                destino = os.path.join(pasta_app, *rel.split("/"))
                os.makedirs(os.path.dirname(destino), exist_ok=True)
                shutil.copy2(os.path.join(temp, *rel.split("/")), destino)
        finally:
            shutil.rmtree(temp, ignore_errors=True)
    return len(membros)
