"""Ponta a ponta do aviso de conversa de outro PC: dois PCs simulados, git de verdade, repo central local (no
lugar do GitHub). Nada toca o GitHub nem o ~/.claude real.
Rodar na raiz do repo: python -I tests/e2e_dois_pcs.py  (leva ~1 min)."""
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

PY = sys.executable
APP = Path(__file__).resolve().parent.parent
HERE = Path(__file__).resolve().parent
W = Path(tempfile.gettempdir()) / "hivemind-e2e-dois-pcs"
OK = []


def sh(*cmd, cwd=None):
    r = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True)
    if r.returncode != 0:
        raise SystemExit(f"falhou: {cmd}\n{r.stdout}\n{r.stderr}")
    return r.stdout


def prepara():
    if W.exists():
        shutil.rmtree(W, onerror=lambda f, p, e: (os.chmod(p, 0o666), f(p)))
    sh("git", "init", "-q", "--bare", "-b", "main", str(W / "origem.git"))
    pcs = {}
    for host, user in (("PC-A", "Ana Silva"), ("PC-B", "bruno")):
        pasta = W / host / "hivemind"
        home = W / host / "Users" / user
        (home / ".claude" / "projects").mkdir(parents=True)
        sh("git", "clone", "-q", str(W / "origem.git"), str(pasta / "brain"))
        sh("git", "symbolic-ref", "HEAD", "refs/heads/main", cwd=pasta / "brain")
        sh("git", "config", "user.email", "t@t", cwd=pasta / "brain")
        sh("git", "config", "user.name", host, cwd=pasta / "brain")
        pcs[host] = (pasta, home)
    return pcs


def sessao(pcs, host, label, sid=None):
    pasta, home = pcs[host]
    cmd = [PY, "-I", str(HERE / "run_as.py"), str(APP), host, str(home), str(pasta), label] + ([sid] if sid else [])
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode != 0:
        raise SystemExit(f"sync falhou em {host}: {r.stderr}")
    log = (pasta / "hivemind.log").read_text(encoding="utf-8")
    erros = [linha for linha in log.splitlines() if "exception" in linha or "NOT synced" in linha]
    if erros:
        raise SystemExit(f"log com erro em {host}: {erros}")
    if not r.stdout.strip():
        return []
    ctx = json.loads(r.stdout)["hookSpecificOutput"]["additionalContext"]
    return [linha for linha in ctx.splitlines() if linha.startswith("- sessionId")]


def conversa(pcs, host, sid, texto):
    _pasta, home = pcs[host]
    # o nome que o Claude Code da a pasta de projeto: todo caractere que nao e letra ou numero vira "-" (o runner do
    # Windows tem home com nome curto, RUNNER~1, e um "~" deixado no nome faz a chave ser recusada)
    proj = home / ".claude" / "projects" / (re.sub(r"[^A-Za-z0-9]", "-", str(home)) + "-code")
    proj.mkdir(parents=True, exist_ok=True)
    linha = {"type": "user", "cwd": str(home / "code"), "message": {"role": "user", "content": texto}}
    (proj / f"{sid}.jsonl").write_text(json.dumps(linha, ensure_ascii=False) + "\n", encoding="utf-8")


def abre_e_fecha(pcs, host, sid, texto):
    """Uma conversa inteira: SessionStart (com o id dela), mensagem, SessionEnd. Devolve o aviso do SessionStart."""
    aviso = sessao(pcs, host, "session-start", sid)
    conversa(pcs, host, sid, texto)
    sessao(pcs, host, "session-end")
    return aviso


def confere(nome, cond, detalhe=""):
    OK.append((nome, cond))
    print(("PASSOU " if cond else "FALHOU ") + nome + (f"  -> {detalhe}" if detalhe and not cond else ""))


def main():
    pcs = prepara()
    A, B = "PC-A", "PC-B"

    a1 = abre_e_fecha(pcs, A, "a1", "primeira conversa no PC A")
    confere("1. primeira conversa do PC A: nenhum aviso", a1 == [], a1)
    a2 = abre_e_fecha(pcs, A, "a2", "segunda conversa no PC A")
    confere("2. conversa seguinte no MESMO PC: nenhum aviso", a2 == [], a2)
    a3 = abre_e_fecha(pcs, A, "a3", "terceira")
    confere("3. terceira conversa no mesmo PC: nenhum aviso", a3 == [], a3)

    b1 = abre_e_fecha(pcs, B, "b1", "primeira no PC B")
    ids_b1 = sorted(linha.split()[2] for linha in b1)
    confere("4. PC B ve as 3 conversas do PC A", ids_b1 == ["a1", "a2", "a3"], b1)
    confere("5. aviso no PC B diz 'from PC PC-A'", b1 and all("from PC PC-A" in linha for linha in b1), b1)
    b2 = abre_e_fecha(pcs, B, "b2", "segunda no PC B")
    confere("6. PC B nao repete aviso nem anuncia a propria b1", b2 == [], b2)

    a4 = abre_e_fecha(pcs, A, "a4", "quarta no A")
    ids_a4 = sorted(linha.split()[2] for linha in a4)
    confere("7. PC A ve so b1 e b2, vindas do PC B", ids_a4 == ["b1", "b2"], a4)
    confere("8. aviso no PC A diz 'from PC PC-B'", a4 and all("from PC PC-B" in linha for linha in a4), a4)

    # o usuario retoma b1 no PC A: SessionStart com id b1, a conversa continua aqui
    sessao(pcs, A, "session-start", "b1")
    _p, home_a = pcs[A]
    jsonl = next((home_a / ".claude" / "projects").rglob("b1.jsonl"))
    with open(jsonl, "a", encoding="utf-8") as f:
        f.write(json.dumps({"type": "user", "cwd": str(home_a / "code"), "message": {"content": "continuando aqui"}}) + "\n")
    sessao(pcs, A, "session-end")
    a5 = abre_e_fecha(pcs, A, "a5", "quinta")
    confere("9. retomar b1 no PC A nao faz b1 virar 'deste PC' nem reavisar", a5 == [], a5)
    brain_a = pcs[A][0] / "brain" / "brain" / "origins"
    orig_a = json.loads((brain_a / "PC-A.json").read_text(encoding="utf-8"))
    orig_b = json.loads((brain_a / "PC-B.json").read_text(encoding="utf-8"))
    confere("10. registro de origem do PC A tem so a1..a5", orig_a == ["a1", "a2", "a3", "a4", "a5"], orig_a)
    confere("11. registro de origem do PC B tem so b1, b2", orig_b == ["b1", "b2"], orig_b)

    print()
    falhas = [n for n, c in OK if not c]
    print(f"{len(OK) - len(falhas)}/{len(OK)} passaram")
    if not falhas:
        shutil.rmtree(W, ignore_errors=True)
    sys.exit(1 if falhas else 0)


if __name__ == "__main__":
    main()
