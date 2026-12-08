# Security

## What claude-hivemind protects against, and what it does not

claude-hivemind copies your Claude Code conversations, memories and skills to a Git repository that you own. Treat
that repository like the `~/.claude` folder itself: **anyone who can read it can read every conversation you synced**,
including anything you pasted into Claude (passwords, API keys, customer data, internal code).

What the tool does about it:

- **Private repositories only.** New repositories are created private. The setup refuses a public repository, and
  every PC checks once a day, anonymously, whether the repository became visible to the public. If it did, nothing
  more is sent until it is private again, and Claude tells you at the start of every session.
- **No credentials stored.** Git uses the authentication you already have (GitHub CLI, Git Credential Manager, SSH).
  The privacy check sends no token. URLs saved to disk have embedded credentials removed.
- **No server, no telemetry.** The only network traffic is to your own repository, the anonymous privacy check, and
  the GitHub release API when you ask for an update.
- **Verified updates.** The installers and the in-app updater only apply a release package whose SHA-256 matches the
  digest GitHub publishes for it, and refuse packages with paths that escape the install folder.
- **Data from the repository is not trusted blindly.** Paths and project keys that come from the repository are
  validated before they become local paths (no `..`, no absolute paths, only the folders being synced). Plugin names
  and marketplace repositories must match strict formats before they reach `claude plugin install`, which is run as an
  argument list, never through a shell.
- **Hooks never hang.** Git runs without terminal prompts or credential pop-ups inside hooks.

What it does **not** do:

- It does not encrypt the repository. Its safety depends on the repository staying private and on the security of
  your GitHub or GitLab account. Use two-factor authentication.
- It does not remove secrets from conversations. If a secret ended up in a conversation, rotate it.
- Anyone with write access to your brain repository can change what your PCs receive, including skills that Claude
  will load. Do not give other people write access to it.

## Reporting a vulnerability

Please open a [private security advisory](https://github.com/mop4r/claude-hivemind/security/advisories/new) on GitHub
instead of a public issue. Include the version (`hivemind.py --status`), your system, and the steps to reproduce.
