# How claude-hivemind works

This page is for people who want to know what happens to their files before trusting a tool with them, and for
contributors. For installing and using it, see the [README](README.md).

## The pieces

```
~/.claude/                    what Claude Code reads and writes (never moved, never replaced)
~/.claude-hivemind/
  app/                        the code (a release, or a git clone for development)
  brain/                      a clone of your private brain repository
  state/                      this PC's three-way base, hash cache, lock, notices, failures, privacy check
  trash/                      files the sync took out of place (deleted on another PC, merge leftovers)
  config.json                 what this PC syncs
  pc.json                     this PC's id, generated once
  hivemind.log                one line per round (rotated at 5 MB)
```

Inside the brain repository everything lives under `brain/`:

```
brain/
  CLAUDE.md
  skills/<name>/...
  memory/<key>/...            one folder per project folder, <key> relative to the home
  conversations/<key>/...     transcripts, large ones in 4 MB parts (<id>.jsonl.parte-001, -002, ...)
  extras/<path>/...           extra folders chosen in config.json
  config/plugins.json         plugins and marketplaces enabled on any PC
  config/renames.json         old key -> new key, when a project folder moves
  origins/<pc>.json           conversations born on each PC
  status/<pc>.json            each PC's last round (version, system, failures)
  conflicts/<date>/<pc>/      the losing version of every conflict
```

## One round

<p align="center"><img src="assets/diagrams/round.svg" alt="One sync round in seven steps" width="760"></p>

Claude Code runs `sync.py` from three hooks in `~/.claude/settings.json`:

| Hook | What it does | Time limit |
|---|---|---|
| `SessionStart` | a full round, then tells Claude about conversations from other PCs and any notices | 300 s |
| `SessionEnd` | a full round | 300 s |
| `Stop` (after each reply) | if no round ran in the last N minutes, starts one in the background and returns at once | 15 s |

The `Stop` hook exists because closing the terminal window does not run `SessionEnd`. Without it, a conversation would
only travel the next time Claude Code opened on the same PC.

A round:

1. **Lock.** One round at a time per PC. A lock left by a round that died (window closed mid-hook) is detected by its
   PID and removed.
2. **Fetch and merge** the `main` branch of the brain repository. A Git conflict is resolved file by file (below).
3. **Capture.** For every synced file, compare three hashes: *local* (now), *repo* (now) and *base* (both sides at
   the end of this PC's last round). Only what changed **here** since the base goes into the repository.
4. **Commit** under `brain/` only, with the PC's status and the list of conversations born here.
5. **Push.** If the repository turned public, nothing is pushed (see Privacy).
6. **Reflect.** Write onto this PC what changed in the repository and not here; move to the trash what was deleted
   elsewhere. Save the new base.
7. **Notices.** Conflicts resolved, a public repository, or a PC that stopped syncing become a short message for
   Claude at the next `SessionStart`.

## Why three-way

A two-way copy cannot tell "I changed this" from "the other PC changed this". The classic failure: a laptop that was
off for a month comes back with old copies and, being "newer" by modification date or simply last to write, overwrites
a week of edits made on the desktop.

With a base, each PC knows what *it* changed:

| local vs base | repo vs base | Result |
|---|---|---|
| same | same | nothing to do |
| changed | same | send the local version |
| same | changed | receive the repository version |
| changed | changed | conflict |
| deleted | same | delete from the repository |
| deleted | changed | the edit wins: the file comes back |

On a PC's very first round there is no base. A local file identical to *any* version that ever passed through the
repository is an old copy: the repository wins without a conflict, and if that file no longer exists in the
repository, it was deleted elsewhere and goes to the trash.

## Conflicts

<p align="center"><img src="assets/diagrams/conflict.svg" alt="The same file edited on two PCs: the most recent edit wins everywhere and the other is kept in brain/conflicts" width="760"></p>

- **Ordinary files:** the most recent edit wins on every PC. The other version is saved in
  `brain/conflicts/<date>/<pc>/<path>`, so nothing is lost.
- **`MEMORY.md`:** the lines of both sides are kept.
- **Markdown where both sides only added lines** (a rule list, a log): both additions are kept (`git merge-file
  --union`). If either side rewrote or deleted a line, the ordinary rule applies, because merging two rewrites of the
  same paragraph would leave both in the file.
- **Conversations:** the longer transcript wins, and a conversation is never shrunk: a shorter version coming from an
  outdated PC is ignored and the longer one goes back up.
- **Edited on one side, deleted on the other:** the edit wins.

## Large conversations

Git hosts reject files over 100 MB, and a long Claude Code transcript can pass that. Transcripts over 4 MB are stored
as numbered 4 MB parts:

<p align="center"><img src="assets/diagrams/parts.svg" alt="A growing conversation split in 4 MB parts: only the last part changes in each round" width="760"></p>

Conversations only grow at the end, so each round rewrites only the last part, and Git stores the older parts once.

Conversations are also kept **only in Git's index** in your clone (sparse checkout): they exist once in
`~/.claude/projects` and once inside `.git`, never a third time as a working-tree copy.

## History compaction

Even with parts, every round adds versions, and the repository grows. When the local `.git` passes about 1.5 GB and
every PC has announced in `status/<pc>.json` that it knows how to adopt a rewritten history, one PC replaces `main`
with a single commit holding the current state (`--force-with-lease`, so it never overwrites a push it has not seen).
The other PCs notice the rewrite on their next fetch, adopt the new `main` without losing anything they had not sent
yet, and drop the old history from their own `.git`.

## Privacy

On every round (cached for a day; for ten minutes while the answer is "public"), `privacidade.py` sends an
**anonymous** request to `api.github.com/repos/<owner>/<repo>` or `gitlab.com/api/v4/projects/<owner>%2F<repo>`:

- `404`: an anonymous visitor cannot see it, so it is private. Rounds continue.
- `200`: the repository is public. No push happens, and Claude tells you at every `SessionStart` until it is private
  again. A network error never unblocks a public repository.
- Other hosts: rounds continue, and you are told once that privacy cannot be checked.

No token is ever sent in this check, and the URL stored in `state/privacy.json` has any embedded credentials removed.

## Self-repair

A crash or unstable RAM can leave a corrupted object in `.git`, and then every fetch fails. When Git reports
corruption, the round rebuilds the object from the copy in `~/.claude` (conversations, memories) or from the remote;
if a pack file is corrupted, the `.git` is replaced by a fresh clone while keeping in the working tree everything this
PC had not sent yet. Inside a conversation hook the repair runs in the background, so the hook never times out.

## A PC that stops syncing

A round counts as synced only if it fetched, merged and pushed. Otherwise `state/failures.json` counts the rounds in
a row, and on the third one Claude tells you at the next `SessionStart`, with the error and the last good round.
`status/<pc>.json` in the repository shows the same for every PC, so the monitor on one PC can show that another one
stopped.

## Moving a project folder

The memory of `~/code/app` lives under the key `home-code-app`. If you move the project to `~/work/app`, add the old
and new keys to `brain/config/renames.json`:

```json
{"home-code-app": "home-work-app"}
```

Every PC then merges the old folder into the new one (`MEMORY.md` keeps both sides' lines).
