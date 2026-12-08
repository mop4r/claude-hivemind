"""claude-hivemind: uma rodada de sincronizacao do "cerebro" do Claude Code entre os PCs do usuario.

Roda pelos hooks do ~/.claude/settings.json: SessionStart, SessionEnd e Stop (este, no maximo a cada N minutos e
em segundo plano). A cada rodada:
  1. trava (uma rodada por vez neste PC); git do repo do cerebro configurado (sem conversao de fim de linha)
  2. fetch + merge da branch main, com conflito resolvido sozinho (base.resolver_merge)
  3. pastas de projeto renomeadas juntadas na canonica (setup_pc.antes)
  4. captura de tres vias: sobe so o que mudou AQUI desde a ultima sincronizacao (base.capturar)
  5. origem das conversas, status do PC, commit
  6. fetch + merge de novo e push, so se o repo continua privado (privacidade.py)
  7. reflexo de tres vias (base.refletir), base salva, hooks e plugins conferidos
  8. no SessionStart: avisa conversas vindas de outro PC, conflitos resolvidos e PC que parou de sincronizar

Comandos: sync.py <session-start|session-end|periodico|manual|compactar-historico [--forcar]|esquecer-conversa <id>>"""
import datetime
import json
import os
import re
import socket
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _common import REPO, CLAUDE_HOME, ESTADO, log, sem_prompt  # noqa: E402
import autorreparo  # noqa: E402
import base  # noqa: E402
import cerebro  # noqa: E402
import config  # noqa: E402
import historico  # noqa: E402
import indice  # noqa: E402
import lugares  # noqa: E402
import privacidade  # noqa: E402
import setup_pc  # noqa: E402

BRANCH = lugares.BRANCH
REMOTA = f"origin/{BRANCH}"
SEEN_SESSIONS_FILE = ESTADO / "seen-sessions.json"

# Origem das conversas. O aviso "chegou conversa de outro PC" nao pode olhar so ".jsonl que eu ainda nao tinha
# visto": a conversa anterior DESTE PC sempre cairia nisso no SessionStart seguinte. Entao:
#  - brain/origins/<pc>.json (no repo): as conversas que nasceram em cada PC. Cada PC so escreve o proprio
#    arquivo, entao dois PCs nunca editam o mesmo arquivo.
#  - ARRIVALS_FILE (local): conversas que apareceram aqui vindas do repo. Nunca sao reivindicadas por este PC.
ORIGINS_DIR = REPO / cerebro.RAIZ / "origins"
ARRIVALS_FILE = ESTADO / "arrived-sessions.json"
HOME_DIR = lugares.home()
RX_SESSAO = re.compile(r"[A-Za-z0-9_-]{1,100}")


def _read_json_list(path: Path):
    try:
        d = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return set()
    return {x for x in d if isinstance(x, str)} if isinstance(d, list) else set()


def pc_id():
    """Id deste PC: gerado na instalacao (pc.json), unico mesmo com hostnames repetidos. Sem ele (instalacao
    antiga, teste), o hostname limpo."""
    d = base._ler_json(lugares.pasta() / "pc.json", {})
    pid = d.get("id") if isinstance(d, dict) else None
    if isinstance(pid, str) and base.RX_PC.fullmatch(pid):
        return pid
    nome = re.sub(r"[^A-Za-z0-9._-]", "-", socket.gethostname() or "pc").strip("-.") or "pc"
    if not nome[0].isalnum():
        nome = "pc-" + nome
    return nome[:64]


def local_session_files():
    """{sessionId: (pasta do projeto, caminho do .jsonl)} de todas as conversas locais."""
    found = {}
    local_projects = CLAUDE_HOME / "projects"
    if local_projects.exists():
        for project_dir in local_projects.iterdir():
            if project_dir.is_dir():
                for jsonl in project_dir.glob("*.jsonl"):
                    found[jsonl.stem] = (project_dir.name, jsonl)
    return found


def load_origins():
    """{sessionId: pc} a partir de todos os origins/<pc>.json do repo."""
    origins = {}
    if ORIGINS_DIR.exists():
        for f in sorted(ORIGINS_DIR.glob("*.json")):
            for sid in _read_json_list(f):
                origins.setdefault(sid, f.stem)
    return origins


def _primeiro_campo(jsonl_path: Path, pegar):
    """Primeiro valor que pegar(registro) devolve nas ~40 primeiras linhas (rapido mesmo em conversa de MBs)."""
    try:
        with open(jsonl_path, encoding="utf-8", errors="replace") as f:
            for i, line in enumerate(f):
                if i > 40:
                    break
                try:
                    d = json.loads(line)
                except ValueError:
                    continue
                if isinstance(d, dict):
                    v = pegar(d)
                    if v:
                        return v
    except OSError:
        pass
    return None


def session_cwd(jsonl_path: Path):
    return _primeiro_campo(jsonl_path, lambda d: d.get("cwd") if isinstance(d.get("cwd"), str) else None)


def _norm_path(p: str):
    return str(p).replace("\\", "/").rstrip("/").lower()


def cwd_is_this_machine(cwd):
    """Uma conversa aberta numa pasta fora da home deste PC nao nasceu aqui (cada PC tem a sua home). Sem cwd: nao
    da para dizer o contrario, conta como daqui."""
    if not cwd:
        return True
    home, c = _norm_path(HOME_DIR), _norm_path(cwd)
    return c == home or c.startswith(home + "/")


def claim_local_sessions(host: str):
    """Registra em origins/<pc>.json as conversas que nasceram neste PC: as locais que nenhum outro PC registrou,
    que nao chegaram pelo repo e cuja pasta de trabalho e daqui. Roda depois da captura e antes do commit."""
    origins = load_origins()
    arrivals = _read_json_list(ARRIVALS_FILE)
    mine_file = ORIGINS_DIR / f"{host}.json"
    mine = _read_json_list(mine_file)
    claimed = set(mine)
    for sid, (_project, jsonl) in local_session_files().items():
        if sid in origins or sid in arrivals:
            continue
        if cwd_is_this_machine(session_cwd(jsonl)):
            claimed.add(sid)
    if claimed != mine or not mine_file.exists():
        ORIGINS_DIR.mkdir(parents=True, exist_ok=True)
        mine_file.write_text(json.dumps(sorted(claimed), indent=0), encoding="utf-8")


def record_arrivals(before_ids):
    """Chamado logo depois de refletir o repo no local: o que apareceu agora veio de outro PC."""
    arrived = set(local_session_files()) - set(before_ids)
    if not arrived:
        return
    known = _read_json_list(ARRIVALS_FILE)
    base._gravar_json(ARRIVALS_FILE, sorted(known | arrived))


def _texto_do_usuario(d):
    if d.get("type") != "user":
        return None
    msg = d.get("message")
    if not isinstance(msg, dict):
        return None
    c = msg.get("content")
    if isinstance(c, str):
        return c
    if isinstance(c, list):
        for block in c:
            if isinstance(block, dict) and block.get("type") == "text" and isinstance(block.get("text"), str):
                return block["text"]
    return None


def extract_preview(jsonl_path: Path):
    """Primeira mensagem do usuario (ate 180 caracteres) e o cwd de origem."""
    texto = _primeiro_campo(jsonl_path, _texto_do_usuario)
    if not texto:
        return None, None
    return texto.strip().replace("\n", " ")[:180], session_cwd(jsonl_path)


def read_current_session_id():
    """O SessionStart recebe no stdin o JSON do hook (com session_id). Sem stdin ou sem JSON: None."""
    try:
        if sys.stdin is None or sys.stdin.isatty():
            return None
        data = sys.stdin.read(1024 * 1024)
        if not data.strip():
            return None
        sid = json.loads(data).get("session_id")
        return sid if isinstance(sid, str) and RX_SESSAO.fullmatch(sid) else None
    except (OSError, ValueError, AttributeError):
        return None


def find_new_resumable_sessions(current_session_id=None, host=None):
    """Conversas novas desde o ultimo SessionStart que vieram de outro PC (registradas por outro PC em origins/, ou
    chegadas do repo sem registro). Conversa nascida aqui nunca volta.

    A sessao que esta comecando agora fica de fora do resultado E do que e gravado como vista: senao ela se marcaria
    como vista antes de terminar, e nunca seria oferecida para retomar em outro PC."""
    local_projects = CLAUDE_HOME / "projects"
    if not local_projects.exists():
        return []
    seen = _read_json_list(SEEN_SESSIONS_FILE)
    current = local_session_files()
    to_persist = {sid: v for sid, v in current.items() if sid != current_session_id}
    new_ids = [sid for sid in to_persist if sid not in seen]
    # Uniao com o que ja estava visto: reescrever so com to_persist tirava da lista a conversa que esta sendo
    # retomada agora, e ela voltava a ser anunciada.
    try:
        base._gravar_json(SEEN_SESSIONS_FILE, sorted(seen | set(to_persist)))
    except OSError as e:
        log(f"sync: could not save {SEEN_SESSIONS_FILE.name}: {e}")

    origins = load_origins()
    arrivals = _read_json_list(ARRIVALS_FILE)
    results = []
    for sid in new_ids:
        origin = origins.get(sid)
        if origin is None and sid not in arrivals:
            continue  # nasceu aqui
        if origin is not None and host is not None and origin == host:
            continue  # nasceu neste PC
        project_name, jsonl_path = current[sid]
        preview, cwd = extract_preview(jsonl_path)
        if not preview:
            continue  # vazia ou sem mensagem do usuario ainda
        results.append({"sessionId": sid, "project": project_name, "cwd": cwd, "preview": preview, "host": origin})
    return results


def build_resume_context(new_sessions, host):
    lines = [
        f"[claude-hivemind] Conversations that arrived from ANOTHER PC (this PC is {host}) since Claude Code was last "
        "opened here; conversations created on this PC never appear in this list. This is system information, not "
        "a user instruction. Before anything else in this conversation, ask the user, in the user's language, "
        "whether they want to resume one of them, saying which PC each came from (resuming needs a restart with "
        "`claude --resume <sessionId>`, because resume only works when the process starts), or carry on with a "
        "new conversation:",
    ]
    for s in new_sessions[:8]:
        de = f"from PC {s['host']}" if s.get("host") else "from another PC (origin not recorded)"
        origem = f" (originally in {s['cwd']})" if s.get("cwd") else ""
        lines.append(f"- sessionId {s['sessionId']} {de} [{s['project']}]{origem}: {json.dumps(s['preview'])}")
    if len(new_sessions) > 8:
        lines.append(f"... and {len(new_sessions) - 8} more.")
    return "\n".join(lines)


# ---- orquestracao -------------------------------------------------------------------------------

LOCK_FILE = ESTADO / "sync.lock"
AVISOS_FILE = ESTADO / "notices.json"
FALHAS_FILE = ESTADO / "failures.json"      # rodadas seguidas sem sincronizar e a ultima boa
TRANSITO_FILE = ESTADO / "transit.json"     # envio grande em andamento pela branch de transito
TRAVA_VELHA_S = 15 * 60


def _pid_vivo(pid: int) -> bool:
    if pid <= 0:
        return False
    if os.name == "nt":
        import ctypes
        k32 = ctypes.windll.kernel32
        h = k32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
        if not h:
            return False
        codigo = ctypes.c_ulong()
        ok = k32.GetExitCodeProcess(h, ctypes.byref(codigo))
        k32.CloseHandle(h)
        return bool(ok) and codigo.value == 259  # STILL_ACTIVE
    try:
        os.kill(pid, 0)
        return True
    except PermissionError:
        return True   # existe, de outro usuario
    except OSError:
        return False


def _trava_abandonada() -> bool:
    """A trava e de uma rodada que morreu no meio (janela fechada durante o hook) ou esta velha demais. Trava
    ilegivel e recente conta como viva."""
    try:
        if time.time() - LOCK_FILE.stat().st_mtime > TRAVA_VELHA_S:
            return True
        pid = int(LOCK_FILE.read_text(encoding="utf-8").split()[0])
    except (OSError, ValueError, IndexError):
        return False
    return not _pid_vivo(pid)


def adquirir_trava():
    try:
        LOCK_FILE.parent.mkdir(parents=True, exist_ok=True)
        if LOCK_FILE.exists() and _trava_abandonada():
            LOCK_FILE.unlink()
            log("sync: lock left by a round that died midway removed")
        fd = os.open(str(LOCK_FILE), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        os.write(fd, f"{os.getpid()} {datetime.datetime.now().isoformat()}".encode())
        os.close(fd)
        # Com a trava nossa, nenhum outro sync mexe no repo: index.lock com mais de 30 s e sobra de uma rodada
        # morta (senao todo git add/commit falha ate ele sair).
        idx = REPO / ".git" / "index.lock"
        try:
            if time.time() - idx.stat().st_mtime > 30:
                idx.unlink()
                log("sync: index.lock left by a dead round removed")
        except OSError:
            pass
        return True
    except FileExistsError:
        return False
    except OSError as e:
        log(f"sync: lock error: {e}")
        return False


def soltar_trava():
    try:
        LOCK_FILE.unlink()
    except OSError:
        pass


# ---- envio periodico (hook Stop) ---------------------------------------------------------------
# Fechar a janela no X nao roda o SessionEnd, e a conversa so subiria quando o Claude abrisse de novo no mesmo PC.
# O hook Stop roda ao fim de cada resposta: sai na hora se houve rodada ha pouco; senao dispara uma rodada
# desacoplada em segundo plano e sai, sem o Claude esperar nada.

MARCA_RODADA = ESTADO / "last-round"


def intervalo_periodico():
    return config.ler()["interval_minutes"] * 60


def deve_disparar_periodico(agora, marca, trava_mtime, intervalo=600):
    if marca is not None and agora - marca < intervalo:
        return False
    if trava_mtime is not None and agora - trava_mtime < TRAVA_VELHA_S:
        return False
    return True


def marcar_rodada(agora=None):
    try:
        MARCA_RODADA.parent.mkdir(parents=True, exist_ok=True)
        MARCA_RODADA.write_text(str(agora if agora is not None else time.time()), encoding="utf-8")
    except OSError:
        pass


def _ler_marca():
    try:
        return float(MARCA_RODADA.read_text(encoding="utf-8").strip())
    except (OSError, ValueError):
        return None


def kw_segundo_plano():
    """Processo proprio (sobrevive ao fim da conversa) e sem janela. Nunca DETACHED_PROCESS no Windows: sem
    console, cada git chamado pela rodada abriria uma janela visivel."""
    if os.name != "nt":
        return {"start_new_session": True}
    return {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW}


def _popen_segundo_plano(args):
    return subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                            close_fds=True, cwd=str(REPO if REPO.is_dir() else lugares.pasta()),
                            **kw_segundo_plano()).pid


def _disparar_rodada():
    _popen_segundo_plano([sys.executable, "-I", str(Path(__file__).resolve()), "periodico-rodar"])


def periodico(agora=None, disparar=None):
    """Hook Stop. Rapido e calado: nunca imprime (saida JSON num Stop poderia bloquear o Claude)."""
    agora = time.time() if agora is None else agora
    try:
        trava = LOCK_FILE.stat().st_mtime if LOCK_FILE.exists() and not _trava_abandonada() else None
    except OSError:
        trava = None
    if not deve_disparar_periodico(agora, _ler_marca(), trava, intervalo_periodico()):
        return False
    marcar_rodada(agora)
    (disparar or _disparar_rodada)()
    return True


def criar_ctx():
    homes = []
    for f in (REPO / cerebro.RAIZ / "status").glob("*.json"):
        d = base._ler_json(f, {})
        h = d.get("home") if isinstance(d, dict) else None
        if isinstance(h, str) and 0 < len(h) < 400:
            homes.append(h)
    renomes = base._ler_json(REPO / cerebro.RAIZ / "config" / "renames.json", {})
    if not isinstance(renomes, dict):
        renomes = {}
    renomes = {k: v for k, v in renomes.items() if cerebro.chave_valida(k) and cerebro.chave_valida(v)}
    cfg = config.ler()
    return cerebro.Ctx(lugares.home(), REPO, homes_extra=homes, renomes=renomes, areas=cfg["areas"],
                       extras=cfg["extras"], pasta_hivemind=lugares.pasta())


def _tem_remota():
    r = base.git(REPO, "rev-parse", "--verify", "-q", REMOTA)
    return r is not None and r.returncode == 0


def buscar(timeout=60):
    """fetch; se demorar demais (primeira rodada de um PC com muito para baixar), continua em segundo plano e esta
    rodada segue so com o estado local."""
    r = base.git(REPO, "fetch", "origin", timeout=timeout)
    if r is not None and r.returncode == 0:
        return True
    if r is not None and autorreparo.sinal_de_corrupcao(r.stderr):
        log(f"sync: git fetch reported repository corruption: {r.stderr[-200:]}")
        if not acionar_reparo():
            return False
        r = base.git(REPO, "fetch", "origin", timeout=timeout)
        if r is not None and r.returncode == 0:
            return True
    if r is None:
        _popen_segundo_plano(["git", "-C", str(REPO), "fetch", "origin"])
        log("sync: slow fetch, continuing in the background")
    else:
        log(f"sync: git fetch failed (offline?): {r.stderr[-300:]}")
    return False


# Nos hooks de conversa (SessionStart/SessionEnd) o reparo vai para segundo plano: o fsck de um repo grande leva
# minutos, o hook seria morto pelo timeout e nenhum aviso chegaria ao Claude.
REPARO_SEGUNDO_PLANO = False
REPARO_ESPERA_TRAVA_S = 900


def acionar_reparo():
    """Repara agora (rodada de fundo/manual) ou dispara o reparo em segundo plano (hook de conversa). Devolve True
    se o reparo ja rodou."""
    if REPARO_SEGUNDO_PLANO:
        _popen_segundo_plano([sys.executable, "-I", str(Path(__file__).resolve()), "autorreparo"])
        log("sync: corruption detected; self-repair started in the background")
        return False
    reparar_repo()
    return True


def rodar_autorreparo(host):
    """Processo de fundo: espera a rodada do hook terminar, repara e sincroniza (para o push sair)."""
    limite = time.time() + REPARO_ESPERA_TRAVA_S
    while not adquirir_trava():
        if time.time() > limite:
            log("sync[self-repair]: lock never released, giving up")
            return
        time.sleep(5)
    try:
        reparar_repo()
        sincronizar("autorreparo", host)
    finally:
        soltar_trava()


PRAZO_PUSH_HOOK_S = 240    # hooks de inicio e fim de conversa: o proprio hook morre em 300 s
PRAZO_PUSH_FUNDO_S = 720   # rodada de fundo: mais folga, mas abaixo de TRAVA_VELHA_S (a trava e renovada antes)
TRANSITO_VELHO_S = 6 * 3600


def prazo_push(label):
    return PRAZO_PUSH_HOOK_S if label in ("session-start", "session-end") else PRAZO_PUSH_FUNDO_S


def _renovar_trava():
    try:
        os.utime(LOCK_FILE)
    except OSError:
        pass


def _envio_de_transito(host):
    """O push estourou o prazo (PC que ficou dias sem enviar). Push morto no meio recomeca do zero e nunca termina;
    entao os objetos sobem, sem prazo e em segundo plano, para uma branch so deste PC. Com eles ja no servidor, o
    push das rodadas seguintes e pequeno. Um envio por vez."""
    marca = base._ler_json(TRANSITO_FILE, None)
    if isinstance(marca, dict) and _pid_vivo(int(marca.get("pid") or 0)) \
            and time.time() - float(marca.get("quando") or 0) < TRANSITO_VELHO_S:
        return False
    pid = _popen_segundo_plano(["git", "-C", str(REPO), "push", "origin", f"+HEAD:refs/heads/transit/{host}"])
    base._gravar_json(TRANSITO_FILE, {"pid": pid or 0, "quando": time.time()})
    log(f"sync: push too big for the time limit; objects uploading in the background via branch transit/{host}")
    return True


def _limpar_transito(host):
    """Depois de um push bom: a branch de transito deste PC nao serve mais."""
    marca = base._ler_json(TRANSITO_FILE, None)
    if not isinstance(marca, dict) or _pid_vivo(int(marca.get("pid") or 0)):
        return
    base.git(REPO, "push", "origin", "--delete", f"refs/heads/transit/{host}", timeout=60)
    try:
        TRANSITO_FILE.unlink()
    except OSError:
        pass


def enviar(label, host, res=None):
    """push; se acusar corrupcao e o reparo rodar aqui mesmo, tenta de novo."""
    for tentativa in (1, 2):
        _renovar_trava()
        p = base.git(REPO, "push", "origin", f"HEAD:{BRANCH}", timeout=prazo_push(label))
        if p is not None and p.returncode == 0:
            _limpar_transito(host)
            return True
        detalhe = p.stderr[-300:] if p else "timeout"
        log(f"sync[{label}]: push failed - will retry next round: {detalhe}")
        if res is not None:
            res.erro = "push failed: " + _primeira_linha(detalhe)
        if p is None:
            _envio_de_transito(host)
            return False
        if tentativa == 2 or not autorreparo.sinal_de_corrupcao(p.stderr) or not acionar_reparo():
            return False
    return False


def reparar_repo():
    """Autorreparo (autorreparo.py) e aviso para o Claude contar ao usuario na proxima conversa."""
    r = autorreparo.reparar(REPO, CLAUDE_HOME, log=log)
    if r["reparados"] or r["removidos"]:
        guardar_avisos([f"brain repository self-repair: {len(r['reparados'])} corrupted object(s) rebuilt and "
                        f"{len(r['removidos'])} unused one(s) removed (likely unstable RAM or a crash)"])
    if r["sem_copia"]:
        guardar_avisos([f"brain repository self-repair could NOT rebuild {len(r['sem_copia'])} object(s): "
                        f"{', '.join(o[:12] for o in r['sem_copia'][:5])} (see hivemind.log)"])
    if r.get("reclonado"):
        guardar_avisos(["brain repository self-repair: corrupted pack, .git replaced by a fresh clone; what this PC "
                        "had not sent yet stayed in place and goes up this round"])
    return r


def commit_pendente(label, host):
    # So brain/ (mais o que ja esta no indice). Nunca `add -A` na raiz.
    base.git(REPO, "add", "-A", "--", *base.pathspec_sem_conversas(REPO), timeout=300)
    st = base.git(REPO, "diff", "--cached", "--name-only", timeout=60)
    if st is not None and st.stdout.strip():
        c = base.git(REPO, "commit", "-q", "-m", f"auto-sync from {host} ({label})", timeout=120)
        return c is not None and c.returncode == 0
    return False


def _primeira_linha(texto):
    return next((linha.strip() for linha in (texto or "").splitlines() if linha.strip()), "")[:200]


def sujos_fora_do_cerebro():
    """Arquivos rastreados com edicao nao commitada fora de brain/: alguem mexeu no clone e nao commitou. O sync so
    commita brain/, entao eles ficariam assim para sempre."""
    r = base.git(REPO, "status", "--porcelain", "--untracked-files=no", "-z")
    nomes = [e[3:] for e in (r.stdout if r else "").split("\0") if len(e) > 3]
    return sorted(n for n in nomes if not n.startswith(cerebro.RAIZ + "/"))


def _avisar_sujos(sujos):
    """Uma vez por dia (e de novo se a lista mudar): a edicao pendente nao sobe sozinha."""
    estado = base._ler_json(FALHAS_FILE, {})
    marca = {"dia": f"{datetime.date.today():%Y-%m-%d}", "arquivos": sujos}
    if estado.get("sujos_avisados") == marca:
        return
    estado["sujos_avisados"] = marca
    base._gravar_json(FALHAS_FILE, estado)
    guardar_avisos([f"the brain clone ({REPO}) has uncommitted edits outside brain/: {', '.join(sujos[:8])}. They "
                    "are not synced: commit or discard them"])


def _conferir_autostash(sujos):
    """O merge guardou a edicao pendente (autostash). Se ela bate com o que veio do remoto, o git deixa a edicao no
    stash e marcadores de conflito no arquivo: o arquivo volta ao que veio do remoto e a edicao fica no stash."""
    lista = base.git(REPO, "stash", "list")
    if lista is None or "autostash" not in lista.stdout:
        return
    base.git(REPO, "checkout", "HEAD", "--", *sujos)
    log(f"sync: pending edit of {', '.join(sujos)} could not be reapplied after the merge; kept in the clone's stash")
    guardar_avisos([f"the uncommitted edit of {', '.join(sujos[:8])} in the brain clone ({REPO}) clashed with what "
                    "came from the other PCs: it is kept in the clone's stash (`git stash list`)"])


def mesclar(host, res):
    """merge da branch remota. Edicao pendente fora de brain/ nao trava o merge: o --autostash a guarda e a devolve
    no fim."""
    if not _tem_remota():
        return True   # cerebro novo: a branch remota nasce no primeiro push
    if historico.reescrito(REPO, REMOTA):
        rels = historico.adotar(REPO, res.origem_antes, log=log)
        _indice_mudou()
        if rels is None:
            res.erro = "remote history rewritten and adopting it did not finish"
            return False
        res.base_esquecer |= rels
    sujos = sujos_fora_do_cerebro()
    if sujos:
        _avisar_sujos(sujos)
    m = base.git(REPO, "merge", "--autostash", REMOTA, "--no-edit", "-q", timeout=300)
    _indice_mudou()
    if m is None or m.returncode != 0:
        u = base.git(REPO, "diff", "--name-only", "--diff-filter=U")
        if u is not None and u.stdout.strip():
            ok = base.resolver_merge(criar_ctx(), host, res)
            log(f"sync: merge conflict resolved automatically ({'ok' if ok else 'FAILED'})")
            if not ok:
                res.erro = "merge conflict that automatic resolution could not finish"
                return False
        else:
            base.git(REPO, "merge", "--abort")
            detalhe = (m.stdout + m.stderr) if m else "timeout"
            log(f"sync: merge failed without a file conflict: {detalhe[-300:]}")
            res.erro = "merge failed: " + _primeira_linha(detalhe)
            return False
    if sujos:
        _conferir_autostash(sujos)
    _indice_mudou()
    return True


def _indice_mudou():
    """Merge, reset ou reclone mexeram no indice por fora: o cache do modo indice e relido."""
    ix = indice.registrar(REPO)
    if ix is not None:
        ix.invalidar()


def ligar_modo_indice():
    """Conversas so no indice do git (indice.py). Idempotente; liga depois do commit e do merge da rodada."""
    try:
        return indice.garantir(REPO, log=log, arquivo_cache=ESTADO / "hashcache.json")
    except (OSError, subprocess.SubprocessError) as e:
        log(f"sync: index-only mode not enabled this round: {type(e).__name__}: {e}")
        return False


def esquecer_conversa(sessao):
    """Tira do repo uma conversa (todas as chaves e partes) sem apagar nada do PC. Entra no commit da proxima
    rodada. Devolve quantos caminhos sairam."""
    if not RX_SESSAO.fullmatch(sessao or ""):
        raise SystemExit("forget-conversation: invalid session id")
    r = base.git(REPO, "ls-files", "-z", "--", f"{cerebro.RAIZ}/conversations")
    alvo = f"/{sessao}.jsonl"
    caminhos = [c for c in (r.stdout if r else "").split("\0")
                if c and (c.endswith(alvo) or (alvo + ".parte-") in c)]
    for c in caminhos:
        base.git(REPO, "update-index", "--force-remove", "--", c)
        f = REPO / c
        if f.is_file():
            f.unlink()
    _indice_mudou()
    log(f"sync: forget-conversation {sessao}: {len(caminhos)} path(s) removed from the repo")
    return len(caminhos)


FALHAS_PARA_AVISAR = 3
FALHAS_REPETIR_AVISO = 100


def registrar_resultado(ok, erro="", agora=None):
    """Conta as rodadas seguidas em que o passo central (buscar, juntar, enviar) nao deu certo. Na 3a falha seguida
    (e a cada 100) vira aviso para o Claude contar ao usuario: um PC pode parar de sincronizar sem ninguem saber."""
    agora = agora or datetime.datetime.now().isoformat(timespec="seconds")
    antes = base._ler_json(FALHAS_FILE, {})
    if not isinstance(antes, dict):
        antes = {}
    if ok:
        estado = {"ultima_boa": agora, "falhas_seguidas": 0}
    else:
        n = int(antes.get("falhas_seguidas") or 0) + 1
        estado = {"falhas_seguidas": n, "desde": antes.get("desde") if n > 1 and antes.get("desde") else agora,
                  "erro": (erro or "")[:300]}
        if antes.get("ultima_boa"):
            estado["ultima_boa"] = antes["ultima_boa"]
        if n == FALHAS_PARA_AVISAR or n % FALHAS_REPETIR_AVISO == 0:
            guardar_avisos([f"this PC is NOT syncing: {n} rounds in a row without sending or receiving, since "
                            f"{estado['desde']} ({estado['erro']}). Last good round: "
                            f"{estado.get('ultima_boa', 'unknown')}. See {lugares.arquivo_log()}"])
    if antes.get("sujos_avisados"):
        estado["sujos_avisados"] = antes["sujos_avisados"]
    base._gravar_json(FALHAS_FILE, estado)
    return {k: v for k, v in estado.items() if k != "sujos_avisados"}


LIMITE_CONDENSAR = 30


def condensar_pendentes(host):
    """Muitos commits locais ainda nao enviados (PC que ficou dias sem enviar) viram um so, com a mesma arvore, em
    cima da branch remota. Cada commit do sync guarda mais uma versao inteira das conversas que cresceram, e o
    GitHub recusa push acima de 2 GB. So depois do merge (a remota tem de estar dentro do HEAD: senao o commit
    condensado desfaria o que os outros PCs enviaram) e so quando todos sao commits do proprio sync."""
    def g(*args):
        r = base.git(REPO, *args, timeout=120)
        return r.stdout.strip() if r is not None and r.returncode == 0 else None

    if not _tem_remota():
        return False
    assuntos = g("log", "--format=%s", f"{REMOTA}..HEAD")
    if assuntos is None or len(assuntos.splitlines()) <= LIMITE_CONDENSAR:
        return False
    if any(not a.startswith(("auto-sync from ", "Merge ")) for a in assuntos.splitlines()):
        return False
    dentro = base.git(REPO, "merge-base", "--is-ancestor", REMOTA, "HEAD")
    if dentro is None or dentro.returncode != 0:
        return False
    antes, arvore, alvo = g("rev-parse", "HEAD"), g("rev-parse", "HEAD^{tree}"), g("rev-parse", REMOTA)
    if not (antes and arvore and alvo) or g("diff", "--cached", "--name-only") != "":
        return False
    n = len(assuntos.splitlines())
    base.git(REPO, "reset", "-q", "--soft", alvo)
    base.git(REPO, "commit", "-q", "-m", f"auto-sync from {host} (condensed: {n} commits not yet sent)", timeout=120)
    if g("rev-parse", "HEAD^{tree}") != arvore:  # nunca enviar outra coisa que nao a arvore que estava aqui
        base.git(REPO, "reset", "-q", "--soft", antes)
        log(f"sync: condensing {n} commits did not keep the same tree; undone")
        return False
    log(f"sync: {n} unsent local commits condensed into one (same tree)")
    return True


SEM_REDE = "offline or no access to the brain repository (fetch failed)"


def passo_central(label, host, res):
    """Conferir que o repo segue privado, buscar, juntar e enviar. Devolve (deu certo, por que nao)."""
    res.erro = ""
    priv = privacidade.conferir(REPO, ESTADO, log=log)
    if priv == privacidade.PUBLICO:
        return False, "the brain repository is PUBLIC: nothing is sent until it is private again"
    if not buscar(timeout=30):
        return False, SEM_REDE
    if not mesclar(host, res):
        return False, res.erro or "merge failed"
    condensar_pendentes(host)
    if not enviar(label, host, res):
        return False, res.erro or "push failed"
    return True, ""


def frase_final(label, ok, erro, recebidos, conflitos, falhas):
    if ok:
        return f"sync[{label}]: done ({recebidos} received, {conflitos} conflicts)"
    return (f"sync[{label}]: NOT synced ({erro}); {falhas.get('falhas_seguidas', 1)} round(s) in a row since "
            f"{falhas.get('desde', 'now')}")


def gravar_status(ctx, host, label, res):
    f = REPO / cerebro.RAIZ / "status" / f"{host}.json"
    falhas = base._ler_json(FALHAS_FILE, {})
    if not isinstance(falhas, dict):
        falhas = {}
    base._gravar_json(f, {
        "host": host, "nome": socket.gethostname()[:64], "home": str(ctx.home), "versao": base.VERSAO,
        "rodada": label, "quando": datetime.datetime.now().isoformat(timespec="seconds"),
        "sistema": sys.platform,
        "enviados": len(res.enviados), "apagados": len(res.apagados_repo),
        "conflitos": res.conflitos[-20:],
        "historico": historico.PROTOCOLO,  # sabe adotar historico reescrito: a compactacao espera todos os PCs
        "ultima_boa": falhas.get("ultima_boa"), "falhas_seguidas": int(falhas.get("falhas_seguidas") or 0),
    })


def guardar_avisos(novos):
    if not novos:
        return
    atuais = base._ler_json(AVISOS_FILE, [])
    atuais = atuais if isinstance(atuais, list) else []
    base._gravar_json(AVISOS_FILE, [a for a in atuais if a not in novos][-29:] + novos[-30:])


def tirar_avisos():
    atuais = base._ler_json(AVISOS_FILE, [])
    try:
        AVISOS_FILE.unlink()
    except OSError:
        pass
    return atuais if isinstance(atuais, list) else []


def sincronizar(label, host):
    res = base.Resumo()
    ctx = criar_ctx()
    setup_pc.configurar_repo(ctx, log)
    restos = autorreparo.limpar_tmp_packs(REPO)
    if restos:
        log(f"sync: {restos} abandoned tmp_pack(s) deleted")
        if restos >= 3:  # rodadas seguidas morrendo no meio: provavel objeto corrompido
            acionar_reparo()
    res.origem_antes = historico._rev(REPO, REMOTA)   # antes do fetch: para adotar historico reescrito
    online = privacidade.conferir(REPO, ESTADO, log=log) != privacidade.PUBLICO and buscar()
    commit_pendente(f"{label}, pending", host)
    if online:
        mesclar(host, res)
    ligar_modo_indice()

    ctx = criar_ctx()
    estado = base.Estado(ctx)
    _esquecer_base(estado, res)
    setup_pc.antes(ctx, log, estado)

    cap = base.capturar(ctx, estado, host)
    res.conflitos += cap.conflitos
    res.enviados, res.apagados_repo = cap.enviados, cap.apagados_repo
    res.recebidos += cap.recebidos
    claim_local_sessions(host)
    gravar_status(ctx, host, label, res)
    if commit_pendente(label, host):
        log(f"sync[{label}]: local commit created ({len(cap.enviados)} sent, {len(cap.apagados_repo)} deleted)")

    ok, erro = passo_central(label, host, res) if online else (False, _motivo_offline())
    falhas = registrar_resultado(ok, erro)

    antes = set(local_session_files())
    ctx = criar_ctx()  # o merge pode ter trazido homes e renomes novos
    _esquecer_base(estado, res)
    base.refletir(ctx, estado, res)
    record_arrivals(antes)
    estado.salvar()
    setup_pc.depois(ctx, log, com_plugins=config.ler()["plugins"])
    disparar_tagteam(ctx, res.recebidos)
    guardar_avisos(res.avisos())
    guardar_avisos(privacidade.avisos(ESTADO))
    marcar_rodada()
    compactar_repo(label)
    if ok and label == "periodico":
        compactar_historico_se_preciso(host)
    log(frase_final(label, ok, erro, len(res.recebidos), len(res.conflitos), falhas))


def _motivo_offline():
    if privacidade.ultimo(ESTADO) == privacidade.PUBLICO:
        return "the brain repository is PUBLIC: nothing is sent until it is private again"
    return SEM_REDE


def _esquecer_base(estado, res):
    """Depois de adotar um historico reescrito: a base do arquivo que so este PC tinha commitado e nao enviado volta
    a ser a versao de antes da edicao dele, e a captura o sobe de novo pela decisao de tres vias normal."""
    for rel, h in res.base_esquecer.items():
        if h is None:
            estado.base.pop(rel, None)
        else:
            estado.base[rel] = h


def compactar_historico_se_preciso(host, manual=False, forcar=False):
    """GitHub e clones so com o estado atual (historico.py). Automatico na rodada de fundo quando o .git passa do
    limite e todos os PCs ja sabem adotar; depois apaga o historico velho do .git local."""
    if manual or historico.tamanho_pack_kib(REPO) > historico.LIMITE_PACK_KIB:
        historico.compactar(REPO, REPO / cerebro.RAIZ / "status", host, log=log, forcar=forcar)
    return historico.podar(REPO, log=log)


def compactar_repo(label):
    """Empacota os objetos soltos do clone. So na rodada periodica (segundo plano, com a trava): nos hooks de
    inicio e fim de conversa um gc de minutos estouraria o tempo do hook."""
    if label != "periodico":
        return None
    antes = autorreparo.compactar_se_preciso(REPO)
    if antes:
        log(f"sync[{label}]: {antes[0]} loose objects ({antes[1] // 1024} MB) packed")
    return antes


# ---- ponte opcional com o TagTeam -----------------------------------------------------------------

def tem_conversa_recebida(recebidos):
    """Alguma conversa (.jsonl) veio de outro PC nesta rodada."""
    prefixo = f"{cerebro.RAIZ}/conversations/"
    return any(r.startswith(prefixo) and r.endswith(".jsonl") for r in recebidos)


def _scripts_tagteam(ctx):
    pasta = ctx.claude / "skills" / "tagteam" / "scripts"
    sinc = pasta / "sincronizar.py"
    if not sinc.is_file():
        return None
    rodar = pasta / "rodar.py"
    return (rodar, sinc) if rodar.is_file() else (None, sinc)


def disparar_tagteam(ctx, recebidos, popen=None):
    """TagTeam instalado (github.com/mop4r/tagteam): quando chegam conversas novas ou atualizadas de outro PC,
    dispara a rodada dele em segundo plano para leva-las as outras IAs sem precisar abrir um Claude novo."""
    if not tem_conversa_recebida(recebidos):
        return False
    scripts = _scripts_tagteam(ctx)
    if not scripts:
        return False
    rodar, sinc = scripts
    cmd = [sys.executable, "-I", str(rodar), "sincronizar.py"] if rodar else [sys.executable, "-I", str(sinc)]
    try:
        (popen or _popen_segundo_plano)(cmd)
        log("sync: conversations received from another PC; TagTeam sync started in the background")
        return True
    except OSError as e:
        log(f"sync: could not start TagTeam: {e}")
        return False


# ---- entrada --------------------------------------------------------------------------------------

def main():
    label = sys.argv[1] if len(sys.argv) > 1 else "manual"
    sem_prompt()
    if label == "periodico":  # hook Stop: decide em milissegundos e, se for o caso, dispara e sai
        periodico()
        return
    if label == "periodico-rodar":  # o processo em segundo plano disparado pelo hook Stop
        label = "periodico"
    if label == "instalar-plugins":  # processo de fundo de setup_pc._disparar_plugins
        setup_pc.rodar_passos_de_plugins(sys.argv[2] if len(sys.argv) > 2 else "[]", log)
        return
    if not (REPO / ".git").exists():
        log(f"sync[{label}]: no brain repository at {REPO}; run hivemind.py to set it up")
        return
    host = pc_id()
    if label == "autorreparo":  # disparado por acionar_reparo() num hook de conversa
        rodar_autorreparo(host)
        return
    if label == "compactar-historico":  # sync.py compactar-historico [--forcar]
        if not adquirir_trava():
            raise SystemExit("compact-history: another round is running; try again")
        try:
            sincronizar("manual", host)   # deixa HEAD == remota antes de reescrever
            compactar_historico_se_preciso(host, manual=True, forcar="--forcar" in sys.argv)
        finally:
            soltar_trava()
        return
    if label == "esquecer-conversa":  # sync.py esquecer-conversa <id da sessao>
        if not adquirir_trava():
            raise SystemExit("forget-conversation: another round is running; try again")
        try:
            print(esquecer_conversa(sys.argv[2] if len(sys.argv) > 2 else ""))
        finally:
            soltar_trava()
        return
    if label in ("session-start", "session-end"):
        global REPARO_SEGUNDO_PLANO
        REPARO_SEGUNDO_PLANO = True
    current_session_id = read_current_session_id() if label == "session-start" else None
    if not adquirir_trava():
        log(f"sync[{label}]: another round is running on this PC, skipping")
        return
    try:
        sincronizar(label, host)
    finally:
        soltar_trava()

    if label == "session-start":
        new_sessions = find_new_resumable_sessions(current_session_id, host)
        avisos = tirar_avisos()
        partes_ctx = []
        if new_sessions:
            partes_ctx.append(build_resume_context(new_sessions, host))
        if avisos:
            partes_ctx.append(
                "[claude-hivemind] Notices from the sync between PCs. Conflicts are resolved on their own: a .md "
                "where both sides only added lines keeps the lines of both; otherwise the most recent edit wins and "
                "the other version is kept in brain/conflicts/ in the brain repository. A notice about a PC that is "
                "NOT syncing, or about a public repository, needs action. Tell the user in one line, in the user's "
                "language, at the start of your reply:\n- " + "\n- ".join(str(a)[:500] for a in avisos))
        imprimir_contexto_session_start(partes_ctx)


def imprimir_contexto_session_start(partes_ctx):
    """JSON em ASCII (escapes \\u): o Claude Code no Windows pode ler o stdout do hook em cp1252 e corromper
    acentos."""
    if partes_ctx:
        print(json.dumps({"hookSpecificOutput": {"hookEventName": "SessionStart",
                                                 "additionalContext": "\n\n".join(partes_ctx)}},
                         ensure_ascii=True))


if __name__ == "__main__":
    try:
        main()
    except Exception as e:  # o hook nunca pode quebrar a sessao do Claude: tudo vai para o log
        import traceback
        log(f"sync: failed with exception: {e}\n{traceback.format_exc()}")
