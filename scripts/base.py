"""Sincronização de três vias: local x repo x base (o hash de cada arquivo na última vez que
este PC sincronizou).

- Captura: só sobe o que mudou AQUI desde a base. Arquivo velho de um PC parado nunca mais
  passa por cima do novo (cópia sem base fazia um PC parado apagar linhas novas dos outros).
- Conflito (mudou aqui e no repo): vence a edição mais recente; a perdedora vai para
  brain/conflicts/<data>/<pc>/. MEMORY.md junta as linhas dos dois. Conversa: vence a maior.
  Editado de um lado e apagado do outro: a edição vence.
- Reflexo: escreve a versão do repo onde o local não mudou desde a base; o que saiu do repo sai
  daqui também, para a lixeira do hivemind (menos conversas, que nunca são apagadas por propagação).
- Primeira rodada de um PC (sem base): arquivo local igual a alguma versão antiga do repo é
  cópia velha, e o repo vence sem conflito; se essa cópia velha nem existe mais no repo, é
  arquivo que foi apagado nos outros PCs e sai daqui também (vai para a lixeira)."""
import contextlib
import datetime
import hashlib
import json
import os
import re
import shutil
import subprocess
import tempfile
import time
from pathlib import Path

import cerebro
import indice
import partes

VERSAO = "0.1.0"
RX_PC = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}")


class Estado:
    """base e cache de hash deste PC (state/base.json e state/hashcache.json da pasta do hivemind)."""

    def __init__(self, ctx):
        self.ctx = ctx
        self.f_base = ctx.estado / "base.json"
        self.f_cache = ctx.estado / "hashcache.json"
        self.tem_base = self.f_base.exists()
        self.base = _ler_json(self.f_base, {})
        self.cache = _ler_json(self.f_cache, {})
        self._historico = None

    def salvar(self):
        _gravar_json(self.f_base, self.base)
        vivos = {k: v for k, v in self.cache.items() if not k.startswith("L:") or Path(k[2:]).exists()}
        _gravar_json(self.f_cache, vivos)

    def hash_local(self, p: Path):
        try:
            st = p.stat()
        except OSError:
            return None
        chave = "L:" + str(p)
        assinatura = [st.st_size, st.st_mtime_ns]
        c = self.cache.get(chave)
        if c and c[:2] == assinatura:
            return c[2]
        h = partes.sha1(p) if p.is_file() else None
        if h:
            self.cache[chave] = assinatura + [h]
        return h

    def hash_repo(self, rel: str):
        logico = self.ctx.repo / rel
        a = indice.localizar(logico)
        if a:  # modo índice: a assinatura são os ids dos blobs (não há arquivo no disco)
            assinatura = a[0].assinatura(a[1])
            if not assinatura[1]:
                return None
            chave = "R:" + rel
            c = self.cache.get(chave)
            if c and c[0] == assinatura:
                return c[1]
            h = partes.sha1(logico)
            self.cache[chave] = [assinatura, h]
            return h
        pedacos = partes.pedacos(logico)
        if not pedacos:
            return None
        assinatura = [[q.stat().st_size, q.stat().st_mtime_ns] for q in pedacos]
        chave = "R:" + rel
        c = self.cache.get(chave)
        if c and c[0] == assinatura:
            return c[1]
        h = partes.sha1(logico)
        self.cache[chave] = [assinatura, h]
        return h

    def historico(self):
        """blob ids de tudo o que já passou pelo repo (menos conversas): reconhece cópia velha."""
        if self._historico is None:
            r = git(self.ctx.repo, "log", "--all", "--format=", "--raw", "--no-abbrev", "--no-renames",
                    "--", f"{cerebro.RAIZ}/memory", f"{cerebro.RAIZ}/skills", f"{cerebro.RAIZ}/CLAUDE.md",
                    f"{cerebro.RAIZ}/extras", timeout=180)
            blobs = set()
            for linha in (r.stdout if r else "").splitlines():
                campos = linha.split()
                if len(campos) >= 4 and linha.startswith(":"):
                    blobs.add(campos[3])
            self._historico = blobs
        return self._historico


class Resumo:
    def __init__(self):
        self.enviados, self.apagados_repo, self.recebidos, self.apagados_local = [], [], [], []
        self.conflitos, self.copias_velhas = [], []
        self.erro = ""  # por que o passo central (merge ou envio) falhou nesta rodada
        self.base_esquecer = {}  # histórico reescrito: {arquivo deste PC não enviado: base antes da edição dele}
        self.origem_antes = None    # ponta da branch remota antes do fetch desta rodada

    def avisos(self):
        out = []
        if self.conflitos:
            out.append(f"{len(self.conflitos)} conflict(s) resolved automatically: " +
                       "; ".join(self.conflitos[:6]) + (" ..." if len(self.conflitos) > 6 else ""))
        return out


# ---- utilidades -----------------------------------------------------------------------------

def _ler_json(f: Path, padrao):
    try:
        return json.loads(f.read_text(encoding="utf-8"))
    except Exception:
        return padrao


GRAVAR_TENTATIVAS = 6


def _dormir(segundos):
    time.sleep(segundos)


def _gravar_json(f: Path, dado):
    """Grava inteiro ou não grava. Duas sessões gravando o mesmo estado no mesmo instante: no Windows o
    os.replace dá "Acesso negado" enquanto o outro processo segura o arquivo (de 1 a 4 rodadas por dia
    morriam assim). Temporário por processo e algumas tentativas curtas."""
    f.parent.mkdir(parents=True, exist_ok=True)
    tmp = f.with_name(f"{f.name}.{os.getpid()}.tmp-sync")
    tmp.write_text(json.dumps(dado, ensure_ascii=False, indent=0, sort_keys=True), encoding="utf-8")
    for tentativa in range(1, GRAVAR_TENTATIVAS + 1):
        try:
            os.replace(tmp, f)
            return
        except PermissionError:
            if tentativa == GRAVAR_TENTATIVAS:
                with contextlib.suppress(OSError):  # melhor esforco: falhar aqui nao muda o resultado
                    tmp.unlink()
                raise
            _dormir(0.1 * tentativa)


def git(repo: Path, *args, timeout=60):
    try:
        return subprocess.run(["git", "-C", str(repo), *args], capture_output=True, timeout=timeout,
                              text=True, encoding="utf-8", errors="replace")
    except (subprocess.TimeoutExpired, FileNotFoundError):
        return None


def git_bytes(repo: Path, *args, timeout=60):
    try:
        r = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, timeout=timeout)
        return r
    except (subprocess.TimeoutExpired, FileNotFoundError):
        return None


def blob_id(dado: bytes) -> str:
    return hashlib.sha1(b"blob %d\0" % len(dado) + dado, usedforsecurity=False).hexdigest()  # nosemgrep: insecure-hash-algorithm-sha1 -- id de objeto do git (formato do git), nao e uso de seguranca


def eh_copia_velha(estado: Estado, p: Path) -> bool:
    try:
        dado = p.read_bytes()
    except OSError:
        return False
    hist = estado.historico()
    return blob_id(dado) in hist or blob_id(dado.replace(b"\r\n", b"\n")) in hist


def juntar_linhas(a: bytes, b: bytes) -> bytes:
    """MEMORY.md: as linhas de a, depois as de b que a não tem (comparando sem \\r)."""
    la = a.replace(b"\r\n", b"\n").split(b"\n")
    vistos = {x.strip() for x in la if x.strip()}
    extra = [x for x in b.replace(b"\r\n", b"\n").split(b"\n") if x.strip() and x.strip() not in vistos]
    corpo = b"\n".join(la).rstrip(b"\n")
    if extra:
        corpo += b"\n" + b"\n".join(extra)
    return corpo + b"\n"


def so_acrescentou(base_: bytes, lado: bytes) -> bool:
    """O lado manteve todas as linhas da base, na ordem, e só pôs linhas novas entre elas ou no fim."""
    linhas = iter(lado.replace(b"\r\n", b"\n").split(b"\n"))
    return all(any(x == linha for x in linhas) for linha in base_.replace(b"\r\n", b"\n").split(b"\n"))


def juntar_tres_vias(ours: bytes, base_: bytes, theirs: bytes):
    """Texto em que os dois lados SÓ acrescentaram (regras de uma skill, registro de instalação): fica com
    as linhas dos dois, sem repetir nada. Se algum lado reescreveu ou apagou linha da base, devolve None e
    vale a regra de sempre (vence a edição mais recente, a outra vai para conflitos/): juntar duas
    reescritas deixaria as duas versões do mesmo trecho no arquivo."""
    if not (so_acrescentou(base_, ours) and so_acrescentou(base_, theirs)):
        return None
    with tempfile.TemporaryDirectory() as d:
        nomes = []
        for nome, dado in (("aqui", ours), ("base", base_), ("la", theirs)):
            arq = Path(d) / nome
            arq.write_bytes(dado)
            nomes.append(str(arq))
        try:
            r = subprocess.run(["git", "merge-file", "-p", "--union", *nomes], capture_output=True, timeout=60)
        except (subprocess.TimeoutExpired, FileNotFoundError):
            return None
    return r.stdout if 0 <= r.returncode < 128 else None


def tempo_repo(ctx, rel: str, ref="HEAD"):
    """Hora (epoch) do último commit que mexeu no arquivo (ou nas partes dele)."""
    r = git(ctx.repo, "log", "-1", "--format=%ct", ref, "--", rel, rel + ".parte-*")
    try:
        return int(r.stdout.strip())
    except Exception:
        try:
            return max(q.stat().st_mtime for q in partes.pedacos(ctx.repo / rel))
        except (ValueError, OSError):
            return 0


def _guardar_perdedora(ctx, host_perdedor: str, rel: str, dado: bytes, quando: str):
    destino = ctx.repo / cerebro.RAIZ / "conflicts" / quando / host_perdedor / rel[len(cerebro.RAIZ) + 1:]
    destino.parent.mkdir(parents=True, exist_ok=True)
    destino.write_bytes(dado)


def _arquivar_local(ctx, p: Path, motivo: str):
    """Tira um arquivo do lugar sem apagar: vai para a lixeira do hivemind, trash/<motivo>-<data>/."""
    try:
        rel = p.relative_to(ctx.home)
    except ValueError:
        rel = Path(p.name)
    destino = ctx.lixeira / f"{motivo}-{datetime.date.today():%Y-%m-%d}" / rel
    if destino.exists():
        destino = destino.with_name(f"{destino.name}.{time.time_ns()}")
    destino.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(str(p), str(destino))


def _escrever_local(p: Path, dado: bytes):
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(p.name + ".tmp-sync")
    tmp.write_bytes(dado)
    os.replace(tmp, p)


def _ler_repo(ctx, rel) -> bytes:
    return b"".join(partes.ler_blocos(ctx.repo / rel))


# ---- captura --------------------------------------------------------------------------------

def capturar(ctx, estado: Estado, host: str):
    loc = cerebro.mapa_local(ctx)
    rep = cerebro.mapa_repo(ctx)
    res = Resumo()
    quando = f"{datetime.date.today():%Y-%m-%d}"
    for rel in sorted(set(loc) | set(estado.base)):
        tipo = loc[rel][1] if rel in loc else ("conversa" if rel.startswith(f"{cerebro.RAIZ}/conversations/") else "normal")
        caminho = loc[rel][0] if rel in loc else None
        L = estado.hash_local(caminho) if caminho else None
        B = estado.base.get(rel)
        if L == B:
            continue
        R = estado.hash_repo(rel) if rel in rep else None
        if L is None:  # apagado aqui
            if tipo == "conversa":
                continue
            if R is not None and R == B:
                partes.remover(ctx.repo / rel)
                res.apagados_repo.append(rel)
            continue  # se o repo mudou, a edição do outro lado vence (volta no reflexo)
        if R == L:
            continue
        if not estado.tem_base and B is None and tipo == "normal" and eh_copia_velha(estado, caminho):
            # primeira rodada: cópia velha do que já passou pelo repo
            if R is None:
                _arquivar_local(ctx, caminho, "removed-elsewhere")
                res.apagados_local.append(rel)
            else:
                partes.gravar_no_local(ctx.repo / rel, caminho)
                res.copias_velhas.append(rel)
            continue
        if R is None or R == B:
            partes.gravar_no_repo(caminho, ctx.repo / rel)
            res.enviados.append(rel)
            continue
        _resolver(ctx, rel, tipo, caminho, host, quando, res)
    return res


def _resolver(ctx, rel, tipo, caminho: Path, host, quando, res):
    """Mudou aqui e no repo desde a base: decide e deixa os dois lados iguais."""
    logico = ctx.repo / rel
    if tipo == "conversa":
        if caminho.stat().st_size >= partes.tamanho(logico):
            partes.gravar_no_repo(caminho, logico)
        else:
            partes.gravar_no_local(logico, caminho)
            res.recebidos.append(rel)
        return
    local = caminho.read_bytes()
    remoto = _ler_repo(ctx, rel)
    if caminho.name == "MEMORY.md":
        junto = juntar_linhas(remoto, local)
        _escrever_local(caminho, junto)
        partes.gravar_no_repo(caminho, logico)
        res.conflitos.append(f"{rel} (lines from both sides merged)")
        return
    t_local = caminho.stat().st_mtime
    t_repo = tempo_repo(ctx, rel)
    if t_local >= t_repo:
        _guardar_perdedora(ctx, "repo", rel, remoto, quando)
        partes.gravar_no_repo(caminho, logico)
        res.conflitos.append(f"{rel} (this PC's version won)")
    else:
        _guardar_perdedora(ctx, host, rel, local, quando)
        _escrever_local(caminho, remoto)
        res.conflitos.append(f"{rel} (another PC's version won)")


# ---- merge do git com conflito --------------------------------------------------------------

def resolver_merge(ctx, host: str, res: Resumo):
    """Depois de um `git merge` com conflito: resolve arquivo por arquivo e conclui o merge."""
    r = git(ctx.repo, "diff", "--name-only", "--diff-filter=U", "-z")
    nomes = [n for n in (r.stdout if r else "").split("\0") if n]
    quando = f"{datetime.date.today():%Y-%m-%d}"
    for path in nomes:
        ours = _estagio(ctx, 2, path)
        theirs = _estagio(ctx, 3, path)
        if not path.startswith(cerebro.RAIZ + "/"):
            vencedor = theirs if theirs is not None else ours
        elif ours is None or theirs is None:
            vencedor = ours if ours is not None else theirs  # edição vence apagamento
        elif path.startswith(f"{cerebro.RAIZ}/conversations/"):
            vencedor = ours if len(ours) >= len(theirs) else theirs
        elif path.startswith(f"{cerebro.RAIZ}/origins/") and path.endswith(".json"):
            vencedor = json.dumps(sorted(set(_lista(ours)) | set(_lista(theirs))), indent=0).encode()
        elif (path.endswith(".md") and (base_ := _estagio(ctx, 1, path)) is not None
              and (junto := juntar_tres_vias(ours, base_, theirs)) is not None):
            # 13/11/2026: "vence a mais recente" num .md em que os dois PCs acrescentaram regras tirava do
            # arquivo as regras do outro lado (ficavam só em conflitos/). Acréscimo dos dois lados se junta;
            # reescrita e código seguem na regra de sempre.
            vencedor = junto
            res.conflitos.append(f"{path} (lines from both sides merged)")
            local = cerebro.local_de(ctx, partes.nome_logico(path))
            if local is not None and local.exists():
                _escrever_local(local, junto)
        elif path.endswith("/MEMORY.md"):
            vencedor = juntar_linhas(theirs, ours)
            res.conflitos.append(f"{path} (lines from both sides merged)")
        else:
            local = cerebro.local_de(ctx, partes.nome_logico(path))
            t_ours = local.stat().st_mtime if local and local.exists() else time.time()
            lr = git(ctx.repo, "log", "-1", "--format=%ct%x09%s", "MERGE_HEAD", "--", path)
            t_theirs, _, assunto = (lr.stdout.strip() if lr else "").partition("\t")
            host_theirs = assunto.split("auto-sync from ")[-1].split(" ")[0] if "auto-sync from " in assunto else "other-pc"
            if not RX_PC.fullmatch(host_theirs):
                host_theirs = "other-pc"   # vira nome de pasta: só o formato de id de PC
            try:
                t_theirs = int(t_theirs)
            except ValueError:
                t_theirs = 0
            if t_ours >= t_theirs:
                vencedor = ours
                _guardar_perdedora(ctx, host_theirs, path, theirs, quando)
                res.conflitos.append(f"{path} (this PC's version won)")
            else:
                vencedor = theirs
                _guardar_perdedora(ctx, host, path, ours, quando)
                res.conflitos.append(f"{path} ({host_theirs}'s version won)")
                if local is not None and not partes.is_parte(path):
                    _escrever_local(local, theirs)
        a = indice.localizar(ctx.repo / path)
        if a:  # modo índice: o vencedor volta para o índice e a cópia que o conflito pôs no disco sai
            a[0].gravar(a[1], vencedor)
            continue
        destino = ctx.repo / path
        destino.parent.mkdir(parents=True, exist_ok=True)
        destino.write_bytes(vencedor)
        git(ctx.repo, "add", "--", path)
    git(ctx.repo, "add", "-A", "--", *pathspec_sem_conversas(ctx.repo))
    c = git(ctx.repo, "commit", "-q", "--no-edit")
    return c is not None and c.returncode == 0


def pathspec_sem_conversas(repo):
    """O que o `git add -A` do sync pode encenar. No modo índice, as conversas ficam de fora: elas só mudam
    pelo índice (partes.py), e um `add -A` que as visse sem arquivo no disco encenaria o apagamento de
    todas (trava de segurança, mesmo que o sparse-checkout já as esconda)."""
    if indice.registrar(repo) is not None:
        return [cerebro.RAIZ, ":(exclude)" + indice.PREFIXO.rstrip("/")]
    return [cerebro.RAIZ]


def _estagio(ctx, n, path):
    r = git_bytes(ctx.repo, "show", f":{n}:{path}")
    return r.stdout if r is not None and r.returncode == 0 else None


def _lista(dado: bytes):
    try:
        return json.loads(dado.decode("utf-8"))
    except Exception:
        return []


# ---- reflexo --------------------------------------------------------------------------------

def refletir(ctx, estado: Estado, res: Resumo):
    loc = cerebro.mapa_local(ctx)
    rep = cerebro.mapa_repo(ctx)
    for rel in sorted(set(rep) | set(estado.base) | set(loc)):
        tipo = rep.get(rel) or (loc[rel][1] if rel in loc else ("conversa" if "/conversations/" in rel else "normal"))
        caminho = loc[rel][0] if rel in loc else cerebro.local_de(ctx, rel)
        if caminho is None:
            continue
        R = estado.hash_repo(rel) if rel in rep else None
        L = estado.hash_local(caminho) if caminho.exists() else None
        B = estado.base.get(rel)
        if R == L:
            if R is None:
                estado.base.pop(rel, None)
            else:
                estado.base[rel] = R
            continue
        if L is not None and L != B:
            # mudou aqui depois da captura (outra sessão escrevendo): fica para a próxima rodada.
            # Conversa que só cresceu aqui também cai neste caso e sobe na próxima captura.
            continue
        if R is None:
            if tipo == "conversa":
                continue
            if L is not None:
                _arquivar_local(ctx, caminho, "removed-elsewhere")
                res.apagados_local.append(rel)
            estado.base.pop(rel, None)
            continue
        if tipo == "conversa" and L is not None and partes.tamanho(ctx.repo / rel) < caminho.stat().st_size:
            # nunca encolher conversa: a versão menor veio de um PC desatualizado. O local fica, e
            # a maior volta para o repo (sobe no commit da próxima rodada).
            partes.gravar_no_repo(caminho, ctx.repo / rel)
            estado.base[rel] = L
            continue
        partes.gravar_no_local(ctx.repo / rel, caminho)
        estado.base[rel] = estado.hash_local(caminho)
        res.recebidos.append(rel)
