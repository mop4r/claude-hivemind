"""Utilidades comuns: processos sem janela no Windows, log e execucao de comando com prazo."""
import contextlib
import datetime
import os
import subprocess

import lugares

if os.name == "nt":
    # Nenhum processo do sync abre janela. Sem console herdado (rodada em segundo plano, ou hook rodado sem
    # console pelo Claude Code), cada git/powershell/cmd ganharia um console novo e visivel. CREATE_NO_WINDOW da a
    # eles um console invisivel, que os netos (git-remote-https etc.) herdam. Vale para todo Popen/run.
    _popen_init = subprocess.Popen.__init__

    def _popen_sem_janela(self, *args, **kwargs):
        flags = kwargs.get("creationflags", 0) or 0
        if not flags & subprocess.DETACHED_PROCESS:
            kwargs["creationflags"] = flags | subprocess.CREATE_NO_WINDOW
        _popen_init(self, *args, **kwargs)

    subprocess.Popen.__init__ = _popen_sem_janela

REPO = lugares.brain()
CLAUDE_HOME = lugares.claude()
ESTADO = lugares.estado()
LOG = lugares.arquivo_log()
LOG_MAX_BYTES = 5 * 1024 * 1024


def agora_local():
    """Hora local com fuso (carimbos de log e de status, para gente ler)."""
    return datetime.datetime.now(datetime.timezone.utc).astimezone()


def log(msg):
    # Nunca print() aqui: o stdout e do JSON que o hook devolve ao Claude Code (sync.py main()).
    ts = agora_local().isoformat(timespec="seconds")
    with contextlib.suppress(OSError):  # melhor esforco: falhar aqui nao muda o resultado
        LOG.parent.mkdir(parents=True, exist_ok=True)
        if LOG.exists() and LOG.stat().st_size > LOG_MAX_BYTES:
            os.replace(LOG, LOG.with_suffix(".log.1"))   # um arquivo antigo so, para o log nao crescer sem fim
        with open(LOG, "a", encoding="utf-8") as f:
            f.write(f"[{ts}] {msg}\n")


def run(cmd, cwd=None, timeout=25):
    try:
        return subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, timeout=timeout,
                              encoding="utf-8", errors="replace")
    except subprocess.TimeoutExpired:
        log(f"TIMEOUT: {' '.join(cmd)}")
        return None
    except FileNotFoundError as e:
        log(f"comando nao encontrado: {' '.join(cmd)} ({e})")
        return None


def sem_prompt():
    """Hooks rodam sem ninguem olhando: o git nunca pergunta senha nem abre janela de login (sem isso, um hook
    podia ficar preso ate o timeout esperando uma resposta que nao vem)."""
    os.environ.setdefault("GIT_TERMINAL_PROMPT", "0")
    os.environ.setdefault("GCM_INTERACTIVE", "never")
    if "GIT_SSH_COMMAND" not in os.environ and "GIT_SSH" not in os.environ:
        # so quando o usuario nao configurou o proprio ssh do git (core.sshCommand venceria por baixo deste)
        r = run(["git", "config", "--get", "core.sshCommand"], timeout=15)
        if r is not None and not r.stdout.strip():
            os.environ["GIT_SSH_COMMAND"] = "ssh -o BatchMode=yes"
