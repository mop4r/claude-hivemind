"""Histórico do repo enxuto: o GitHub e cada clone guardam só o estado atual, não todas as versões (02/12/2026).

O repo de sync não precisa de histórico: a verdade de cada PC está em ~/.claude e a decisão de três vias usa a
base (state/base.json), não os commits. Mesmo com partes de 4 MB, cada rodada acrescenta versões; em
02/12/2026 o GitHub tinha 3,5 GB, quase tudo versão velha de conversa.

- compactar(): troca a branch main do GitHub por um commit só, com a mesma árvore da ponta (force-with-lease), e
  apaga as branches de trânsito. Só roda quando todos os PCs conhecidos anunciaram no status que sabem adotar
  um histórico reescrito (PC com código antigo pararia de sincronizar e nunca receberia a correção).
- adotar(): o PC que encontra a main reescrita (sem ancestral comum com o HEAD) passa a usá-la sem perder
  nada: o que ele tinha commitado e não enviado continua em ~/.claude, e a base desses arquivos é esquecida
  para a captura da rodada subir de novo (decisão de três vias normal).
- podar(): apaga do .git local o histórico velho que ficou sem referência."""
import hashlib
import json
import subprocess
from pathlib import Path

PROTOCOLO = 1                  # o que o status de cada PC anuncia em "historico" quando sabe adotar
LIMITE_PACK_KIB = 1_500_000    # compactação automática quando o .git passa disso (e todos os PCs prontos)
MARCA_PODAR = "sync-podar"     # .git/sync-podar: a próxima rodada de fundo apaga o histórico velho
TIMEOUT = 1800


def _git(repo, *args, timeout=TIMEOUT):
    # check=False de propósito: quem chama lê o returncode e decide (adiar, logar, tentar na próxima rodada)
    return subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, check=False,
                          encoding="utf-8", errors="replace", timeout=timeout)


def _rev(repo, ref):
    r = _git(repo, "rev-parse", "-q", "--verify", ref + "^{commit}", timeout=60)
    return r.stdout.strip() if r.returncode == 0 and r.stdout.strip() else None


def reescrito(repo, remoto="origin/main") -> bool:
    """A main remota não tem ancestral comum com o HEAD: alguém reescreveu o histórico."""
    head, rem = _rev(repo, "HEAD"), _rev(repo, remoto)
    if not head or not rem:
        return False
    r = _git(repo, "merge-base", head, rem, timeout=300)
    return r.returncode == 1 and not r.stdout.strip()


def _logico(rel: str) -> str:
    base, sep, num = rel.rpartition(".parte-")
    return base if sep and num.isdigit() else rel


def _sha1_logico_em(repo, ref, rel):
    """sha1 do conteúdo (como a base do sync guarda) do arquivo lógico no commit ref: o arquivo ou as partes
    juntadas. None se não existia lá."""
    lista = _git(repo, "ls-tree", "-r", "-z", "--name-only", ref, "--", rel.rsplit("/", 1)[0], timeout=300)
    nomes = [n for n in lista.stdout.split("\0") if n == rel or (n.startswith(rel + ".parte-") and n[len(rel) + 7:].isdigit())]
    if not nomes:
        return None
    nomes.sort(key=lambda n: -1 if n == rel else int(n[len(rel) + 7:]))
    h = hashlib.sha1(usedforsecurity=False)  # nosemgrep: python.lang.security.insecure-hash-algorithms.insecure-hash-algorithm-sha1 -- mesmo hash de conteúdo da base do sync, não segurança
    for n in nomes:
        r = subprocess.run(["git", "-C", str(repo), "cat-file", "blob", f"{ref}:{n}"], capture_output=True, check=False,
                           timeout=600)
        if r.returncode != 0:
            return None
        h.update(r.stdout)
    return h.hexdigest()


def adotar(repo, origem_antes, log=print):
    """Passa a usar a main reescrita. Devolve {caminho lógico (brain/...): base a usar} para os arquivos de
    commits deste PC ainda não enviados, ou None se não deu para adotar agora.

    A base devolvida é o conteúdo do arquivo na ponta antiga do remoto (antes da edição deste PC): assim a
    captura faz a decisão de três vias normal e a edição local sobe sem conflito se ninguém mais mexeu. Não dá
    para só esquecer a base: o desempate do conflito é "vence a mais recente", e o commit da compactação tem a
    hora da compactação, que venceria toda edição local feita antes dela (achado pelo teste instável, 02/12)."""
    repo = Path(repo)
    novo = _rev(repo, "origin/main")
    if not novo:
        return None
    antes_ok = bool(origem_antes and _rev(repo, origem_antes))
    if antes_ok:
        mexidos = _git(repo, "diff", "--name-only", "-z", origem_antes, "HEAD", "--", "brain", timeout=600)
    else:
        # sem a ponta antiga do remoto: tudo o que difere entre o HEAD e a main nova (a captura decide)
        mexidos = _git(repo, "diff", "--name-only", "-z", "HEAD", novo, "--", "brain", timeout=600)
    if mexidos.returncode != 0:
        log(f"sync: histórico reescrito, mas o diff falhou: {mexidos.stderr[-200:]}")
        return None
    rels = {_logico(c): None for c in mexidos.stdout.split("\0") if c}
    if antes_ok:
        rels = {rel: _sha1_logico_em(repo, origem_antes, rel) for rel in rels}
    # --keep: troca índice e árvore pela main nova e recusa se apagaria mudança não commitada
    r = _git(repo, "reset", "-q", "--keep", novo, timeout=600)
    if r.returncode != 0:
        log(f"sync: histórico reescrito, adoção adiada (reset --keep recusou): {r.stderr.strip()[-300:]}")
        return None
    _git(repo, "sparse-checkout", "reapply", timeout=600)   # modo índice: conversas continuam fora do disco
    (repo / ".git" / MARCA_PODAR).write_text(origem_antes or "", encoding="utf-8")
    log(f"sync: histórico do GitHub foi reescrito; clone passou a usá-lo ({len(rels)} arquivo(s) deste PC "
        "voltam pela captura)")
    return rels


def podar(repo, log=print) -> bool:
    """Apaga o histórico velho sem referência (depois de adotar ou compactar). Só na rodada de fundo."""
    repo = Path(repo)
    marca = repo / ".git" / MARCA_PODAR
    if not marca.exists():
        return False
    raso = repo / ".git" / "shallow"
    if raso.exists():
        # o clone raso apontava para um commit do histórico velho: a main nova começa num commit sem pai
        raso.unlink()
    _git(repo, "reflog", "expire", "--expire=now", "--all", timeout=600)
    for grafo in (repo / ".git" / "objects" / "info").glob("commit-graph*"):
        if grafo.is_file():
            grafo.unlink()
        elif grafo.is_dir():
            for f in grafo.iterdir():
                f.unlink()
            grafo.rmdir()
    r = _git(repo, "gc", "--prune=now", "--quiet", timeout=3600)
    _git(repo, "commit-graph", "write", "--reachable", timeout=600)
    ok = r.returncode == 0 and _git(repo, "fsck", "--connectivity-only", timeout=3600).returncode == 0
    if ok:
        marca.unlink()
    log(f"sync: histórico velho apagado do .git local ({'ok' if ok else 'FALHOU, tenta de novo na próxima rodada'})")
    return ok


def pcs_pendentes(pasta_status: Path, agora_ok=None):
    """PCs conhecidos (brain/status/*.json) que ainda não anunciaram que sabem adotar."""
    pendentes = []
    for f in sorted(Path(pasta_status).glob("*.json")):
        try:
            st = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            pendentes.append(f.stem)
            continue
        if not isinstance(st, dict) or int(st.get("historico") or 0) < PROTOCOLO:
            pendentes.append(f.stem)
    return pendentes


def tamanho_pack_kib(repo) -> int:
    r = _git(repo, "count-objects", "-v", timeout=120)
    campos = dict(linha.split(": ", 1) for linha in r.stdout.splitlines() if ": " in linha)
    try:
        return int(campos.get("size-pack", 0)) + int(campos.get("size", 0))
    except ValueError:
        return 0


def compactar(repo, pasta_status, host, log=print, forcar=False):
    """Troca a branch main do GitHub por um commit só com a árvore atual. Exige HEAD == origin/main (rodar logo
    depois de uma rodada boa) e todos os PCs prontos (ou forcar=True, com o usuário sabendo quais param).
    Devolve True se reescreveu."""
    repo = Path(repo)
    pend = pcs_pendentes(pasta_status)
    if pend and not forcar:
        log(f"sync: compactação do histórico adiada; PCs ainda sem o código novo: {', '.join(pend)}")
        return False
    head, rem = _rev(repo, "HEAD"), _rev(repo, "origin/main")
    if not head or head != rem:
        log("sync: compactação do histórico adiada; há commit por enviar ou receber")
        return False
    if _git(repo, "status", "--porcelain", "--untracked-files=no", "--", "brain", timeout=300).stdout.strip():
        log("sync: compactação do histórico adiada; brain/ com mudança não commitada")
        return False
    arvore = _git(repo, "rev-parse", "HEAD^{tree}", timeout=60).stdout.strip()
    c = _git(repo, "commit-tree", arvore, "-m", f"histórico compactado por {host}: só o estado atual", timeout=120)
    novo = c.stdout.strip()
    if c.returncode != 0 or not novo:
        log(f"sync: compactação falhou no commit-tree: {c.stderr[-200:]}")
        return False
    p = _git(repo, "push", f"--force-with-lease=main:{rem}", "origin", f"{novo}:refs/heads/main", timeout=TIMEOUT)
    if p.returncode != 0:
        log(f"sync: compactação não subiu (outro PC enviou antes?): {p.stderr.strip()[-300:]}")
        return False
    remotos = _git(repo, "ls-remote", "--heads", "origin", "transito/*", timeout=120)
    for linha in remotos.stdout.splitlines():
        ref = linha.split("\t")[-1].strip()
        if ref:
            _git(repo, "push", "origin", "--delete", ref, timeout=300)
    _git(repo, "fetch", "-q", "origin", timeout=TIMEOUT)
    _git(repo, "reset", "-q", "--soft", novo, timeout=120)   # mesma árvore: índice e disco não mudam
    (repo / ".git" / MARCA_PODAR).write_text(rem, encoding="utf-8")
    log(f"sync: histórico do GitHub compactado num commit só ({novo[:10]}); os outros PCs adotam na próxima rodada")
    return True
