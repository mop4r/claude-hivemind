"""Importado no topo de todo teste: o estado do hivemind (state/, trash/, log, config) vai para uma pasta
temporaria, nunca para o ~/.claude-hivemind real de quem roda os testes."""
import atexit
import os
import shutil
import tempfile

if not os.environ.get("HIVEMIND_TESTE"):
    _pasta = tempfile.mkdtemp(prefix="hivemind-teste-")
    os.environ["HIVEMIND_HOME"] = _pasta
    os.environ["HIVEMIND_TESTE"] = "1"
    atexit.register(shutil.rmtree, _pasta, True)
