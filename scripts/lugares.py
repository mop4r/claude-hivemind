"""Onde cada coisa mora neste PC.

~/.claude-hivemind/          (HIVEMIND_HOME troca a pasta inteira: testes, instalacao portatil)
  app/                       o codigo (este repo, instalado pela release)
  brain/                     o clone do repo privado do usuario (HIVEMIND_BRAIN troca so ele)
  state/                     base de tres vias, cache de hash, trava, avisos, falhas (deste PC, nunca sobe)
  trash/                     o que o sync tirou do lugar (apagado em outro PC, versao perdedora de fusao)
  config.json                o que sincronizar (config.py)
  pc.json                    id deste PC (gerado na instalacao)
  hivemind.log               log das rodadas
"""
import os
from pathlib import Path

APP = Path(__file__).resolve().parent.parent
BRANCH = "main"           # branch do repo do cerebro
REMOTO = "origin"


def home() -> Path:
    return Path(os.path.expanduser("~"))


def pasta() -> Path:
    return Path(os.environ.get("HIVEMIND_HOME") or (home() / ".claude-hivemind"))


def brain() -> Path:
    return Path(os.environ.get("HIVEMIND_BRAIN") or (pasta() / "brain"))


def estado() -> Path:
    return pasta() / "state"


def lixeira() -> Path:
    return pasta() / "trash"


def arquivo_log() -> Path:
    return pasta() / "hivemind.log"


def claude() -> Path:
    return home() / ".claude"
