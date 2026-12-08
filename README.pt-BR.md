<p align="center"><img src="assets/banner.svg" alt="claude-hivemind: vários PCs com um cérebro só do Claude Code" width="820"></p>

<h1 align="center">claude-hivemind</h1>

<p align="center"><b>O mesmo Claude Code em todos os seus PCs.</b><br>
Conversas, memórias, skills, <code>CLAUDE.md</code> e plugins, sincronizados por um repositório Git privado que só você lê.</p>

<p align="center">
<a href="https://mop4r.github.io/claude-hivemind/pt-br/">Site</a> ·
<a href="README.md">English</a> ·
<a href="HOW-IT-WORKS.md">Como funciona</a> ·
<a href="SECURITY.md">Segurança</a>
</p>

---

Você começa uma conversa com o Claude Code no desktop e depois pega o notebook. Sem o claude-hivemind, o notebook não
sabe de nada: nenhuma conversa para retomar, nenhuma memória que o Claude guardou sobre o projeto, nenhuma das skills
que você escreveu. Com ele, o notebook já tem tudo isso quando o Claude Code abre, e avisa quais conversas chegaram do
outro PC para você retomar com `claude --resume`.

- **Roda sozinho.** Hooks do Claude Code fazem uma rodada quando a sessão começa e termina, e a cada 10 minutos
  durante a conversa. Sem serviço em segundo plano e sem nada para lembrar.
- **Nunca passa por cima do que é mais novo.** A sincronização de três vias só envia o que mudou *neste* PC desde a
  última rodada: um PC desligado há um mês não desfaz o que você fez nos outros.
- **Conflito é resolvido, não perdido.** Quando o mesmo arquivo mudou em dois PCs, vence a edição mais recente e a
  outra versão fica em `brain/conflicts/`. O `MEMORY.md` fica com as linhas dos dois lados.
- **Conversa grande não é problema.** Transcrições longas sobem em partes de 4 MB; cada rodada envia só o que foi
  acrescentado.
- **Windows, macOS e Linux**, misturados: a mesma pasta de projeto tem a mesma memória em todos os PCs, mesmo com
  usuário ou sistema diferente.
- **Seu repositório, seus dados.** Tudo fica num repositório privado seu no GitHub ou no GitLab. Não há servidor,
  conta nem telemetria.

## Instalar

É preciso ter o [Claude Code](https://claude.com/claude-code), o Git 2.28+ e o Python 3.11+ (no Windows o instalador
oferece instalar o Python e o Git). O [GitHub CLI](https://cli.github.com) é opcional: com ele, o repositório privado
é criado para você.

**Windows** (PowerShell):

```powershell
irm https://mop4r.github.io/claude-hivemind/install.ps1 | iex
```

**macOS e Linux:**

```sh
curl -fsSL https://mop4r.github.io/claude-hivemind/install.sh | sh
```

O instalador baixa a versão mais nova, confere o SHA-256 que o GitHub publica e abre o assistente. O assistente
pergunta antes de mudar qualquer coisa:

1. **Primeiro PC:** escolha *criar um repositório privado novo para o cérebro*. Com o GitHub CLI ele é criado para
   você (`claude-brain` por padrão); sem ele, crie um repositório **privado** vazio no GitHub e cole a URL.
2. **Cada um dos outros PCs:** rode o mesmo comando e escolha *ligar este PC ao cérebro que já existe*, com a mesma
   URL. O que o PC já tem é juntado; nada é jogado fora.
3. Escolha o que este PC sincroniza, e pronto.

Rode o instalador de novo quando quiser para abrir o monitor.

<p align="center"><img src="assets/screens/monitor.svg" alt="O monitor do claude-hivemind no terminal: este PC, o repositório do cérebro (privado), hooks ligados, última rodada e a lista de PCs" width="760"></p>

## O que é sincronizado

| No seu PC | No repositório do cérebro | Observação |
|---|---|---|
| `~/.claude/CLAUDE.md` | `brain/CLAUDE.md` | Suas instruções globais |
| `~/.claude/skills/` | `brain/skills/` | Skills do claude.ai (`synced/`) e pastas que são link ficam de fora |
| `~/.claude/projects/<projeto>/memory/` | `brain/memory/<chave>/` | A memória do Claude para cada pasta de projeto; o `MEMORY.md` junta linhas |
| `~/.claude/projects/<projeto>/*.jsonl` | `brain/conversations/<chave>/` | Conversas; a sincronização nunca apaga nem encolhe |
| `enabledPlugins`, `extraKnownMarketplaces` | `brain/config/plugins.json` | Só soma; plugin que falta é instalado com `claude plugin install` |
| Pastas extras que você escolher (`~/notas`, `~/.config/nvim`) | `brain/extras/` | Desligado por padrão |

`<chave>` é a pasta do projeto relativa à home: `C:\Users\ana\code\app` e `/home/ana/code/app` viram `home-code-app`,
e por isso dividem a mesma memória.

**Nunca é sincronizado:** o `settings.json` (só os três hooks do claude-hivemind e a lista de plugins são tocados),
credenciais, chaves SSH, nada fora do `~/.claude` que você não tenha posto como pasta extra, e sessões do Claude Code
abertas em pastas temporárias.

## Segurança: o repositório tem de ser privado

Conversas costumam ter senhas, chaves de API, dados de clientes e código interno que você colou no Claude. O
claude-hivemind leva isso a sério:

- O assistente recusa repositório público e cria os novos como privados.
- Uma vez por dia cada PC pergunta à API do GitHub (ou do GitLab.com), **sem credencial nenhuma**, se consegue ver o
  repositório. Se consegue, ele é público: o PC **para de enviar** e o Claude avisa no começo da próxima conversa. O
  envio volta quando o repositório for privado de novo.
- O claude-hivemind nunca guarda token. O Git usa o login que você já tem (GitHub CLI, Git Credential Manager ou SSH).
- Não há servidor nem telemetria. O único tráfego de rede é `git fetch`/`git push` para o seu repositório, a
  conferência diária de privacidade e a procura de atualização quando você pede.

Detalhes e como relatar um problema em [SECURITY.md](SECURITY.md).

## Como funciona

Cada rodada é um script Python curto que um hook do Claude Code dispara:

<p align="center"><img src="assets/diagrams/round.svg" alt="Uma rodada: trava, busca e junção, captura do que mudou aqui, commit, envio e reflexo do que mudou nos outros PCs" width="760"></p>

Os detalhes (três vias, conflitos, partes de 4 MB, conversas só no índice do Git, compactação do histórico, reparo de
um clone corrompido) estão em [HOW-IT-WORKS.md](HOW-IT-WORKS.md) (em inglês).

## Configuração

No monitor, *O que este PC sincroniza* muda o `~/.claude-hivemind/config.json`, que é de cada PC:

```json
{
  "areas": {"conversations": true, "memory": true, "skills": true, "claude_md": true},
  "plugins": true,
  "extras": ["notas"],
  "interval_minutes": 10,
  "language": "auto"
}
```

PC com uma área desligada não envia nem recebe nada dela. Valor inválido volta ao padrão.

Linha de comando, para scripts:

```sh
python ~/.claude-hivemind/app/scripts/hivemind.py --status          # este PC e os outros
python ~/.claude-hivemind/app/scripts/hivemind.py --sync            # uma rodada agora
python ~/.claude-hivemind/app/scripts/hivemind.py --join <url>      # liga um PC sem perguntas
python ~/.claude-hivemind/app/scripts/hivemind.py --update          # versão mais nova, SHA-256 conferido
```

## Desinstalar

Abra o monitor e escolha *Desinstalar deste PC*, ou rode
`python ~/.claude-hivemind/app/scripts/hivemind.py --uninstall`. Os hooks saem do `settings.json`. O seu `~/.claude`
fica exatamente como está, e o repositório no GitHub também. Com `--remove-data`, apaga também o `~/.claude-hivemind`
(a cópia local do cérebro, o estado da sincronização e a lixeira).

## Perguntas frequentes

**Dá para retomar no notebook uma conversa que comecei no desktop?**
Dá. No começo da próxima sessão no notebook, o Claude lista as conversas que vieram de outros PCs, com o nome do PC e
a primeira mensagem. Reabra com `claude --resume <sessionId>` para continuar uma delas.

**E se eu editar o mesmo arquivo em dois PCs?**
Vence a edição mais recente em todos os PCs, e a outra versão fica em `brain/conflicts/<data>/<pc>/`. Arquivo Markdown
em que os dois lados só acrescentaram linhas fica com as linhas dos dois.

**E se um PC ficar semanas desligado?**
Ele só envia o que mudou nele desde a última rodada, então não traz cópias velhas de volta. Arquivo que foi apagado
nos outros PCs vai para `~/.claude-hivemind/trash/` em vez de sumir de vez.

**Minhas conversas são enormes. O repositório vai explodir?**
As transcrições sobem em partes de 4 MB, então uma conversa que cresce só regrava a última parte. Quando o histórico
do repositório passa de cerca de 1,5 GB, ele é compactado num commit só, assim que todos os PCs estiverem prontos.

**Funciona sem internet?**
Funciona. A rodada sem rede faz o commit local e envia tudo na próxima rodada que alcançar o repositório. Depois de
três rodadas seguidas sem sincronizar, o Claude avisa.

**Funciona com GitLab ou com um servidor Git próprio?**
Qualquer remoto Git funciona. A privacidade só é conferida sozinha no GitHub e no GitLab.com; nos outros, você é
avisado uma vez de que não dá para conferir.

**Preciso do GitHub CLI?**
Não. Ele só cria o repositório para você no primeiro PC. Sem ele, crie um repositório privado vazio e cole a URL.

**Funciona junto com o TagTeam?**
Funciona. Se o [TagTeam](https://github.com/mop4r/tagteam) estiver instalado, as conversas que chegam de outro PC são
passadas a ele, e aparecem também no Gemini, no Grok, no Codex e no Cursor.

## Desenvolvimento

```sh
python -I -m unittest discover -s tests     # testes de unidade
python -I tests/e2e_dois_pcs.py             # dois PCs simulados
python -I tests/e2e_tres_pcs.py             # três PCs simulados, com uma conversa de 200 MB
```

Os testes nunca tocam o seu `~/.claude` nem o GitHub: usam homes temporárias e um repositório local. Veja
[CONTRIBUTING.md](CONTRIBUTING.md).

## Licença

[MIT](LICENSE). O claude-hivemind é um projeto independente, sem ligação com a Anthropic.
