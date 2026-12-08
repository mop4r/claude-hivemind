"""Roda o sync.py como se fosse outro PC: run_as.py <app> <pc> <home> <pasta do hivemind> <label> [session_id]

A home, a pasta do hivemind (com o clone do cerebro em brain/) e o hostname sao os do PC simulado. O comando
`claude` fica invisivel: plugin nenhum e instalado de verdade no teste.

Tudo dentro do __main__: este arquivo mora em tests/, e ferramentas que importam cada modulo da pasta (unittest com o
nome do arquivo) nao podem disparar uma rodada com os argumentos delas."""
import io
import json
import os
import shutil
import socket
import sys


def main(args):
    if len(args) < 5 or not all(os.path.isabs(a) for a in (args[0], args[2], args[3])):
        raise SystemExit("uso: run_as.py <app> <pc> <home> <pasta do hivemind> <label> [session_id] (caminhos absolutos)")
    app, host, home, pasta, label = args[:5]
    sid = args[5] if len(args) > 5 else None
    os.environ["USERPROFILE"] = home
    os.environ["HOME"] = home
    os.environ["HIVEMIND_HOME"] = pasta
    os.environ.pop("HIVEMIND_BRAIN", None)
    socket.gethostname = lambda: host
    which = shutil.which
    shutil.which = lambda nome, *a, **k: None if nome == "claude" else which(nome, *a, **k)
    sys.argv = ["sync.py", label] + args[6:]
    sys.stdin = io.StringIO(json.dumps({"session_id": sid}) if sid else "")
    sys.stdin.isatty = lambda: False
    sys.path.insert(0, os.path.join(app, "scripts"))
    import sync  # noqa: E402
    sync.main()


if __name__ == "__main__":
    main(sys.argv[1:])
