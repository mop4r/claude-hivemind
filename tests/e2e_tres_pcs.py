"""Ponta a ponta com 3 PCs simulados: git real, um repo central local (no lugar do GitHub), homes falsas.
Nada toca o GitHub nem o ~/.claude real. Rodar na raiz do repo:
python -I tests/e2e_tres_pcs.py   (leva alguns minutos: inclui uma conversa de 200 MB)

PC-A cria o cerebro com o que ja tinha; PC-B e PC-C entram depois, cada um com coisas proprias e copias
antigas. Depois: edicao, conflito (de arquivo e de merge do git), apagar, conversa grande, aviso de conversa de
outro PC, envio periodico e compactacao do historico."""
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

PY = sys.executable
AQUI = Path(__file__).resolve().parent
APP = AQUI.parent
W = Path(tempfile.gettempdir()) / "hivemind-e2e-tres-pcs"
PCS = {"PC-A": "Ana Silva", "PC-B": "bruno", "PC-C": "Carla e Davi"}
RESULTADOS = []
sys.path.insert(0, str(APP / "scripts"))


def sh(*cmd, cwd=None, env=None):
    r = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, env=env)
    if r.returncode != 0:
        raise SystemExit(f"falhou: {cmd}\n{r.stdout}\n{r.stderr}")
    return r.stdout


def home(host):
    return W / host / "Users" / PCS[host]


def pasta(host):
    return W / host / "hivemind"


def clone(host):
    return pasta(host) / "brain"


def logf(host):
    return pasta(host) / "hivemind.log"


def cod(p):
    import re
    return re.sub(r"[^A-Za-z0-9]", "-", str(p))


def escrever(p: Path, texto, mtime=None):
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(texto if isinstance(texto, bytes) else texto.encode("utf-8"))
    if mtime:
        os.utime(p, (mtime, mtime))


def ler(p: Path):
    return p.read_text(encoding="utf-8") if p.exists() else None


def confere(nome, cond, detalhe=""):
    RESULTADOS.append((nome, bool(cond)))
    print(("PASSOU " if cond else "FALHOU ") + nome + (f"  -> {detalhe}" if detalhe and not cond else ""), flush=True)


def rodar(host, label, sid=None):
    cmd = [PY, "-I", str(AQUI / "run_as.py"), str(APP), host, str(home(host)), str(pasta(host)), label] + ([sid] if sid else [])
    r = subprocess.run(cmd, capture_output=True, text=True)
    log = ler(logf(host)) or ""
    if r.returncode != 0 or "exception" in log.split("=== rodada")[-1]:
        raise SystemExit(f"sync quebrou em {host}:\n{r.stderr}\n{log[-3000:]}")
    with open(logf(host), "a", encoding="utf-8") as f:
        f.write("=== rodada\n")
    if not r.stdout.strip():
        return ""
    return json.loads(r.stdout)["hookSpecificOutput"]["additionalContext"]


def projeto(host):
    return home(host) / ".claude" / "projects" / (cod(home(host)) + "-code")


def conversa(host, sid, texto, n_bytes=None):
    linha = json.dumps({"type": "user", "cwd": str(home(host) / "code"), "message": {"role": "user", "content": texto}},
                       ensure_ascii=False) + "\n"
    p = projeto(host) / f"{sid}.jsonl"
    p.parent.mkdir(parents=True, exist_ok=True)
    with open(p, "w", encoding="utf-8") as f:
        f.write(linha)
        if n_bytes:
            bloco = json.dumps({"type": "assistant", "x": "y" * 900}) + "\n"
            for _ in range(n_bytes // len(bloco)):
                f.write(bloco)
    return p


def sessao(host, sid, texto=None):
    """Uma conversa: SessionStart (devolve o aviso), mensagem, SessionEnd."""
    aviso = rodar(host, "session-start", sid)
    if texto:
        conversa(host, sid, texto)
    rodar(host, "session-end")
    return aviso


def mem(host, nome="MEMORY.md"):
    return projeto(host) / "memory" / nome


def skill(host):
    return home(host) / ".claude" / "skills" / "minha" / "SKILL.md"


def preparar_pc(host, settings_hook=True):
    """Como o instalador deixa o PC: clone do cerebro em brain/ e os hooks ligados (com um Python antigo, para a
    rodada corrigir)."""
    c = clone(host)
    sh("git", "clone", "-q", str(W / "origem.git"), str(c))
    for k, v in (("user.email", f"{host}@t"), ("user.name", host), ("core.autocrlf", "false")):
        sh("git", "config", k, v, cwd=c)
    if settings_hook:
        f = home(host) / ".claude" / "settings.json"
        s = json.loads(ler(f)) if f.exists() else {}
        s.setdefault("hooks", {})
        for ev, rot in (("SessionStart", "session-start"), ("SessionEnd", "session-end"), ("Stop", "periodico")):
            s["hooks"].setdefault(ev, []).append({"hooks": [{"type": "command", "timeout": 90,
                                                              "command": f'python "{APP / "scripts" / "sync.py"}" {rot}'}]})
        escrever(f, json.dumps(s))


def preparar():
    if W.exists():
        shutil.rmtree(W, onerror=lambda f, p, e: (os.chmod(p, 0o666), f(p)))
    sh("git", "init", "-q", "--bare", "-b", "main", str(W / "origem.git"))
    # o primeiro commit do cerebro (o que o instalador faz ao criar): so .gitattributes e README
    semente = W / "semente"
    sh("git", "init", "-q", "-b", "main", str(semente))
    escrever(semente / ".gitattributes", "* -text\n")
    escrever(semente / "README.md", "brain\n")
    sh("git", "-c", "user.email=s@t", "-c", "user.name=s", "add", "-A", cwd=semente)
    sh("git", "-c", "user.email=s@t", "-c", "user.name=s", "commit", "-q", "-m", "brain", cwd=semente)
    sh("git", "push", "-q", str(W / "origem.git"), "HEAD:main", cwd=semente)

    t_velho = time.time() - 30 * 86400
    # PC-A: o mais atual
    ha = home("PC-A")
    escrever(ha / ".claude/CLAUDE.md", "# global atual\n")
    escrever(skill("PC-A"), "skill atual\n")
    escrever(ha / ".claude/skills/motion/SKILL.md", "motion\n")
    escrever(ha / ".claude/skills/synced/x/SKILL.md", "gerenciada pelo claude.ai\n")
    escrever(mem("PC-A"), "- linha comum\n- linha do A\n")
    escrever(ha / ".claude/settings.json", json.dumps({
        "enabledPlugins": {"superpowers@superpowers-marketplace": True},
        "extraKnownMarketplaces": {"superpowers-marketplace": {"source": {"source": "github", "repo": "obra/superpowers-marketplace"}}}}))
    # PC-B e PC-C: coisas proprias e uma memoria antiga
    for host, linha in (("PC-B", "- linha do B\n"), ("PC-C", "- linha do C\n")):
        escrever(mem(host), "- linha comum\n" + linha, t_velho)
        escrever(mem(host, f"so-{host}.md"), f"nota que so o {host} tinha\n", t_velho)
    for host in PCS:
        preparar_pc(host)


def main():
    t0 = time.time()
    preparar()
    A, B, C = "PC-A", "PC-B", "PC-C"
    import cerebro as cb

    sessao(A, "a1", "primeira conversa do A")
    origem = W / "verifica"
    sh("git", "clone", "-q", str(W / "origem.git"), str(origem))
    cer = origem / "brain"
    confere("1. PC-A criou o cerebro: CLAUDE.md, skill, memoria e conversa no repo",
            ler(cer / "CLAUDE.md") == "# global atual\n" and ler(cer / "skills/minha/SKILL.md") == "skill atual\n"
            and "- linha do A" in (ler(cer / "memory/home-code/MEMORY.md") or ""))
    confere("2. skills do claude.ai (synced) ficam de fora", not (cer / "skills/synced").exists())

    rodar(B, "session-start", "b0")
    rodar(B, "session-end")
    hb = home(B)
    confere("3. PC-B entrou e recebeu CLAUDE.md e skill", ler(hb / ".claude/CLAUDE.md") == "# global atual\n"
            and ler(skill(B)) == "skill atual\n")
    mb = ler(mem(B)) or ""
    confere("4. PC-B: MEMORY.md com as linhas dos dois PCs", "- linha do A" in mb and "- linha do B" in mb, mb)
    confere("5. PC-B: nota so dele subiu", (origem / "brain").exists() and mem(B, "so-PC-B.md").exists())
    s = json.loads(ler(hb / ".claude/settings.json"))
    h = [x for g in s["hooks"]["SessionStart"] for x in g["hooks"]][0]
    confere("6. PC-B: hook corrigido para o Python real e timeout 300; plugin do A ativado",
            h["command"].startswith(f'"{PY}" -I') and h["timeout"] == 300
            and s.get("enabledPlugins", {}).get("superpowers@superpowers-marketplace"), h)

    rodar(C, "session-start", "c0")
    rodar(C, "session-end")
    rodar(A, "session-start")
    rodar(B, "session-start")
    mc, ma = ler(mem(C)) or "", ler(mem(A)) or ""
    confere("7. PC-C entrou; os tres com as linhas de todos", all(x in mc and x in ma for x in ("- linha do A", "- linha do B", "- linha do C")), [ma, mc])
    confere("8. nota so do PC-B chegou ao PC-A e ao PC-C", mem(A, "so-PC-B.md").exists() and mem(C, "so-PC-B.md").exists())

    # Edicao propaga
    escrever(skill(B), "skill editada no B\n")
    rodar(B, "session-end")
    rodar(A, "session-start")
    rodar(C, "session-start")
    confere("9. edicao de skill em um PC chega nos outros dois", ler(skill(A)) == ler(skill(C)) == "skill editada no B\n")

    # Conflito: A edita e sobe; C edita depois, sem ter recebido
    escrever(skill(A), "versao do A\n")
    rodar(A, "session-end")
    # sleep proposital: o mtime (ou o arquivo do processo filho) precisa de tempo para mudar
    time.sleep(1.5)
    escrever(skill(C), "versao do C, mais recente\n")
    aviso_c = rodar(C, "session-end")
    for host in (A, B, C):
        rodar(host, "session-start")
    confere("10. conflito: vence a edicao mais recente em todos os PCs",
            ler(skill(A)) == ler(skill(B)) == ler(skill(C)) == "versao do C, mais recente\n",
            [ler(skill(x)) for x in (A, B, C)])
    sh("git", "pull", "-q", cwd=origem)
    perd = [ler(p) for p in (cer / "conflicts").rglob("SKILL.md")] if (cer / "conflicts").exists() else []
    confere("11. conflito: a versao perdedora ficou guardada em brain/conflicts/", "versao do A\n" in perd, perd)

    # Conflito no nivel do git: os dois commitam sem ver o outro
    escrever(skill(A), "git: A\n")
    rodar(A, "session-end")
    os.rename(W / "origem.git", W / "origem.off")  # C sem rede: commita so local
    # sleep proposital: o mtime (ou o arquivo do processo filho) precisa de tempo para mudar
    time.sleep(1.5)
    escrever(skill(C), "git: C depois\n")
    rodar(C, "session-end")
    os.rename(W / "origem.off", W / "origem.git")
    aviso = rodar(C, "session-start")
    rodar(A, "session-start")
    confere("12. conflito de merge do git resolvido sozinho, mesmo conteudo nos dois",
            ler(skill(A)) == ler(skill(C)) == "git: C depois\n", [ler(skill(A)), ler(skill(C))])
    confere("13. o Claude e avisado do conflito resolvido", "conflict" in (aviso or "").lower() or "conflict" in (aviso_c or "").lower(), aviso)

    # Apagar propaga (para a lixeira)
    escrever(mem(A, "temporaria.md"), "memoria errada\n")
    rodar(A, "session-end")
    rodar(B, "session-start")
    existia = mem(B, "temporaria.md").exists()
    mem(A, "temporaria.md").unlink()
    rodar(A, "session-end")
    rodar(B, "session-start")
    rodar(C, "session-start")
    confere("14. memoria apagada num PC some dos outros e fica na lixeira",
            existia and not mem(B, "temporaria.md").exists() and not mem(C, "temporaria.md").exists()
            and list((pasta(B) / "trash").rglob("temporaria.md")))

    # Conversa de 200 MB
    grande = conversa(A, "grande", "conversa enorme", n_bytes=200_000_000)
    rodar(A, "session-end")
    rodar(B, "session-start")
    gb = projeto(B) / "grande.jsonl"
    hs = lambda p: hashlib.sha1(p.read_bytes()).hexdigest() if p.exists() else None  # noqa: E731
    sh("git", "pull", "-q", cwd=origem)
    import partes as _partes
    pecas = list((cer / "conversations/home-code").glob("grande.jsonl.parte-*"))
    esperado = -(-grande.stat().st_size // _partes.PARTE_BYTES)
    confere("15. conversa de 200 MB vai em partes (<100 MB cada) e chega inteira, mesmo hash",
            len(pecas) == esperado and hs(gb) == hs(grande) and all(p.stat().st_size < 100_000_000 for p in pecas),
            f"partes={len(pecas)}")

    # Avisos de conversa de outro PC
    sessao(B, "b-novo", "conversa no B")
    av_a = rodar(A, "session-start", "a-novo")
    confere("16. PC-A e avisado da conversa do PC-B, com o nome do PC", "b-novo from PC PC-B" in (av_a or ""), av_a)
    av_a2 = rodar(A, "session-start", "a-novo2")
    confere("17. e nao avisa de novo nem anuncia conversa do proprio PC", "sessionId" not in (av_a2 or ""), av_a2)

    # Envio periodico: conversa em andamento no A, janela fechada no X (sem SessionEnd)
    rodar(A, "session-start", "a-aberta")
    conversa(A, "a-aberta", "conversa que ficou aberta e foi fechada no X")
    rodar(A, "periodico-rodar")  # o que o hook Stop dispara em segundo plano
    av_b = rodar(B, "session-start", "b-depois")
    confere("18. conversa sem SessionEnd sobe pelo envio periodico e chega ao PC-B", "a-aberta from PC PC-A" in (av_b or ""), av_b)
    antes = ler(logf(A)).count("sync[")
    saida = rodar(A, "periodico")
    depois = ler(logf(A)).count("sync[")
    confere("19. hook Stop logo depois de uma rodada nao faz nada e nao imprime", saida == "" and antes == depois,
            f"saida={saida!r} linhas {antes}->{depois}")

    # Historico enxuto: A compacta o repo central num commit so; B e C adotam. B tinha uma conversa commitada e
    # nao enviada (sem rede) e ela nao pode se perder.
    for h in (A, B, C):
        rodar(h, "session-end")   # os tres PCs anunciam no status que sabem adotar
    os.rename(W / "origem.git", W / "origem.off")
    sessao(B, "b-pendente", "conversa do B que ficou sem enviar")
    os.rename(W / "origem.off", W / "origem.git")
    velho = sh("git", "rev-parse", "HEAD~2", cwd=clone(C)).strip()
    rodar(A, "compactar-historico")
    topo = sh("git", "ls-remote", str(W / "origem.git"), "refs/heads/main").split()[0]
    n_origem = sh("git", "--git-dir", str(W / "origem.git"), "rev-list", "--count", topo).strip()
    confere("20. repo central compactado: a main virou um commit so", n_origem == "1", n_origem)
    rodar(C, "session-start", "c-depois")
    rodar(B, "session-start", "b-depois2")
    av_c = rodar(C, "session-start", "c-depois2")
    confere("21. conversa do B que nao tinha sido enviada chega ao C depois da compactacao",
            "b-pendente from PC PC-B" in (av_c or ""), av_c)
    confere("22. conversa de 200 MB continua inteira no C, mesmo hash", hs(projeto(C) / "grande.jsonl") == hs(grande))
    for h in (B, C):
        rodar(h, "periodico-rodar")   # a rodada de fundo apaga o historico velho do .git
    sumiu = subprocess.run(["git", "-C", str(clone(C)), "cat-file", "-e", velho], capture_output=True, check=False).returncode != 0
    n_c = sh("git", "rev-list", "--count", "HEAD", cwd=clone(C)).strip()
    confere("23. clone do C sem o historico velho e com poucas versoes", sumiu and int(n_c) <= 6, f"sumiu={sumiu} n={n_c}")
    sessao(A, "a-depois", "conversa nova do A depois da compactacao")
    av_b = rodar(B, "session-start", "b-depois3")
    confere("24. depois da compactacao as conversas seguem viajando", "a-depois from PC PC-A" in (av_b or ""), av_b)
    confere("25. nenhum clone tem conversa no disco (so no indice do git)",
            all(not (clone(h) / "brain" / "conversations").exists() for h in (A, B, C)))
    confere("26. estado de cada PC fica na pasta do hivemind, nada de .sync-* no ~/.claude",
            all(not list((home(h) / ".claude").glob(".sync-*")) and (pasta(h) / "state" / "base.json").exists() for h in (A, B, C)))
    confere("27. o repo central nao tem nada fora de brain/ alem do que o instalador criou",
            sorted(p.name for p in origem.iterdir() if p.name != ".git") == [".gitattributes", "README.md", "brain"])
    _ = cb

    print()
    falhas = [n for n, ok in RESULTADOS if not ok]
    print(f"{len(RESULTADOS) - len(falhas)}/{len(RESULTADOS)} passaram em {time.time() - t0:.0f}s")
    if not falhas:
        shutil.rmtree(W, ignore_errors=True)
    sys.exit(1 if falhas else 0)


if __name__ == "__main__":
    main()
