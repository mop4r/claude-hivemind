"""claude-hivemind: assistente de instalacao e monitor.

Sem argumentos: abre o assistente (PC ainda sem cerebro) ou o monitor (PC ja ligado). Menus numerados, so com
input(): funciona igual no Windows, no macOS e no Linux, sem biblioteca nenhuma.

Sem perguntas (scripts, testes):
  hivemind.py --status [--json]          estado deste PC e dos outros
  hivemind.py --sync                     uma rodada agora
  hivemind.py --create-gh NOME           primeiro PC: cria o repo privado pelo GitHub CLI
  hivemind.py --create URL               primeiro PC: usa um repo privado vazio que ja existe
  hivemind.py --join URL [--yes]         outro PC: entra no cerebro que ja existe
  hivemind.py --update                   baixa e aplica a release mais nova (instalacao pelo pacote)
  hivemind.py --uninstall [--remove-data]
"""
import json
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import atualizar  # noqa: E402
import base  # noqa: E402
import cerebro  # noqa: E402
import config  # noqa: E402
import instalar  # noqa: E402
import lugares  # noqa: E402
import privacidade  # noqa: E402

TEXTOS = {
    "titulo": ("claude-hivemind {v}", "claude-hivemind {v}"),
    "lema": ("Keeps Claude Code the same on all your PCs: conversations, memories, skills, CLAUDE.md and plugins.",
             "Deixa o Claude Code igual em todos os seus PCs: conversas, memorias, skills, CLAUDE.md e plugins."),
    "checagens": ("Checking this PC...", "Conferindo este PC..."),
    "git_ok": ("git {v}", "git {v}"),
    "git_falta": ("git 2.28 or newer is required. Install it from https://git-scm.com/downloads and run this again.",
                  "E preciso do git 2.28 ou mais novo. Instale em https://git-scm.com/downloads e rode de novo."),
    "claude_ok": ("Claude Code folder found ({p})", "Pasta do Claude Code encontrada ({p})"),
    "claude_falta": ("Claude Code folder not found ({p}). Open Claude Code once on this PC first.",
                     "Pasta do Claude Code nao encontrada ({p}). Abra o Claude Code uma vez neste PC antes."),
    "gh_ok": ("GitHub CLI logged in", "GitHub CLI com login feito"),
    "gh_deslogado": ("GitHub CLI installed but not logged in (run: gh auth login)",
                     "GitHub CLI instalado, sem login (rode: gh auth login)"),
    "gh_ausente": ("GitHub CLI not installed (optional: https://cli.github.com)",
                   "GitHub CLI nao instalado (opcional: https://cli.github.com)"),
    "primeiro": ("Is this the first PC where you are setting up claude-hivemind?",
                 "Este e o primeiro PC em que voce instala o claude-hivemind?"),
    "op_criar": ("Yes: create a new private brain repository", "Sim: criar um repositorio privado novo para o cerebro"),
    "op_entrar": ("No: connect this PC to my existing brain", "Nao: ligar este PC ao cerebro que ja existe"),
    "op_sair": ("Exit", "Sair"),
    "como_criar": ("How do you want to create the private repository?", "Como criar o repositorio privado?"),
    "op_gh": ("Automatically, with the GitHub CLI (recommended)", "Automatico, pelo GitHub CLI (recomendado)"),
    "op_url": ("I already created an EMPTY private repository; I will paste its URL",
               "Ja criei um repositorio privado VAZIO; vou colar a URL"),
    "nome_repo": ("Repository name", "Nome do repositorio"),
    "cole_url": ("Paste the repository URL (https://... or git@...)", "Cole a URL do repositorio (https://... ou git@...)"),
    "url_invalida": ("That does not look like a repository URL.", "Isso nao parece a URL de um repositorio."),
    "criando": ("Creating the private repository and sending the first commit...",
                "Criando o repositorio privado e enviando o primeiro commit..."),
    "clonando": ("Downloading the brain (the first time can take a while)...",
                 "Baixando o cerebro (na primeira vez pode demorar)..."),
    "publico": ("The repository is PUBLIC. Conversations often contain passwords and personal data, so claude-hivemind "
                "only works with a private repository. Make it private (Settings > Danger Zone > Change visibility) and "
                "run this again. Nothing was sent.",
                "O repositorio esta PUBLICO. Conversas costumam ter senhas e dados pessoais, entao o claude-hivemind so "
                "funciona com repositorio privado. Torne-o privado (Settings > Danger Zone > Change visibility) e rode "
                "de novo. Nada foi enviado."),
    "nao_vazio": ("That repository is not empty. On the first PC use a new, empty repository; to connect to an existing "
                  "brain, choose 'No' in the first question.",
                  "Esse repositorio nao esta vazio. No primeiro PC use um repositorio novo e vazio; para ligar a um "
                  "cerebro que ja existe, escolha 'Nao' na primeira pergunta."),
    "estranho": ("This repository has files that do not look like a claude-hivemind brain. Use it anyway?",
                 "Este repositorio tem arquivos que nao parecem de um cerebro do claude-hivemind. Usar mesmo assim?"),
    "nao_confere": ("This repository is not on GitHub or GitLab.com, so its privacy cannot be checked. Make sure only "
                    "you can read it.",
                    "Este repositorio nao esta no GitHub nem no GitLab.com, entao a privacidade dele nao pode ser "
                    "conferida. Garanta que so voce consegue ler."),
    "o_que": ("What should this PC sync? (type a number to switch it, Enter to continue)",
              "O que este PC sincroniza? (digite um numero para trocar, Enter para seguir)"),
    "a_conversations": ("Conversations", "Conversas"),
    "a_memory": ("Memories (per project folder)", "Memorias (por pasta de projeto)"),
    "a_skills": ("Skills (~/.claude/skills)", "Skills (~/.claude/skills)"),
    "a_claude_md": ("CLAUDE.md (global instructions)", "CLAUDE.md (instrucoes globais)"),
    "a_plugins": ("Plugins and marketplaces", "Plugins e marketplaces"),
    "a_extras": ("Extra folders inside your home: {lista}", "Pastas extras dentro da sua home: {lista}"),
    "nenhuma": ("none", "nenhuma"),
    "extra_pergunta": ("Folder relative to your home to add or remove (e.g. notes or .config/nvim; Enter = cancel)",
                       "Pasta relativa a sua home para incluir ou tirar (ex.: notas ou .config/nvim; Enter = cancelar)"),
    "extra_invalida": ("Use a folder inside your home, without '..' and outside .claude and .claude-hivemind.",
                       "Use uma pasta dentro da sua home, sem '..' e fora de .claude e .claude-hivemind."),
    "vai_ligar": ("Adding the claude-hivemind hooks to {f} (a backup is kept next to it)...",
                  "Ligando os hooks do claude-hivemind em {f} (fica um backup ao lado)..."),
    "juntar": ("What is already on this PC is merged with the brain: memories keep the lines from both sides, and when "
               "the same file differs the most recent edit wins (the other is kept in brain/conflicts/).",
               "O que ja existe neste PC e juntado ao cerebro: as memorias ficam com as linhas dos dois lados, e quando "
               "o mesmo arquivo difere vence a edicao mais recente (a outra fica em brain/conflicts/)."),
    "primeira_rodada": ("First sync round...", "Primeira rodada de sincronizacao..."),
    "pronto": ("Done. From now on it runs by itself when Claude Code starts and ends, and every {n} minutes during a "
               "conversation. Run this program again to see the status.",
               "Pronto. Daqui em diante roda sozinho quando o Claude Code abre e fecha, e a cada {n} minutos durante a "
               "conversa. Rode este programa de novo para ver o estado."),
    "proximo_pc": ("On your other PCs, install claude-hivemind and choose 'No' with this URL: {url}",
                   "Nos seus outros PCs, instale o claude-hivemind e escolha 'Nao' com esta URL: {url}"),
    "rodada_falhou": ("The first round did not sync. See the log below and run 'Sync now' from the monitor.",
                      "A primeira rodada nao sincronizou. Veja o log abaixo e use 'Sincronizar agora' no monitor."),
    "erro": ("Error: {e}", "Erro: {e}"),
    "settings_invalido": ("~/.claude/settings.json is not valid JSON; fix it and run this again. Nothing was changed.",
                          "O ~/.claude/settings.json nao e um JSON valido; corrija e rode de novo. Nada foi mudado."),
    "m_pc": ("This PC: {pc}", "Este PC: {pc}"),
    "m_cerebro": ("Brain: {url} ({priv})", "Cerebro: {url} ({priv})"),
    "priv_private": ("private", "privado"),
    "priv_public": ("PUBLIC: nothing is being sent", "PUBLICO: nada esta sendo enviado"),
    "priv_unverifiable": ("privacy cannot be checked", "privacidade nao conferida"),
    "priv_unknown": ("not checked yet", "ainda nao conferido"),
    "m_hooks_on": ("Hooks: on", "Hooks: ligados"),
    "m_hooks_off": ("Hooks: OFF (choose 'Repair hooks')", "Hooks: DESLIGADOS (escolha 'Religar hooks')"),
    "m_rodada": ("Last round: {quando} | last good: {boa} | failures in a row: {n}",
                 "Ultima rodada: {quando} | ultima boa: {boa} | falhas seguidas: {n}"),
    "m_erro": ("Last error: {e}", "Ultimo erro: {e}"),
    "m_pcs": ("PCs in this brain:", "PCs neste cerebro:"),
    "m_este": ("(this PC)", "(este PC)"),
    "m_conflitos": ("Conflict copies kept in brain/conflicts: {n}", "Copias de conflito guardadas em brain/conflicts: {n}"),
    "nunca": ("never", "nunca"),
    "ha": ("{t} ago", "ha {t}"),
    "menu_sync": ("Sync now", "Sincronizar agora"),
    "menu_areas": ("What to sync on this PC", "O que este PC sincroniza"),
    "menu_log": ("Show the log", "Ver o log"),
    "menu_update": ("Check for updates", "Procurar atualizacao"),
    "menu_hooks": ("Repair hooks", "Religar hooks"),
    "menu_desinstalar": ("Uninstall from this PC", "Desinstalar deste PC"),
    "escolha": ("Choose", "Escolha"),
    "sincronizando": ("Syncing...", "Sincronizando..."),
    "sync_ok": ("Synced.", "Sincronizado."),
    "sync_falhou": ("Not synced: {e}", "Nao sincronizou: {e}"),
    "salvo": ("Saved. It applies from the next round.", "Salvo. Vale a partir da proxima rodada."),
    "sem_atualizacao": ("You have the latest version ({v}).", "Voce ja tem a versao mais nova ({v})."),
    "tem_atualizacao": ("Version {v} is available. Install it now?", "A versao {v} esta disponivel. Instalar agora?"),
    "atualizado": ("Updated to {v}. Open this program again.", "Atualizado para {v}. Abra este programa de novo."),
    "dev": ("Running from a git clone: update with 'git pull' in {p}.", "Rodando de um clone do git: atualize com 'git pull' em {p}."),
    "desinstalar_q": ("Remove the claude-hivemind hooks from this PC? Your ~/.claude files stay as they are, and so does "
                      "the repository on GitHub.",
                      "Tirar os hooks do claude-hivemind deste PC? Os arquivos do ~/.claude ficam como estao, e o "
                      "repositorio no GitHub tambem."),
    "apagar_pasta_q": ("Also delete {p} (local copy of the brain, state and trash)?",
                       "Apagar tambem {p} (copia local do cerebro, estado e lixeira)?"),
    "desinstalado": ("Uninstalled. Hooks removed.", "Desinstalado. Hooks removidos."),
    "sim_nao": (" [y/N] ", " [s/N] "),
    "enter": ("Press Enter to continue", "Enter para continuar"),
}
IDIOMA = "en"


def t(chave, **kw):
    en, pt = TEXTOS[chave]
    return (pt if IDIOMA == "pt" else en).format(**kw)


def _cores():
    if not sys.stdout.isatty():
        return False
    if os.name != "nt":
        return True
    try:
        import ctypes
        k = ctypes.windll.kernel32
        h = k.GetStdHandle(-11)
        modo = ctypes.c_uint32()
        return bool(k.GetConsoleMode(h, ctypes.byref(modo)) and k.SetConsoleMode(h, modo.value | 0x0004))
    except (AttributeError, OSError):
        return False


COR = False
CODIGOS = {"verde": "32", "amarelo": "33", "vermelho": "31", "negrito": "1", "fraco": "2", "ciano": "36"}


def c(texto, *nomes):
    if not COR or not nomes:
        return str(texto)
    return f"\x1b[{';'.join(CODIGOS[n] for n in nomes)}m{texto}\x1b[0m"


def ok(texto):
    print(c("  ✓ ", "verde") + texto if COR else "  [ok] " + texto)


def aviso(texto):
    print(c("  ! ", "amarelo") + texto if COR else "  [!] " + texto)


def falha(texto):
    print(c("  ✗ ", "vermelho") + texto if COR else "  [x] " + texto)


ENTRADA_FECHADA = False   # sem terminal (stdin fechado): cada menu vale como "Sair", nunca repete a pergunta


def perguntar(texto, padrao=""):
    global ENTRADA_FECHADA
    try:
        r = input(f"{texto}{f' [{padrao}]' if padrao else ''}: ").strip()
    except EOFError:
        ENTRADA_FECHADA = True
        print()
        return padrao
    return r or padrao


def sim(texto):
    try:
        r = input(texto + t("sim_nao")).strip().lower()
    except EOFError:
        return False
    return r[:1] in ("y", "s")


def menu(titulo, opcoes):
    """opcoes: [(tecla, texto)]. Devolve a tecla escolhida."""
    print()
    print(c(titulo, "negrito"))
    for tecla, texto in opcoes:
        print(f"  {tecla}) {texto}")
    validas = {tecla for tecla, _ in opcoes}
    while True:
        r = perguntar(t("escolha"))
        if r in validas:
            return r
        if ENTRADA_FECHADA:
            return "0"


def cabecalho():
    print()
    print(c(t("titulo", v=base.VERSAO), "negrito", "ciano"))
    print(t("lema"))


# ---- assistente --------------------------------------------------------------------------------------

def checagens():
    print()
    print(t("checagens"))
    v = instalar.versao_git()
    if not v or v < instalar.GIT_MINIMO:
        falha(t("git_falta"))
        return None
    ok(t("git_ok", v=".".join(map(str, v))))
    claude = lugares.claude()
    if claude.is_dir():
        ok(t("claude_ok", p=claude))
    else:
        aviso(t("claude_falta", p=claude))
    gh = instalar.estado_gh()
    (ok if gh == "ok" else aviso)(t({"ok": "gh_ok", "deslogado": "gh_deslogado", "ausente": "gh_ausente"}[gh]))
    return gh


def escolher_areas(cfg):
    """Liga e desliga as areas e as pastas extras. Devolve o cfg mudado."""
    chaves = ["conversations", "memory", "skills", "claude_md"]
    while True:
        print()
        print(c(t("o_que"), "negrito"))
        for i, a in enumerate(chaves, 1):
            print(f"  {i}) [{'x' if cfg['areas'][a] else ' '}] {t('a_' + a)}")
        print(f"  5) [{'x' if cfg['plugins'] else ' '}] {t('a_plugins')}")
        print(f"  6) {t('a_extras', lista=', '.join(cfg['extras']) or t('nenhuma'))}")
        r = perguntar(t("escolha"))
        if not r:
            return cfg
        if r in ("1", "2", "3", "4"):
            a = chaves[int(r) - 1]
            cfg["areas"][a] = not cfg["areas"][a]
        elif r == "5":
            cfg["plugins"] = not cfg["plugins"]
        elif r == "6":
            pasta = perguntar(t("extra_pergunta")).replace("\\", "/").strip("/")
            if not pasta:
                continue
            if pasta in cfg["extras"]:
                cfg["extras"].remove(pasta)
            elif cerebro.extra_valido(pasta) and len(cfg["extras"]) < config.MAX_EXTRAS:
                cfg["extras"].append(pasta)
            else:
                aviso(t("extra_invalida"))


def _erro_amigavel(e):
    msg = str(e)
    if msg == "public":
        falha(t("publico"))
    elif msg == "not-empty":
        falha(t("nao_vazio"))
    elif msg == "settings-invalid":
        falha(t("settings_invalido"))
    else:
        falha(t("erro", e=msg))


def configurar_e_ligar(cfg, url):
    pasta = lugares.pasta()
    print()
    print(t("vai_ligar", f=lugares.claude() / "settings.json"))
    instalar.ligar(pasta, sys.executable, cfg)
    if privacidade.ultimo(pasta / "state") == privacidade.NAO_CONFERE:
        aviso(t("nao_confere"))
    print(t("primeira_rodada"))
    instalar.sincronizar_agora()
    e = instalar.estado(pasta)
    print()
    if e["falhas_seguidas"] == 0 and e["ultima_boa"]:
        ok(t("pronto", n=cfg["interval_minutes"]))
        print()
        print(t("proximo_pc", url=url))
    else:
        falha(t("rodada_falhou"))
        for linha in instalar.ultimas_linhas_do_log(12):
            print("    " + linha)


def criar(gh, url=None, nome=None):
    pasta = lugares.pasta()
    pc = instalar.garantir_pc(pasta)
    if url is None and nome is None:
        opcoes = ([("1", t("op_gh"))] if gh == "ok" else []) + [("2", t("op_url")), ("0", t("op_sair"))]
        r = menu(t("como_criar"), opcoes)
        if r == "0":
            return False
        if r == "1":
            nome = perguntar(t("nome_repo"), "claude-brain")
        else:
            url = perguntar(t("cole_url"))
    try:
        if nome is not None:
            print(t("criando"))
            url = instalar.criar_repo_no_github(nome)
        if not instalar.url_valida(url):
            falha(t("url_invalida"))
            return False
        print(t("criando"))
        instalar.criar_cerebro(lugares.brain(), url, pc, pasta / "state")
    except instalar.ErroInstalacao as e:
        _erro_amigavel(e)
        return False
    return url


def entrar(url=None, sem_perguntas=False):
    pasta = lugares.pasta()
    pc = instalar.garantir_pc(pasta)
    url = url or perguntar(t("cole_url"))
    if not instalar.url_valida(url):
        falha(t("url_invalida"))
        return False
    print(t("clonando"))
    try:
        tipo = instalar.entrar_no_cerebro(lugares.brain(), url, pc, pasta / "state")
    except instalar.ErroInstalacao as e:
        _erro_amigavel(e)
        return False
    if tipo == "estranho" and not sem_perguntas and not sim(t("estranho")):
        instalar.apagar_arvore(lugares.brain())
        return False
    print()
    print(t("juntar"))
    return url


def assistente():
    cabecalho()
    gh = checagens()
    if gh is None:
        return 1
    r = menu(t("primeiro"), [("1", t("op_criar")), ("2", t("op_entrar")), ("0", t("op_sair"))])
    if r == "0":
        return 0
    url = criar(gh) if r == "1" else entrar()
    if not url:
        return 1
    cfg = escolher_areas(config.ler())
    try:
        configurar_e_ligar(cfg, url)
    except instalar.ErroInstalacao as e:
        _erro_amigavel(e)
        return 1
    return 0


# ---- monitor -----------------------------------------------------------------------------------------

def _ha(segundos):
    if segundos < 90:
        return f"{int(segundos)} s"
    if segundos < 5400:
        return f"{int(segundos // 60)} min"
    if segundos < 172800:
        return f"{int(segundos // 3600)} h"
    return f"{int(segundos // 86400)} d"


def linhas_monitor(e, agora=None):
    agora = agora or time.time()
    out = [t("m_pc", pc=e["pc"] or "?")]
    priv = e["privacidade"] or "unknown"
    cor_priv = {"private": "verde", "public": "vermelho"}.get(priv, "amarelo")
    out.append(t("m_cerebro", url=e["url"] or "?", priv=c(t("priv_" + priv), cor_priv)))
    out.append(c(t("m_hooks_on"), "verde") if e["hooks"] else c(t("m_hooks_off"), "vermelho"))
    quando = t("ha", t=_ha(agora - e["ultima_rodada"])) if e["ultima_rodada"] else t("nunca")
    boa = (e["ultima_boa"] or t("nunca"))[:19].replace("T", " ")
    n = e["falhas_seguidas"]
    out.append(t("m_rodada", quando=quando, boa=boa, n=c(n, "vermelho") if n >= 3 else n))
    if n and e["erro"]:
        out.append(c(t("m_erro", e=e["erro"]), "amarelo"))
    out.append("")
    out.append(t("m_pcs"))
    for p in e["pcs"]:
        este = " " + t("m_este") if p["id"] == e["pc"] else ""
        falhas = c(f"  {p['falhas']} failures", "vermelho") if p["falhas"] >= 3 else ""
        out.append(f"  {p['id']}{este}  {p['sistema']}  {p['quando'].replace('T', ' ')}  {p['versao']}{falhas}")
    out.append(t("m_conflitos", n=e["conflitos"]))
    return out


def tela_atualizar():
    if not atualizar.eh_pasta_do_app(str(lugares.APP)):
        print(t("dev", p=lugares.APP))
        return
    try:
        rel = atualizar.release_mais_nova()
        if not atualizar.ha_versao_nova(base.VERSAO, rel):
            ok(t("sem_atualizacao", v=base.VERSAO))
            return
        if sim(t("tem_atualizacao", v=rel["versao"])):
            atualizar.aplicar(atualizar.baixar(rel), str(lugares.APP))
            ok(t("atualizado", v=rel["versao"]))
            raise SystemExit(0)
    except atualizar.ErroAtualizacao as e:
        falha(t("erro", e=e))


def desinstalar(apagar=None):
    if apagar is None:
        if not sim(t("desinstalar_q")):
            return False
        apagar = sim(t("apagar_pasta_q", p=lugares.pasta()))
    try:
        instalar.desligar(lugares.pasta(), apagar_pasta=apagar)
    except instalar.ErroInstalacao as e:
        _erro_amigavel(e)
        return False
    ok(t("desinstalado"))
    return True


def monitor():
    while True:
        cabecalho()
        print()
        for linha in linhas_monitor(instalar.estado()):
            print(linha)
        r = menu("", [("1", t("menu_sync")), ("2", t("menu_areas")), ("3", t("menu_log")), ("4", t("menu_update")),
                      ("5", t("menu_hooks")), ("6", t("menu_desinstalar")), ("0", t("op_sair"))])
        if r == "0":
            return 0
        if r == "1":
            print(t("sincronizando"))
            instalar.sincronizar_agora()
            e = instalar.estado()
            (ok(t("sync_ok")) if e["falhas_seguidas"] == 0 else falha(t("sync_falhou", e=e["erro"])))
        elif r == "2":
            cfg = escolher_areas(config.ler())
            config.gravar(cfg)
            ok(t("salvo"))
        elif r == "3":
            print()
            for linha in instalar.ultimas_linhas_do_log(40):
                print("  " + linha)
        elif r == "4":
            tela_atualizar()
        elif r == "5":
            try:
                instalar.ligar(lugares.pasta(), sys.executable)
                ok(t("m_hooks_on"))
            except instalar.ErroInstalacao as e:
                _erro_amigavel(e)
        elif r == "6":
            if desinstalar():
                return 0
        perguntar(t("enter"))


# ---- entrada -----------------------------------------------------------------------------------------

def _arg(nome):
    if nome in sys.argv:
        i = sys.argv.index(nome)
        if i + 1 < len(sys.argv):
            return sys.argv[i + 1]
    return None


def main():
    global IDIOMA, COR
    IDIOMA = config.idioma(config.ler())
    COR = _cores()
    if "--status" in sys.argv:
        e = instalar.estado()
        if "--json" in sys.argv:
            print(json.dumps(e, ensure_ascii=False, indent=2, default=str))
        else:
            for linha in linhas_monitor(e):
                print(linha)
        return 0
    if "--sync" in sys.argv:
        return 0 if instalar.sincronizar_agora() and instalar.estado()["falhas_seguidas"] == 0 else 1
    if "--update" in sys.argv:
        tela_atualizar()
        return 0
    if "--uninstall" in sys.argv:
        return 0 if desinstalar(apagar="--remove-data" in sys.argv) else 1
    for flag in ("--create-gh", "--create", "--join"):
        valor = _arg(flag)
        if valor is None:
            continue
        if instalar.versao_git() is None or instalar.versao_git() < instalar.GIT_MINIMO:
            falha(t("git_falta"))
            return 1
        if flag == "--join":
            url = entrar(valor, sem_perguntas="--yes" in sys.argv)
        else:
            url = criar(instalar.estado_gh(), url=valor if flag == "--create" else None,
                        nome=valor if flag == "--create-gh" else None)
        if not url:
            return 1
        try:
            configurar_e_ligar(config.ler(), url)
        except instalar.ErroInstalacao as e:
            _erro_amigavel(e)
            return 1
        return 0
    if instalar.instalado():
        return monitor()
    return assistente()


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except KeyboardInterrupt:
        print()
        raise SystemExit(130) from None
