"""O repo do cerebro continua privado? Conversas costumam ter senhas e dados coladas: o hivemind so envia para um
repo privado.

Como confere: um GET anonimo (sem token nenhum) na API do servico, uma vez por dia. Se a API responde o repo para
quem nao esta logado, ele e publico. GitHub e GitLab.com sao conferidos; outro servico nao da para conferir e vira
um aviso unico.

Resultado guardado em state/privacy.json. Publico e "fail closed": enquanto nao vier uma resposta dizendo que o repo
deixou de ser publico, nada e enviado (sem rede nao desfaz o bloqueio). Publico e conferido de novo a cada 10 min,
para voltar a enviar logo depois que o usuario tornar o repo privado."""
import json
import re
import time
import urllib.error
import urllib.parse
import urllib.request

import base

PRIVADO, PUBLICO, DESCONHECIDO, NAO_CONFERE = "private", "public", "unknown", "unverifiable"
VALIDADE_S = 24 * 3600
VALIDADE_PUBLICO_S = 10 * 60
TIMEOUT_S = 10
MAX_RESPOSTA = 512 * 1024
NOME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,99}")
UA = "claude-hivemind (privacy check)"

_RX_URL = (
    re.compile(r"^https://(?:[^@/]+@)?(github\.com|gitlab\.com)/([^/]+)/([^/]+?)(?:\.git)?/?$", re.I),
    re.compile(r"^(?:ssh://)?git@(github\.com|gitlab\.com)[:/]([^/]+)/([^/]+?)(?:\.git)?/?$", re.I),
)


def identificar(url: str):
    """(servico, dono, repo) de uma URL do GitHub ou do GitLab.com; None para outro servico ou formato."""
    for rx in _RX_URL:
        m = rx.match((url or "").strip())
        if m and NOME.fullmatch(m[2]) and NOME.fullmatch(m[3]):
            return m[1].lower(), m[2], m[3]
    return None


def _get(url):
    """(status, corpo) de um GET anonimo, com prazo e TLS verificado. Sem rede: (None, b"")."""
    if not url.startswith(("https://api.github.com/", "https://gitlab.com/api/")):
        return None, b""
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/json"})
    try:
        # nosemgrep: dynamic-urllib-use-detected -- so https da API do GitHub ou do GitLab, conferido logo acima
        with urllib.request.urlopen(req, timeout=TIMEOUT_S) as r:
            return r.status, r.read(MAX_RESPOSTA)
    except urllib.error.HTTPError as e:
        return e.code, b""
    except (urllib.error.URLError, OSError, ValueError):
        return None, b""


def consultar(servico, dono, repo, http=None):
    """PRIVADO, PUBLICO ou DESCONHECIDO (sem rede, limite da API, resposta estranha)."""
    http = http or _get
    if servico == "github.com":
        url = f"https://api.github.com/repos/{dono}/{repo}"
    else:
        url = f"https://gitlab.com/api/v4/projects/{urllib.parse.quote(dono + '/' + repo, safe='')}"
    status, corpo = http(url)
    if status == 404:
        return PRIVADO    # quem nao esta logado nao ve: privado (ou interno, no GitLab)
    if status != 200:
        return DESCONHECIDO
    try:
        d = json.loads(corpo.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        return PUBLICO    # 200 sem login ja basta para saber que e publico
    if servico == "github.com" and isinstance(d, dict) and d.get("private") is True:
        return PRIVADO
    return PUBLICO


def _url_remota(repo):
    r = base.git(repo, "config", "--get", "remote.origin.url", timeout=15)
    return r.stdout.strip() if r is not None and r.returncode == 0 else ""


def _sem_credencial(url):
    """A URL vai para o arquivo de estado: nunca com usuario:senha embutido."""
    return re.sub(r"^(https?://)[^@/]+@", r"\1", url)


def conferir(repo, pasta_estado, log=print, agora=None, http=None):
    """Resultado atual, consultando a API so quando o guardado venceu. Nunca levanta erro."""
    agora = time.time() if agora is None else agora
    f = pasta_estado / "privacy.json"
    guardado = base._ler_json(f, {})
    guardado = guardado if isinstance(guardado, dict) else {}
    url = _sem_credencial(_url_remota(repo))
    if guardado.get("url") == url and guardado.get("resultado") in (PRIVADO, PUBLICO, NAO_CONFERE):
        validade = VALIDADE_PUBLICO_S if guardado["resultado"] == PUBLICO else VALIDADE_S
        if agora - float(guardado.get("quando") or 0) < validade:
            return guardado["resultado"]
    alvo = identificar(url)
    if alvo is None:
        resultado = NAO_CONFERE
    else:
        resultado = consultar(*alvo, http=http)
        if resultado == DESCONHECIDO:
            # sem resposta: vale o ultimo resultado conhecido deste mesmo remoto, e publico continua bloqueado
            anterior = guardado.get("resultado") if guardado.get("url") == url else None
            if anterior == PUBLICO:
                return PUBLICO
            return anterior if anterior in (PRIVADO,) else DESCONHECIDO
    if resultado != guardado.get("resultado") or guardado.get("url") != url:
        log(f"privacy: brain repository is {resultado} ({url})")
    try:
        base._gravar_json(f, {"url": url, "resultado": resultado, "quando": agora,
                              "avisado": guardado.get("avisado") if guardado.get("url") == url else None})
    except OSError as e:
        log(f"privacy: could not save the result: {e}")
    return resultado


def ultimo(pasta_estado):
    d = base._ler_json(pasta_estado / "privacy.json", {})
    return d.get("resultado") if isinstance(d, dict) else None


def avisos(pasta_estado):
    """Aviso para o proximo SessionStart: repo publico (sempre, enquanto for) ou servico que nao da para conferir
    (uma vez so)."""
    f = pasta_estado / "privacy.json"
    d = base._ler_json(f, {})
    if not isinstance(d, dict):
        return []
    if d.get("resultado") == PUBLICO:
        return [f"the brain repository ({d.get('url')}) is PUBLIC. Anyone can read the conversations and memories "
                "in it. Nothing is sent until it is made private (repository Settings > Danger Zone > Change "
                "visibility). Consider whether something sensitive was already exposed"]
    if d.get("resultado") == NAO_CONFERE and not d.get("avisado"):
        d["avisado"] = True
        try:
            base._gravar_json(f, d)
        except OSError:
            return []
        return [f"the brain repository ({d.get('url')}) is not on GitHub or GitLab.com, so claude-hivemind cannot "
                "check that it is private. Make sure only you can read it"]
    return []
