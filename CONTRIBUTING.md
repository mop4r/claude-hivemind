# Contributing

Thanks for helping. claude-hivemind moves people's conversations and memories between machines, so the bar is:
**never lose data, never block Claude Code, never push to a public repository.**

## Setup

Python 3.11+ and Git 2.28+. No dependencies.

```sh
git clone https://github.com/mop4r/claude-hivemind
cd claude-hivemind
python -I -m unittest discover -s tests -v
python -I tests/e2e_dois_pcs.py
python -I tests/e2e_tres_pcs.py
```

To try your changes on your own machine, point the installer at your clone: run
`python -I scripts/hivemind.py` from the repository. The hooks will call the `sync.py` of the clone.

## Rules for changes

- **Tests first** for any change in behaviour, and the end-to-end tests must stay green on Windows, macOS and Linux
  (CI runs all three).
- Tests never touch the real `~/.claude`, `~/.claude-hivemind` or GitHub: use temporary homes and a local bare
  repository (`tests/_isolar.py` sets `HIVEMIND_HOME` for every test module).
- Everything that runs in a hook must be fast, quiet and impossible to crash Claude Code: errors go to
  `hivemind.log`, never to stdout (stdout is the hook's JSON).
- External commands are argument lists with a time limit; no `shell=True`.
- Anything read from the brain repository is data from another machine: validate it before using it as a path, a
  command argument or a message.
- Messages shown to the user exist in English and Portuguese (`TEXTOS` in `hivemind.py`). Messages for Claude (hook
  output) are in English; Claude answers the user in the user's language.

Internal names and comments are in Portuguese, the language the project started in. New code may follow either, but
keep a file consistent.

## Releases

1. Bump `VERSAO` in `scripts/base.py`.
2. Tag `vX.Y.Z` on `main`.
3. Build the package and attach it to the release:

   ```sh
   git archive --prefix=claude-hivemind/ -o claude-hivemind-vX.Y.Z.zip HEAD scripts README.md README.pt-BR.md LICENSE HOW-IT-WORKS.md SECURITY.md
   gh release create vX.Y.Z claude-hivemind-vX.Y.Z.zip --title vX.Y.Z --notes-file notes.md
   ```

The installers refuse a release without this package, because they check it against the SHA-256 GitHub publishes.
