<p align="center"><img src="assets/banner.svg" alt="claude-hivemind: several PCs sharing one Claude Code brain" width="820"></p>

<h1 align="center">claude-hivemind</h1>

<p align="center"><b>The same Claude Code on every PC you use.</b><br>
Conversations, memories, skills, <code>CLAUDE.md</code> and plugins, synced through a private Git repository that only you can read.</p>

<p align="center">
<a href="https://mop4r.github.io/claude-hivemind/">Website</a> ·
<a href="README.pt-BR.md">Português</a> ·
<a href="HOW-IT-WORKS.md">How it works</a> ·
<a href="SECURITY.md">Security</a>
</p>

---

You start a conversation with Claude Code on your desktop, then pick up the laptop. Without claude-hivemind, the
laptop knows nothing: no conversation to resume, no memory Claude saved about your project, none of the skills you
wrote. With it, the laptop already has all of that when you open Claude Code, and it tells you which conversations
arrived from the other PC so you can `claude --resume` them.

- **Runs by itself.** Claude Code hooks start a sync round when a session starts and ends, and every 10 minutes
  during a conversation. There is no daemon and nothing to remember.
- **Never overwrites newer work.** A three-way sync uploads only what changed on *this* PC since the last round, so a
  PC that was off for a month cannot undo what you did elsewhere.
- **Conflicts are resolved, not lost.** When the same file changed on two PCs, the most recent edit wins and the
  other version is kept in `brain/conflicts/`. `MEMORY.md` keeps the lines from both sides.
- **Big conversations are fine.** Long transcripts go up in 4 MB parts, so each round sends only what was added.
- **Windows, macOS and Linux**, mixed: the same project folder gets the same memory on every PC, even when the user
  name or the system is different.
- **Your repository, your data.** Everything lives in a private GitHub or GitLab repository of your own. There is no
  server, account or telemetry.

## Install

You need [Claude Code](https://claude.com/claude-code), Git 2.28+ and Python 3.11+ (the Windows installer offers to
install Python and Git for you). The [GitHub CLI](https://cli.github.com) is optional: with it, the private repository
is created for you.

**Windows** (PowerShell):

```powershell
irm https://mop4r.github.io/claude-hivemind/install.ps1 | iex
```

**macOS and Linux:**

```sh
curl -fsSL https://mop4r.github.io/claude-hivemind/install.sh | sh
```

The installer downloads the latest release, checks it against the SHA-256 that GitHub publishes, and opens the setup
wizard. The wizard asks before it changes anything:

1. **First PC:** choose *create a new private brain repository*. With the GitHub CLI it is created for you
   (`claude-brain` by default); without it, create an empty **private** repository on GitHub and paste its URL.
2. **Every other PC:** run the same command and choose *connect this PC to my existing brain*, with the same URL.
   What the PC already has is merged in; nothing is thrown away.
3. Pick what this PC syncs, and you are done.

Run the installer again at any time to open the monitor.

<p align="center"><img src="assets/screens/monitor.svg" alt="The claude-hivemind monitor in a terminal: this PC, the brain repository (private), hooks on, last round, and the list of PCs" width="760"></p>

## What is synced

| On your PC | In the brain repository | Notes |
|---|---|---|
| `~/.claude/CLAUDE.md` | `brain/CLAUDE.md` | Your global instructions |
| `~/.claude/skills/` | `brain/skills/` | Skills managed by claude.ai (`synced/`) and folders that are links are left out |
| `~/.claude/projects/<project>/memory/` | `brain/memory/<key>/` | Claude's memory for each project folder; `MEMORY.md` merges lines |
| `~/.claude/projects/<project>/*.jsonl` | `brain/conversations/<key>/` | Conversations; never deleted by the sync, never shrunk |
| `enabledPlugins`, `extraKnownMarketplaces` | `brain/config/plugins.json` | Only added, never removed; missing plugins are installed with `claude plugin install` |
| Extra folders you choose (`~/notes`, `~/.config/nvim`) | `brain/extras/` | Off by default |

`<key>` is the project folder relative to your home: `C:\Users\ana\code\app` and `/home/ana/code/app` both become
`home-code-app`, so they share one memory.

**Never synced:** `settings.json` (only the three claude-hivemind hooks and the plugin list are touched), credentials,
SSH keys, anything outside `~/.claude` unless you add it as an extra folder, and Claude Code sessions opened in
temporary folders.

## Security: the repository must be private

Conversations often contain passwords, API keys, customer data and internal code that you pasted into Claude.
claude-hivemind treats that seriously:

- The wizard refuses to use a public repository, and creates new ones as private.
- Once a day each PC asks the GitHub (or GitLab.com) API, **without any credentials**, whether it can see the
  repository. If it can, the repository is public: the PC **stops sending** and Claude tells you at the start of the
  next conversation. Sending resumes once the repository is private again.
- claude-hivemind never stores a token. Git uses the login you already have (GitHub CLI, Git Credential Manager or SSH).
- There is no server and no telemetry. The only network traffic is `git fetch`/`git push` to your repository, the
  daily privacy check, and the update check when you ask for it.

Read [SECURITY.md](SECURITY.md) for the details and how to report a problem.

## How it works

Each round is a short Python script started by a Claude Code hook:

<p align="center"><img src="assets/diagrams/round.svg" alt="One sync round: lock, fetch and merge, capture what changed here, commit, push, then reflect what changed elsewhere onto this PC" width="760"></p>

The details (three-way merge, conflicts, 4 MB parts, conversations kept only in Git's index, history compaction,
self-repair of a corrupted clone) are in [HOW-IT-WORKS.md](HOW-IT-WORKS.md).

## Settings

The monitor's *What to sync on this PC* changes `~/.claude-hivemind/config.json`, which belongs to each PC:

```json
{
  "areas": {"conversations": true, "memory": true, "skills": true, "claude_md": true},
  "plugins": true,
  "extras": ["notes"],
  "interval_minutes": 10,
  "language": "auto"
}
```

A PC with an area turned off neither sends nor receives it. Invalid values fall back to the defaults.

Command line, for scripts:

```sh
python ~/.claude-hivemind/app/scripts/hivemind.py --status          # this PC and the others
python ~/.claude-hivemind/app/scripts/hivemind.py --sync            # one round now
python ~/.claude-hivemind/app/scripts/hivemind.py --join <url>      # connect a PC without questions
python ~/.claude-hivemind/app/scripts/hivemind.py --update          # latest release, SHA-256 checked
```

## Uninstall

Open the monitor and choose *Uninstall from this PC*, or run
`python ~/.claude-hivemind/app/scripts/hivemind.py --uninstall`. The hooks are removed from `settings.json`. Your
`~/.claude` stays exactly as it is, and so does the repository on GitHub. Add `--remove-data` to also delete
`~/.claude-hivemind` (the local copy of the brain, the sync state and the trash).

## FAQ

**Can I resume on my laptop a conversation I started on my desktop?**
Yes. At the start of the next session on the laptop, Claude lists the conversations that came from other PCs, with
the PC name and the first message. Restart with `claude --resume <sessionId>` to continue one.

**What happens if I edit the same file on two PCs?**
The most recent edit wins on every PC, and the other version is saved in `brain/conflicts/<date>/<pc>/`. Markdown
files where both sides only added lines keep the lines of both.

**What if a PC was off for weeks?**
It only sends what changed on it since its last round, so it cannot bring old copies back. Files that were deleted on
the other PCs are moved to `~/.claude-hivemind/trash/` instead of being deleted outright.

**My conversations are huge. Will the repository explode?**
Transcripts go up in 4 MB parts, so a growing conversation only rewrites its last part. When the repository's history
grows past about 1.5 GB, it is compacted to a single commit, once every PC is ready for it.

**Does it work offline?**
Yes. A round without network commits locally and sends everything in the next round that reaches the repository.
After three rounds in a row without syncing, Claude tells you.

**Does it work with GitLab or a self-hosted Git server?**
Any Git remote works. Privacy is checked automatically only on GitHub and GitLab.com; for other servers you are told
once that it cannot be checked.

**Do I need the GitHub CLI?**
No. It only creates the repository for you on the first PC. Without it, create an empty private repository yourself
and paste the URL.

**Does it work with TagTeam?**
Yes. If [TagTeam](https://github.com/mop4r/tagteam) is installed, conversations that arrive from another PC are handed
to it, so they also show up in Gemini, Grok, Codex and Cursor.

## Development

```sh
python -I -m unittest discover -s tests     # unit tests
python -I tests/e2e_dois_pcs.py             # two simulated PCs
python -I tests/e2e_tres_pcs.py             # three simulated PCs, including a 200 MB conversation
```

The tests never touch your real `~/.claude` or GitHub: they use temporary homes and a local bare repository. See
[CONTRIBUTING.md](CONTRIBUTING.md).

## License

[MIT](LICENSE). claude-hivemind is an independent project and is not affiliated with Anthropic.
