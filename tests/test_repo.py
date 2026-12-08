"""O proprio repositorio: fim de linha LF em todo arquivo de texto (um install.sh com CRLF quebra no sh do macOS e
do Linux, e editores no Windows gravam CRLF sem avisar) e nada de comando de shell montado com texto."""
import subprocess
import unittest
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent


class Repo(unittest.TestCase):
    def test_arquivos_de_texto_com_lf(self):
        r = subprocess.run(["git", "-C", str(RAIZ), "ls-files", "-z"], capture_output=True, check=True)
        com_crlf = []
        for nome in r.stdout.decode("utf-8").split("\0"):
            p = RAIZ / nome
            if not nome or not p.is_file():
                continue
            dado = p.read_bytes()
            if b"\0" not in dado and b"\r\n" in dado:
                com_crlf.append(nome)
        self.assertEqual(com_crlf, [], "converta para LF")

    def test_instalador_sh_comeca_pelo_shebang(self):
        self.assertTrue((RAIZ / "docs" / "install.sh").read_bytes().startswith(b"#!/bin/sh\n"))

    def test_sem_shell_true(self):
        achados = [str(p.relative_to(RAIZ)) for p in (RAIZ / "scripts").glob("*.py")
                   if "shell=True" in p.read_text(encoding="utf-8")]
        self.assertEqual(achados, [])


if __name__ == "__main__":
    unittest.main()
