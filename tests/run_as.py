"""Roda o sync.py como se fosse outro PC: run_as.py <app> <pc> <home> <pasta do hivemind> <label> [session_id]

A home, a pasta do hivemind (com o clone do cerebro em brain/) e o hostname sao os do PC simulado. O comando
`claude` fica invisivel: plugin nenhum e instalado de verdade no teste."""
import io
import json
import os
import shutil
import socket
import sys

app, host, home, pasta, label = sys.argv[1:6]
sid = sys.argv[6] if len(sys.argv) > 6 else None
os.environ["USERPROFILE"] = home
os.environ["HOME"] = home
os.environ["HIVEMIND_HOME"] = pasta
os.environ.pop("HIVEMIND_BRAIN", None)
socket.gethostname = lambda: host
_which = shutil.which
shutil.which = lambda nome, *a, **k: None if nome == "claude" else _which(nome, *a, **k)
sys.argv = ["sync.py", label] + sys.argv[7:]
sys.stdin = io.StringIO(json.dumps({"session_id": sid}) if sid else "")
sys.stdin.isatty = lambda: False
sys.path.insert(0, os.path.join(app, "scripts"))
import sync  # noqa: E402

sync.main()
