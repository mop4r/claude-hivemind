"""Conversas acima de PARTE_BYTES vão para o repo em partes (<nome>.parte-001, -002...).

Como a conversa só cresce no fim, as partes antigas ficam idênticas a cada versão (o git não guarda
de novo) e só a última muda. No reflexo, as partes são juntadas de volta no arquivo original.

Partes pequenas de propósito (02/12/2026): com 90 MB, a conversa abaixo de 90 MB ia inteira a cada
rodada de 10 min, e a última parte chegava a 90 MB; cada rodada guardava até 85 MB para ~100 KB
novos, e o histórico do repo passou de 200 GB (4,2 GB em disco, ~1 GB por dia de objetos soltos).
Com 4 MB, cada rodada guarda no máximo 4 MB por conversa ativa. O GitHub recusa arquivo > 100 MB.

Modo índice (indice.py, 02/12/2026): no repo com sparse-checkout, as conversas não existem no disco do
clone; as funções abaixo leem e gravam direto no índice do git quando o caminho é de uma conversa."""
import contextlib
import hashlib
import os
import re
import shutil
from pathlib import Path

import indice

PARTE_BYTES = 4_000_000
_RE_PARTE = re.compile(r"\.parte-(\d{3,})$")
BLOCO = 1 << 20


def is_parte(name: str) -> bool:
    return bool(_RE_PARTE.search(name))


def nome_logico(name: str) -> str:
    return _RE_PARTE.sub("", name)


def partes_de(logico: Path):
    """Partes existentes de um arquivo lógico, em ordem."""
    if not logico.parent.is_dir():
        return []
    prefixo = logico.name + ".parte-"
    achadas = [p for p in logico.parent.iterdir() if p.name.startswith(prefixo) and is_parte(p.name)]
    return sorted(achadas, key=lambda p: int(_RE_PARTE.search(p.name).group(1)))


def _no_indice(logico):
    return indice.localizar(logico)


def existe(logico: Path) -> bool:
    a = _no_indice(logico)
    if a:
        return bool(a[0].fisicos(a[1]))
    return logico.is_file() or bool(partes_de(logico))


def pedacos(logico: Path):
    """Arquivos físicos que compõem o lógico (o próprio arquivo ou as partes)."""
    return [logico] if logico.is_file() else partes_de(logico)


def tamanho(logico: Path) -> int:
    a = _no_indice(logico)
    if a:
        return sum(a[0].tamanho(f) for f in a[0].fisicos(a[1]))
    return sum(p.stat().st_size for p in pedacos(logico))


def ler_blocos(logico: Path):
    a = _no_indice(logico)
    if a:
        for f in a[0].fisicos(a[1]):
            yield a[0].ler(f)
        return
    for p in pedacos(logico):
        with open(p, "rb") as f:
            while True:
                b = f.read(BLOCO)
                if not b:
                    break
                yield b


def sha1(logico: Path) -> str:
    h = hashlib.sha1(usedforsecurity=False)  # nosemgrep: insecure-hash-algorithm-sha1 -- o mesmo hash que o resto do sync usa para comparar conteudo, nao e uso de seguranca
    for b in ler_blocos(logico):
        h.update(b)
    return h.hexdigest()


def remover(logico: Path):
    a = _no_indice(logico)
    if a:
        for f in a[0].fisicos(a[1]):
            a[0].remover(f)
        return
    for p in [logico] + partes_de(logico):
        with contextlib.suppress(FileNotFoundError):  # melhor esforco: falhar aqui nao muda o resultado
            p.unlink()


def _substituir(tmp: Path, destino: Path):
    for tentativa in range(5):
        try:
            os.replace(tmp, destino)
            return
        except PermissionError:
            if tentativa == 4:
                raise
            import time
            time.sleep(0.2)


def gravar_no_repo(origem: Path, logico: Path, limite: int = None):
    """Copia um arquivo local para o repo; acima do limite, em partes."""
    limite = limite or PARTE_BYTES
    a = _no_indice(logico)
    if a:
        _gravar_no_indice(a[0], a[1], origem, limite)
        return
    logico.parent.mkdir(parents=True, exist_ok=True)
    total = origem.stat().st_size
    if total <= limite:
        for p in partes_de(logico):
            p.unlink()
        tmp = logico.with_name(logico.name + ".tmp-sync")
        shutil.copyfile(origem, tmp)
        _substituir(tmp, logico)
        return
    if logico.is_file():
        logico.unlink()
    n = 0
    with open(origem, "rb") as f:
        while True:
            dado = f.read(limite)
            if not dado:
                break
            n += 1
            parte = logico.with_name(f"{logico.name}.parte-{n:03d}")
            if not (parte.is_file() and parte.stat().st_size == len(dado) and parte.read_bytes() == dado):
                tmp = parte.with_name(parte.name + ".tmp-sync")
                tmp.write_bytes(dado)
                _substituir(tmp, parte)
    for p in partes_de(logico)[n:]:
        p.unlink()


def _gravar_no_indice(ix, rel: str, origem: Path, limite: int):
    """Mesma divisão do modo arquivo, no índice: a parte igual à que já está lá não chama o git."""
    antigos = ix.fisicos(rel)
    with open(origem, "rb") as f:
        dado = f.read(limite + 1)
        if len(dado) <= limite:
            ix.gravar(rel, dado)
            for p in antigos:
                if p != rel:
                    ix.remover(p)
            return
        if rel in antigos:
            ix.remover(rel)
        f.seek(0)
        n = 0
        while True:
            pedaco = f.read(limite)
            if not pedaco:
                break
            n += 1
            ix.gravar(f"{rel}.parte-{n:03d}", pedaco)
    for p in ix.fisicos(rel)[n:]:
        ix.remover(p)


def gravar_no_local(logico: Path, destino: Path):
    """Junta as partes (ou copia o arquivo) do repo para o local, de forma atômica."""
    destino.parent.mkdir(parents=True, exist_ok=True)
    tmp = destino.with_name(destino.name + ".tmp-sync")
    with open(tmp, "wb") as out:
        for b in ler_blocos(logico):
            out.write(b)
    _substituir(tmp, destino)
