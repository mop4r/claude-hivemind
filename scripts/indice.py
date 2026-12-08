"""Conversas só no índice do git, sem cópia na árvore de trabalho (02/12/2026).

Antes, cada conversa existia duas vezes no PC: em ~/.claude/projects (onde o Claude escreve) e em
brain/conversations/ no clone do sync (GBs num PC com muitas conversas). Com o sparse-checkout (padrão "non-cone"
que tira só brain/conversations/), essas entradas ficam no índice com skip-worktree: o git as commita,
faz merge e push normalmente, mas nunca as escreve no disco. O sync lê e grava as conversas direto no
índice (hash-object + update-index) e a única cópia em arquivo é a do Claude.

Provado antes de escrever (experimento de 02/12/2026): `git add -A -- cerebro` não encena nada das
entradas fora do padrão; merge sem conflito atualiza o índice sem escrever no disco; só o arquivo em
conflito aparece no disco (com marcadores), e quem resolve o devolve ao índice.

Este módulo trabalha com caminhos físicos do repo (posix, "brain/conversations/<chave>/<nome>"); juntar
e dividir em partes é do partes.py."""
import hashlib
import re
import subprocess
from pathlib import Path

PREFIXO = "brain/conversations/"
PADRAO = "/*\n!/brain/conversations/\n"
GIT_MINIMO = (2, 35)          # sparse-checkout non-cone com merge-ort respeitando skip-worktree
TIMEOUT = 600

_ativos = {}                  # str(repo resolvido) -> Indice


def _git(repo, *args, entrada=None, timeout=TIMEOUT):
    return subprocess.run(["git", "-C", str(repo), *args], input=entrada, capture_output=True, timeout=timeout)


def blob_id(dado: bytes) -> str:
    # SHA-1 aqui é o id de objeto do próprio git (formato do repositório), não uso de segurança
    return hashlib.sha1(b"blob %d\0" % len(dado) + dado, usedforsecurity=False).hexdigest()  # nosemgrep: python.lang.security.insecure-hash-algorithms.insecure-hash-algorithm-sha1 -- id de objeto do git, não segurança


def versao_git():
    try:
        r = subprocess.run(["git", "--version"], capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.TimeoutExpired):
        return None
    m = re.search(r"(\d+)\.(\d+)", r.stdout or "")
    return (int(m.group(1)), int(m.group(2))) if m else None


def _arquivo_padrao(repo: Path) -> Path:
    return Path(repo) / ".git" / "info" / "sparse-checkout"


def configurado(repo) -> bool:
    """O repo está com o sparse-checkout que tira as conversas do disco."""
    repo = Path(repo)
    try:
        padrao = _arquivo_padrao(repo).read_text(encoding="utf-8")
    except OSError:
        return False
    r = _git(repo, "config", "--get", "core.sparseCheckout", timeout=30)
    return r.returncode == 0 and r.stdout.strip() == b"true" and "!/brain/conversations/" in padrao


def registrar(repo):
    """Se o repo está no modo índice, passa a valer para partes.py. Devolve o Indice ou None."""
    chave = str(Path(repo).resolve())
    if chave in _ativos:
        return _ativos[chave]
    if not configurado(repo):
        return None
    ix = Indice(Path(repo))
    _ativos[chave] = ix
    return ix


def esquecer_registro(repo=None):
    """Tira o repo (ou todos) do registro: depois de reclonar ou nos testes."""
    if repo is None:
        _ativos.clear()
    else:
        _ativos.pop(str(Path(repo).resolve()), None)


def localizar(caminho):
    """(Indice, rel físico) quando o caminho é de uma conversa num repo em modo índice."""
    if not _ativos:
        return None
    try:
        p = Path(caminho).resolve()
    except OSError:
        return None
    for raiz, ix in _ativos.items():
        try:
            rel = p.relative_to(raiz).as_posix()
        except ValueError:
            continue
        if rel.startswith(PREFIXO):
            return ix, rel
    return None


def _sujas(repo: Path):
    """Conversas com arquivo no disco diferente do índice (não dá para tirar do disco sem perder)."""
    r = _git(repo, "status", "--porcelain", "-z", "--untracked-files=no", "--", PREFIXO.rstrip("/"))
    return [e[3:] for e in r.stdout.decode("utf-8", "replace").split("\0") if len(e) > 3] if r.returncode == 0 else []


def migrar_cache(repo: Path, arquivo_cache: Path):
    """Ao ligar o modo: o cache de hash do repo era por (tamanho, mtime) dos arquivos; vira pelos ids dos
    blobs no índice, enquanto os arquivos ainda estão no disco e batem com o índice. Sem isso a primeira
    rodada releria todas as conversas do .git (GBs) para recalcular o hash."""
    import json
    try:
        cache = json.loads(Path(arquivo_cache).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return 0
    sujas = set(_sujas(repo))
    ix = Indice(repo)
    n = 0
    for chave, valor in list(cache.items()):
        if not chave.startswith("R:" + PREFIXO) or not isinstance(valor, list) or len(valor) != 2:
            continue
        assinatura, h = valor
        if assinatura and assinatura[0] == "idx":
            continue
        rel = chave[2:]
        fis = ix.fisicos(rel)
        if not fis or any(f in sujas for f in fis):
            continue
        try:
            atual = [[(repo / f).stat().st_size, (repo / f).stat().st_mtime_ns] for f in fis]
        except OSError:
            continue
        if atual == assinatura:
            cache[chave] = [ix.assinatura(rel), h]
            n += 1
    tmp = Path(arquivo_cache).with_name(Path(arquivo_cache).name + ".tmp-sync")
    tmp.write_text(json.dumps(cache, ensure_ascii=False, indent=0, sort_keys=True), encoding="utf-8")
    tmp.replace(arquivo_cache)
    return n


def garantir(repo, log=print, arquivo_cache=None):
    """Liga (ou confere) o modo índice. Idempotente. Só liga com git novo o bastante e sem conversa suja
    no disco. Devolve True se o repo está no modo índice ao final."""
    repo = Path(repo)
    if configurado(repo):
        sobra = [p for p in (repo / PREFIXO).rglob("*") if p.is_file()] if (repo / PREFIXO).is_dir() else []
        if sobra and not _sujas(repo):
            _git(repo, "sparse-checkout", "reapply")   # arquivo que um conflito trouxe de volta ao disco
        registrar(repo)
        return True
    v = versao_git()
    if v is None or v < GIT_MINIMO:
        log(f"sync: git {v} antigo para conversas só no índice (precisa de {GIT_MINIMO}); segue com cópia em disco")
        return False
    sujas = _sujas(repo)
    if sujas:
        log(f"sync: {len(sujas)} conversa(s) com mudança no disco não commitada; modo índice fica para a próxima rodada")
        return False
    if arquivo_cache is not None:
        n = migrar_cache(repo, arquivo_cache)
        log(f"sync: cache de hash de {n} conversa(s) convertido para o modo índice")
    _arquivo_padrao(repo).parent.mkdir(parents=True, exist_ok=True)
    _arquivo_padrao(repo).write_text(PADRAO, encoding="utf-8", newline="\n")
    _git(repo, "config", "core.sparseCheckout", "true")
    _git(repo, "config", "core.sparseCheckoutCone", "false")
    r = _git(repo, "sparse-checkout", "reapply")
    if r.returncode != 0:
        log(f"sync: sparse-checkout reapply falhou: {r.stderr.decode('utf-8', 'replace')[-300:]}")
    sobra = [p for p in (repo / PREFIXO).rglob("*") if p.is_file()] if (repo / PREFIXO).is_dir() else []
    log(f"sync: conversas agora só no índice do git (cópia em disco removida; {len(sobra)} arquivo(s) ficaram)")
    registrar(repo)
    return True


class Indice:
    """Entradas de brain/conversations/ no índice (estágio 0), carregadas uma vez e mantidas em dia pelas
    gravações deste processo. Quem muda o índice por fora (merge, reset) chama invalidar()."""

    def __init__(self, repo: Path):
        self.repo = Path(repo)
        self._oids = None
        self._tam = {}

    # ---- leitura do índice -------------------------------------------------------------------
    def invalidar(self):
        self._oids = None

    def oids(self):
        if self._oids is None:
            r = _git(self.repo, "ls-files", "-s", "-z", "--", PREFIXO.rstrip("/"))
            mapa = {}
            for entrada in r.stdout.decode("utf-8", "replace").split("\0"):
                if not entrada:
                    continue
                meta, _, caminho = entrada.partition("\t")
                partes_meta = meta.split()
                if len(partes_meta) == 3 and partes_meta[2] == "0":
                    mapa[caminho] = partes_meta[1]
            self._oids = mapa
        return self._oids

    def fisicos(self, logico: str):
        """Caminhos físicos de um arquivo lógico: ele mesmo ou as partes, em ordem."""
        o = self.oids()
        if logico in o:
            return [logico]
        prefixo = logico + ".parte-"
        achadas = [c for c in o if c.startswith(prefixo) and c[len(prefixo):].isdigit()]
        return sorted(achadas, key=lambda c: int(c[len(prefixo):]))

    def assinatura(self, logico: str):
        return ["idx", [self.oids()[f] for f in self.fisicos(logico)]]

    def tamanho(self, fisico: str) -> int:
        oid = self.oids().get(fisico)
        if oid is None:
            return 0
        if oid not in self._tam:
            r = _git(self.repo, "cat-file", "-s", oid, timeout=60)
            self._tam[oid] = int(r.stdout.strip() or 0) if r.returncode == 0 else 0
        return self._tam[oid]

    def ler(self, fisico: str) -> bytes:
        oid = self.oids().get(fisico)
        if oid is None:
            raise FileNotFoundError(fisico)
        r = _git(self.repo, "cat-file", "blob", oid)
        if r.returncode != 0:
            raise OSError(f"git cat-file {oid} ({fisico}): {r.stderr.decode('utf-8', 'replace')[-200:]}")
        return r.stdout

    # ---- escrita no índice -------------------------------------------------------------------
    def gravar(self, fisico: str, dado: bytes) -> bool:
        """Põe o conteúdo no índice (skip-worktree). Não chama o git se já é igual. Devolve se mudou."""
        oid = blob_id(dado)
        if self.oids().get(fisico) == oid:
            return False
        r = _git(self.repo, "hash-object", "-w", "--no-filters", "--stdin", entrada=dado)
        if r.returncode != 0 or r.stdout.decode().strip() != oid:
            raise OSError(f"git hash-object falhou para {fisico}: {r.stderr.decode('utf-8', 'replace')[-200:]}")
        if fisico not in self.oids():
            # só num conflito de merge (estágios 1-3, sem estágio 0): tira os estágios antes de pôr o resolvido.
            # Fora disso o --cacheinfo troca a entrada de uma vez, sem janela em que a conversa some do índice
            # (uma tela azul nessa janela faria a rodada seguinte commitar o apagamento).
            u = _git(self.repo, "ls-files", "-u", "--", fisico, timeout=120)
            if u.returncode == 0 and u.stdout.strip():
                _git(self.repo, "update-index", "--force-remove", "--", fisico, timeout=120)
        r = _git(self.repo, "update-index", "--add", "--cacheinfo", f"100644,{oid},{fisico}", timeout=120)
        if r.returncode != 0:
            raise OSError(f"git update-index falhou para {fisico}: {r.stderr.decode('utf-8', 'replace')[-200:]}")
        _git(self.repo, "update-index", "--skip-worktree", "--", fisico, timeout=120)
        no_disco = self.repo / fisico
        if no_disco.is_file():
            no_disco.unlink()   # cópia que um conflito trouxe ao disco: a verdade agora é o índice
        self._tam[oid] = len(dado)
        self.oids()[fisico] = oid
        return True

    def remover(self, fisico: str) -> bool:
        if fisico not in self.oids():
            return False
        _git(self.repo, "update-index", "--force-remove", "--", fisico, timeout=120)
        no_disco = self.repo / fisico
        if no_disco.is_file():
            no_disco.unlink()
        del self.oids()[fisico]
        return True
