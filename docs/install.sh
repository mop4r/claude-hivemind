#!/bin/sh
# claude-hivemind installer for macOS and Linux. Run in a terminal:
#   curl -fsSL https://mop4r.github.io/claude-hivemind/install.sh | sh
#
# 1. Checks git and Python 3.11+.
# 2. Downloads the latest claude-hivemind release from GitHub and checks it against the SHA-256 that GitHub
#    publishes for it; nothing is extracted if it does not match.
# 3. Puts it in ~/.claude-hivemind/app and opens hivemind.py, the setup wizard, which asks before changing anything.
# Nothing else is sent anywhere. Read this file before running it if you like: it is short on purpose.
set -eu

case "${LANG:-}${LC_ALL:-}" in pt*) PT=1 ;; *) PT=0 ;; esac
say() { if [ "$PT" = 1 ]; then printf '%s\n' "$2"; else printf '%s\n' "$1"; fi; }
fail() { if [ "$PT" = 1 ]; then printf '\033[31m%s\033[0m\n' "$2" >&2; else printf '\033[31m%s\033[0m\n' "$1" >&2; fi; exit 1; }

say "claude-hivemind: the same Claude Code on all your PCs." "claude-hivemind: o mesmo Claude Code em todos os seus PCs."

command -v git >/dev/null 2>&1 || fail \
  "git was not found. Install it (macOS: xcode-select --install; Linux: your package manager) and run this again." \
  "O git nao foi encontrado. Instale (macOS: xcode-select --install; Linux: o gerenciador de pacotes) e rode de novo."

PY=""
for c in python3.13 python3.12 python3.11 python3 python; do
  if command -v "$c" >/dev/null 2>&1 && "$c" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)' </dev/null 2>/dev/null; then
    PY=$(command -v "$c"); break
  fi
done
[ -n "$PY" ] || fail \
  "Python 3.11 or newer was not found. Install it (https://www.python.org/downloads/ or your package manager) and run this again." \
  "Python 3.11 ou mais novo nao foi encontrado. Instale (https://www.python.org/downloads/ ou o gerenciador de pacotes) e rode de novo."
say "Python: $PY" "Python: $PY"

DEST="${HIVEMIND_HOME:-$HOME/.claude-hivemind}/app"
if [ -d "$DEST/.git" ]; then
  say "Already installed with git in $DEST (update with git pull)." "Ja instalado com git em $DEST (atualize com git pull)."
else
  # download, SHA-256 check and extraction in Python (no jq, no unzip needed)
  "$PY" -I - "$DEST" "$PT" <<'PYEOF'
import hashlib, io, json, os, re, shutil, sys, tempfile, urllib.request, zipfile
dest, pt = sys.argv[1], sys.argv[2] == "1"
def say(en, p): print(p if pt else en)
def fail(en, p): sys.exit(p if pt else en)
keep_dirs, keep_files = ("scripts/",), {"README.md", "README.pt-BR.md", "LICENSE", "HOW-IT-WORKS.md", "SECURITY.md"}
local = os.environ.get("HIVEMIND_PACKAGE")
if local:
    say(f"Using the local package {local} (not verified against a release).", f"Usando o pacote local {local} (sem conferir com uma release).")
    data = open(local, "rb").read()
else:
    say("Downloading the latest version from GitHub...", "Baixando a versao mais nova do GitHub...")
    req = urllib.request.Request("https://api.github.com/repos/mop4r/claude-hivemind/releases/latest",
                                 headers={"User-Agent": "claude-hivemind-installer", "Accept": "application/vnd.github+json"})
    rel = json.loads(urllib.request.urlopen(req, timeout=30).read(2_000_000))
    asset = next((a for a in rel.get("assets") or [] if re.match(r"^claude-hivemind-v?\d+\.\d+\.\d+\.zip$", str(a.get("name", "")))), None)
    m = re.match(r"^sha256:([0-9a-f]{64})$", str((asset or {}).get("digest", "")))
    url = str((asset or {}).get("browser_download_url", ""))
    if not asset or not m:
        fail("The latest release has no package with a SHA-256. Nothing was installed.", "A release mais nova nao traz o pacote com SHA-256. Nada foi instalado.")
    if not url.startswith("https://github.com/"):
        fail("Package URL is not on GitHub. Nothing was installed.", "Endereco do pacote fora do GitHub. Nada foi instalado.")
    data = urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "claude-hivemind-installer"}), timeout=120).read(20_000_001)
    if hashlib.sha256(data).hexdigest() != m.group(1):
        fail("The downloaded package does not match the release SHA-256. Nothing was installed.", "O pacote baixado nao confere com o SHA-256 da release. Nada foi instalado.")
    say(f"Package {rel.get('tag_name')} verified (SHA-256).", f"Pacote {rel.get('tag_name')} conferido (SHA-256).")
with zipfile.ZipFile(io.BytesIO(data)) as z:
    members = []
    for info in z.infolist():
        name = info.filename.replace("\\", "/")
        if info.is_dir() or not name.startswith("claude-hivemind/"):
            continue
        rel_ = name[len("claude-hivemind/"):]
        if not rel_ or rel_.startswith("/") or ".." in rel_.split("/") or ":" in rel_:
            fail(f"Suspicious path in the package: {name[:80]}", f"Caminho suspeito no pacote: {name[:80]}")
        if rel_ in keep_files or rel_.startswith(keep_dirs):
            members.append((rel_, info))
    if "scripts/hivemind.py" not in {r for r, _ in members}:
        fail("Package does not look like claude-hivemind. Nothing was installed.", "Pacote sem a estrutura do claude-hivemind. Nada foi instalado.")
    for rel_, info in members:
        target = os.path.join(dest, *rel_.split("/"))
        os.makedirs(os.path.dirname(target), exist_ok=True)
        with z.open(info) as src, open(target, "wb") as out:
            shutil.copyfileobj(src, out)
say(f"Installed in {dest}", f"Instalado em {dest}")
PYEOF
fi

# o assistente pergunta pelo teclado: com "curl | sh" o stdin e o pipe, entao le do terminal. So quando a saida
# tambem e um terminal (alguem olhando): sem isso, uma execucao sem ninguem (CI, script) esperaria para sempre.
if [ -t 1 ] && [ -r /dev/tty ]; then
  exec "$PY" -I "$DEST/scripts/hivemind.py" </dev/tty
else
  exec "$PY" -I "$DEST/scripts/hivemind.py"
fi
