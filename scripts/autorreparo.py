"""Autorreparo do repo de sync (21/10/2026).

Num PC com RAM instável (telas azuis) objetos soltos corromperam: todo fetch falhava com
"fetch-pack: invalid index-pack output", deixava um tmp_pack_* de ~200 MB a cada rodada e a .git
chegou a 25 GB sem ninguém notar. Este módulo:
  - apaga tmp_pack_* abandonados (a rodada que segura a trava é a única que mexe no repo);
  - reconhece mensagem de corrupção do git (diferente de falta de rede);
  - repara cada objeto solto corrompido: versão antiga de um arquivo que só cresce no fim (.jsonl de
    conversa) = começo do arquivo atual no tamanho do cabeçalho zlib, que continua legível. Só grava
    se o SHA-1 bater. Sem cópia local, tenta `git fetch --refetch`. Objeto que nenhum commit usa sai.
    O corrompido vai para .git/autorreparo-quarentena/, nunca é apagado de vez.
  - pack corrompido (22/10/2026: o `gc` do próprio reparo gravou um pack de 650 MB já ruim, 170 blobs
    ilegíveis, e o push falhou por 20 h): não tem conserto objeto a objeto. Troca a .git por um clone
    novo do GitHub (o que já subiu) e mantém a árvore de trabalho (o que este PC ainda não subiu);
    arquivo que o outro PC mudou e este não volta para a versão do GitHub, o mexido nos dois lados
    fica local e a versão remota vai para brain/conflicts/<data>/autorreparo/.
"""
import contextlib
import datetime
import glob
import hashlib
import os
import re
import shutil
import subprocess
import tempfile
import time
import zlib
from pathlib import Path

TMP_PACK_IDADE_S = 600
_SINAIS = re.compile(r"is corrupt|corrupt loose object|inflate: data stream error|invalid index-pack output|"
                     r"unable to unpack|object corrupt or missing|bad object|packed object .* is corrupt", re.I)
_CORROMPIDO = re.compile(r"corrupt loose object '([0-9a-f]{40})'|error: ([0-9a-f]{40}): object corrupt")


def _git(repo, *args, timeout=600, entrada=None):
    try:
        return subprocess.run(["git", "-C", str(repo), *args], capture_output=True, input=entrada, timeout=timeout)
    except (subprocess.TimeoutExpired, FileNotFoundError):
        return None


def limpar_tmp_packs(repo, idade_s=TMP_PACK_IDADE_S, agora=None):
    agora = agora or time.time()
    n = 0
    for f in glob.glob(str(Path(repo) / ".git" / "objects" / "pack" / "tmp_*")):
        with contextlib.suppress(OSError):  # melhor esforco: falhar aqui nao muda o resultado
            if agora - os.path.getmtime(f) > idade_s:
                os.unlink(f)
                n += 1
    return n


SOLTOS_LIMITE_KIB = 1024 * 1024  # 1 GiB
SOLTOS_LIMITE_N = 1000


def contar_soltos(repo):
    """(quantidade, KiB) de objetos soltos, ou None se o git não respondeu."""
    r = _git(repo, "count-objects", "-v", timeout=120)
    if r is None or r.returncode != 0:
        return None
    campos = dict(l.split(": ", 1) for l in r.stdout.decode(errors="replace").splitlines() if ": " in l)
    try:
        return int(campos.get("count", 0)), int(campos.get("size", 0))
    except ValueError:
        return None


def compactar_se_preciso(repo, limite_kib=SOLTOS_LIMITE_KIB, limite_n=SOLTOS_LIMITE_N):
    """Empacota os objetos soltos quando passam do limite. O gc automático do git só age com 6.700
    soltos, e cada versão de conversa .jsonl é um solto inteiro: em 04/11/2026 eram 28 GB em 4.970.
    Sem --prune=now: inalcançáveis seguem os 2 semanas padrão. Devolve (n, KiB) de antes ou None."""
    if not (Path(repo) / ".git").exists():
        return None
    s = contar_soltos(repo)
    if s is None or (s[0] < limite_n and s[1] < limite_kib):
        return None
    r = _git(repo, "gc", "--quiet", timeout=3600)
    return s if r is not None and r.returncode == 0 else None


def sinal_de_corrupcao(texto):
    return bool(texto) and bool(_SINAIS.search(texto))


def _fsck(repo):
    """(objetos soltos corrompidos, fsck falhou?)"""
    r = _git(repo, "fsck", "--full", "--no-dangling", timeout=3600)
    if r is None:
        return [], False
    saida = (r.stdout + r.stderr).decode("utf-8", "replace")
    vistos = []
    for m in _CORROMPIDO.finditer(saida):
        oid = m.group(1) or m.group(2)
        if oid not in vistos and _solto(repo, oid).exists():
            vistos.append(oid)
    return vistos, r.returncode != 0


def _solto(repo, oid):
    return Path(repo) / ".git" / "objects" / oid[:2] / oid[2:]


def _cabecalho(repo, oid):
    # descomprime aos poucos: o estrago pode começar logo depois do cabeçalho
    with contextlib.suppress(OSError, ValueError, zlib.error):  # melhor esforco: falhar aqui nao muda o resultado
        raw = _solto(repo, oid).read_bytes()
        d, out = zlib.decompressobj(), b""
        for i in range(0, min(len(raw), 4096), 32):
            out += d.decompress(raw[i:i + 32])
            if b"\0" in out:
                tipo, n = out.split(b"\0", 1)[0].split()
                return tipo.decode(), int(n)
    return None, None


def _caminhos(repo):
    r = _git(repo, "rev-list", "--objects", "--all", timeout=1800)
    mapa = {}
    if r is not None:
        for linha in r.stdout.decode("utf-8", "replace").splitlines():
            oid, _, cam = linha.partition(" ")
            if cam and oid not in mapa:
                mapa[oid] = cam
    return mapa


_RE_PARTE = re.compile(r"^(.*)\.parte-(\d{3,})$")


def _candidatos(repo, claude_home, rel):
    """(arquivo, deslocamento) que podem ter o conteúdo do objeto. Parte de conversa (modo índice: a
    conversa não está no disco do clone) é o trecho do arquivo inteiro do ~/.claude na posição da parte."""
    import partes
    cands = [(Path(repo) / rel, 0)]
    if rel.startswith("brain/conversations/"):
        resto = rel.split("/", 3)[3] if rel.count("/") >= 3 else ""
        desloc = 0
        m = _RE_PARTE.match(resto)
        if m:
            resto, desloc = m.group(1), (int(m.group(2)) - 1) * partes.PARTE_BYTES
        if resto:
            cands += [(Path(p), desloc) for p in glob.glob(str(Path(claude_home) / "projects" / "*" / resto))]
    return [c for c in cands if c[0].is_file()]


def _prefixo_que_bate(oid, tipo, n, arquivos):
    for item in arquivos:
        f, desloc = item if isinstance(item, tuple) else (item, 0)
        with open(f, "rb") as fh:
            fh.seek(desloc)
            dado = fh.read(n)
        cabeca = b"%s %d\0" % (tipo.encode(), n)
        if len(dado) == n and hashlib.sha1(cabeca + dado, usedforsecurity=False).hexdigest() == oid:  # nosemgrep: insecure-hash-algorithm-sha1 -- id de objeto do git (formato do git), nao e uso de seguranca
            return dado
    return None


def _quarentena(repo, oid):
    destino = Path(repo) / ".git" / "autorreparo-quarentena" / datetime.date.today().isoformat()
    destino.mkdir(parents=True, exist_ok=True)
    origem = _solto(repo, oid)
    os.chmod(origem, 0o600)   # objeto do git e somente leitura: so o dono precisa mover
    shutil.move(str(origem), str(destino / oid))
    return destino / oid


def _ler_ref(repo, ref):
    """Lê a ref direto dos arquivos: com a .git corrompida, o git pode nem conseguir resolver."""
    git_dir = Path(repo) / ".git"
    with contextlib.suppress(OSError):  # melhor esforco: falhar aqui nao muda o resultado
        return (git_dir / ref).read_text(encoding="utf-8").strip()
    with contextlib.suppress(OSError):  # melhor esforco: falhar aqui nao muda o resultado
        for linha in (git_dir / "packed-refs").read_text(encoding="utf-8").splitlines():
            oid, _, nome = linha.partition(" ")
            if nome.strip() == ref:
                return oid
    return None


def _nomes(r):
    return [l for l in r.stdout.decode("utf-8", "replace").splitlines() if l] if r is not None and r.returncode == 0 else []


def reclonar(repo, log=print):
    """Troca a .git por um clone novo do remoto, sem tocar na árvore de trabalho."""
    repo = Path(repo)
    git_dir = repo / ".git"
    url = _git(repo, "config", "--get", "remote.origin.url")
    url = url.stdout.decode().strip() if url is not None else ""
    head = (git_dir / "HEAD").read_text(encoding="utf-8").strip()
    branch = head.split("refs/heads/", 1)[1] if head.startswith("ref: refs/heads/") else "main"
    origem_antiga = _ler_ref(repo, f"refs/remotes/origin/{branch}")
    if not url:
        log("autorreparo: sem remote.origin.url, não dá para reclonar")
        return False
    tmp = Path(tempfile.mkdtemp(prefix="sync-reclone-"))
    clone = tmp / "clone"
    r = subprocess.run(["git", "clone", "--no-checkout", "-q", url, str(clone)], capture_output=True)
    if r.returncode != 0 or _git(clone, "fsck", "--connectivity-only", timeout=3600).returncode != 0:
        log(f"autorreparo: clone novo falhou: {r.stderr.decode('utf-8', 'replace').strip()[:300]}")
        shutil.rmtree(tmp, ignore_errors=True)
        return False
    shutil.copyfile(git_dir / "config", clone / ".git" / "config")   # fsync, identidade, remoto
    esparso = (git_dir / "info" / "sparse-checkout")
    padrao = esparso.read_text(encoding="utf-8") if esparso.is_file() else None
    shutil.move(str(git_dir), str(tmp / "git-corrompido"))
    shutil.move(str(clone / ".git"), str(git_dir))
    if padrao is not None:
        # modo índice (indice.py): o padrão do sparse-checkout ficou na .git antiga e a config copiada
        # o liga; sem ele o git não sabe que as conversas não estão no disco
        (git_dir / "info").mkdir(parents=True, exist_ok=True)
        (git_dir / "info" / "sparse-checkout").write_text(padrao, encoding="utf-8", newline="\n")
    nova = f"origin/{branch}"
    _git(repo, "reset", "-q", nova)   # índice novo; a árvore de trabalho fica como está
    so_indice = padrao is not None and "!/brain/conversations/" in padrao
    if so_indice:
        _git(repo, "sparse-checkout", "reapply")   # marca as conversas do índice novo como fora do disco
    if origem_antiga and _git(repo, "cat-file", "-e", f"{origem_antiga}^{{commit}}").returncode == 0:
        remotos = set(_nomes(_git(repo, "diff", "--name-only", origem_antiga, nova)))
        if so_indice:
            # conversas não estão no disco: o que este PC não enviou volta do ~/.claude na próxima captura
            # (a base o dá por enviado e o reflexo nunca encolhe conversa: o local maior sobe de novo)
            remotos = {r for r in remotos if not r.startswith("brain/conversations/")}
        # mexido neste PC = o arquivo da árvore difere da versão do remoto antigo (por hash: o índice
        # recém-criado tem a versão nova e o `git diff` confiaria nele)
        locais = set()
        for rel in remotos:
            antigo = _git(repo, "rev-parse", "-q", "--verify", f"{origem_antiga}:{rel}")
            antigo = antigo.stdout.decode().strip() if antigo is not None and antigo.returncode == 0 else None
            atual = None
            if (repo / rel).is_file():
                h = _git(repo, "hash-object", "--", rel)
                atual = h.stdout.decode().strip() if h is not None and h.returncode == 0 else "?"
            if atual != antigo:
                locais.add(rel)
        no_remoto = set(_nomes(_git(repo, "ls-tree", "-r", "--name-only", nova)))
        guarda = repo / "brain" / "conflicts" / datetime.date.today().isoformat() / "autorreparo"
        for rel in sorted(remotos):
            alvo = repo / rel
            if rel in locais and alvo.exists():
                if rel in no_remoto:
                    destino = guarda / rel
                    destino.parent.mkdir(parents=True, exist_ok=True)
                    destino.write_bytes(_git(repo, "show", f"{nova}:{rel}").stdout)
                continue
            if rel in no_remoto:
                alvo.parent.mkdir(parents=True, exist_ok=True)
                alvo.write_bytes(_git(repo, "show", f"{nova}:{rel}").stdout)
            elif alvo.exists():
                alvo.unlink()
    else:
        log("autorreparo: ref antiga do remoto ilegível; árvore mantida como está")
    log(f"autorreparo: .git trocada por clone novo do remoto (a corrompida ficou em {tmp / 'git-corrompido'})")
    return True


def reparar(repo, claude_home, log=print, gc=True, remoto=True):
    repo, claude_home = Path(repo), Path(claude_home)
    res = {"reparados": [], "removidos": [], "sem_copia": [], "reclonado": False}
    ruins, falhou = _fsck(repo)
    if falhou and not ruins:
        # nada solto para consertar: o estrago está em pack
        if remoto:
            log("autorreparo: pack corrompido; trocando a .git por um clone novo")
            res["reclonado"] = reclonar(repo, log=log)
        return res
    if not ruins:
        return res
    log(f"autorreparo: {len(ruins)} objeto(s) corrompido(s) no repo")
    mapa = _caminhos(repo)
    pendentes = []
    for oid in ruins:
        rel = mapa.get(oid)
        if not rel:
            _quarentena(repo, oid)
            res["removidos"].append(oid)
            continue
        tipo, n = _cabecalho(repo, oid)
        bom = _prefixo_que_bate(oid, tipo, n, _candidatos(repo, claude_home, rel)) if tipo else None
        if bom is None:
            pendentes.append(oid)
            continue
        _quarentena(repo, oid)
        r = _git(repo, "hash-object", "-w", "-t", tipo, "--stdin", entrada=bom)
        if r is not None and r.stdout.decode().strip() == oid:
            res["reparados"].append(oid)
        else:
            log(f"autorreparo: hash-object não devolveu {oid}")
            res["sem_copia"].append(oid)
    if pendentes and remoto:
        guardados = {oid: _quarentena(repo, oid) for oid in pendentes}
        _git(repo, "fetch", "--refetch", "origin", timeout=3600)
        for oid, q in guardados.items():
            if _git(repo, "cat-file", "-e", oid) is not None and _git(repo, "cat-file", "-e", oid).returncode == 0:
                res["reparados"].append(oid)
            else:
                shutil.move(str(q), str(_solto(repo, oid)))   # sem cópia boa: devolve como estava
                res["sem_copia"].append(oid)
    else:
        res["sem_copia"] += pendentes
    if gc and (res["reparados"] or res["removidos"]):
        _git(repo, "gc", "--prune=now", timeout=3600)
    if remoto and _fsck(repo)[1]:
        # o que sobrou (ou o pack que o gc acabou de gravar) continua ruim
        log("autorreparo: ainda corrompido depois do reparo; trocando a .git por um clone novo")
        res["reclonado"] = reclonar(repo, log=log)
    log(f"autorreparo: {len(res['reparados'])} reparado(s), {len(res['removidos'])} sem uso removido(s), "
        f"{len(res['sem_copia'])} sem cópia")
    return res
