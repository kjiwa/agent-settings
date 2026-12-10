# agent-settings

An opinionated setup for coding agents (Claude Code, Cline, Antigravity): a shared working
agreement, per-harness overlays, skills, hooks and settings, kept out of every project repo so
no project carries a tool-specific file it doesn't need.

The opinions are the point: plan mode and the sandbox by default, a pinned model choice, and
rules about how code gets written and verified. It runs unmodified; changing an opinion means
forking. It comes with no support promise.

`install.sh` changes your home directory:
- symlinks rules, agents, hooks, commands and skills under `~/.claude`, `~/.cline`, `~/.agents`
  and `~/.gemini`, moving a file or directory already there to `.bak`;
- merges its settings into `~/.claude/settings.json`, overwriting values you set for the same keys;
- registers funes and pentimento for Antigravity, each when it and Antigravity are installed;
- clones the config and plans repositories you name under Configuration.

The installed hooks then pull this checkout's `origin/main` and run its `install.sh` at session
start, so whoever can push to `origin` runs code on your machine. Clone a fork to control that.

## How it fits together
```mermaid
flowchart LR
  subgraph remotes["Git remotes"]
    origin["this repository<br/>or your fork"]
    config["config repository<br/>(optional)"]
    plans["plans repository<br/>(optional, private)"]
  end
  subgraph machine["Your machine"]
    checkout["checkout"]
    homes["~/.claude  ~/.cline<br/>~/.agents  ~/.gemini"]
    table["config table"]
    plandir["~/.claude/plans"]
  end
  origin -->|"sync-settings.sh<br/>fast-forwards, installs"| checkout
  checkout -->|"install.sh<br/>links, merges settings"| homes
  config -->|"install.sh clones,<br/>sync-settings.sh updates"| table
  table -.->|"names the remote"| plandir
  plans <-->|"sync-plans.sh<br/>plans and memory"| plandir
```
The sync scripts run from the installed hooks; `docs/USAGE.md` covers when each runs and skips.

## What's here
Grouped by the five subsystems of a coding-agent harness: everything outside the model
weights that decides how much of its capability is realized.

### Instructions
- `core/working-agreement.md` — model- and harness-agnostic rules: code quality,
  comments, judgment, verification, credentials, subagent discipline.
- `overlays/{claude-code,cline,antigravity}.md` — per-harness deltas: what that
  specific model or harness doesn't already do natively and needs told. Thin by
  design — an empty-looking overlay means the harness needs nothing beyond core, not
  that it was skipped.
- `build/{CLAUDE,AGENTS,GEMINI}.md` — core plus one overlay each, committed and regenerated
  by `install.sh` through `bin/build-rules.sh`.
- `skills/` — `terraform`, `posix-shell`, `prior-plans`, `web-ui`: on-demand domain depth across harnesses.
  `prior-plans` comes from [`pentimento`](https://github.com/kjiwa/pentimento)'s `integrations/claude`.
  `web-ui` carries `scripts/verify.mjs` (renders a page at four widths in light and dark, runs the
  overflow, tap-target, and axe checks in `checks.mjs`) and `scripts/contrast.mjs` (WCAG ratio of two colors).
  `dd-checklist`, `dd-meeting-prep`, `ic-memo`, `tech-due-diligence`, and `frontend-design`
  are vendored third-party skills (pinned commit and licence in each directory), manual-only
  via `/name` in Claude Code (`disable-model-invocation`; other harnesses may ignore it);
  remove one by deleting its directory.
- `docs/DERIVATION.md` — procedure for re-deriving the overlays from real transcripts
  as models change.

### Tools
- `dot-claude/settings.json` — model, permission mode, sandbox config, and hook wiring.
- `dot-claude/hooks/` — the hook scripts, listed below (`guard-github.sh`), under State
  (`check-plan.sh`), and under Feedback (`check-links.sh`, `check-funes.sh`,
  `check-sync.sh`, `check-audit.sh`, `log-quota.sh`), plus `session-end.sh` (backfill, then
  sync, on `SessionEnd`) and `pin-model.sh` (puts the saved `model` back after a model pick, on `PostModelSwitch` and
  `ConfigChange`). Each hook runs any Python, awk or jq program from a `.py`, `.awk` or `.jq`
  file beside it.
- `dot-claude/hooks/guard-github.sh` — `PreToolUse` hook on Bash for people who manage GitHub
  repository settings in one repository (`github-settings-repo`, under Configuration). It denies
  `gh` writes to settings and access grants from any other project, so that session checks there
  first. Without the key it does nothing.
- `dot-claude/agents/` — `executor`, `investigator`, `reviewer`, `Explore`.
- `dot-claude/commands/` — `/plans`, from [`pentimento`](https://github.com/kjiwa/pentimento)'s
  `integrations/claude`, shells out to it for plan status, intent, and lineage; `/usage-audit` is the monthly workflow for
  re-deriving instructions from recent transcripts via funes; `/quota-audit` is the raw
  accounting re-run of the weekly quota and token audit from `~/.claude` data, no funes
  dependency.
- `dot-cline/global-settings.json` — Cline's non-secret global settings.
- `docs/CAPABILITIES.md` — Claude Code mechanisms in use, declined, or not yet evaluated.

### Environment
- `install.sh` — idempotent. Before writing anything it exits 1 if `git`, `jq`, `python3` or `ssh`
  is missing (on Linux also `bwrap` or `socat`), and warns about a missing `pentimento`, `funes`,
  `uv` or `npx`, a missing global git identity, and a `claude` version that differs from the
  `package.json` pin. Builds `build/` from the `harnesses` table (overlay to output),
  symlinks every destination listed in `links` (rules files, `dot-claude/{agents,hooks,commands}`,
  `skills/`, and `dot-cline/global-settings.json`), merges `dot-claude/settings.json` into
  `~/.claude/settings.json` (repo values win on conflict, and an array the repo sets replaces
  the machine's; machine-only keys are kept, deleted keys must be removed by hand;
  `check-links.sh` warns when the repo file changes),
  registers funes and pentimento for Antigravity, and clones the config and plans repositories
  (see Configuration). Add a harness or change a destination by editing `harnesses` and `links`.
- `bin/lib/` — shared POSIX shell helpers sourced by `install.sh`, `bin/check.sh`, and hooks in
  `dot-claude/hooks/`.
- `package.json`, `requirements.txt` — pin the Claude Code and Cline binaries, Playwright and axe
  for `skills/web-ui/scripts/verify.mjs`, and the Python tools that `bin/check.sh` and CI run.
- `.python-version`, `ruff.toml` — the Python version CI installs and the `ruff check bin dot-claude/hooks` settings.
- `.github/dependabot.yml` — monthly grouped updates for Actions, npm, and pip.
- `LICENSE` — MIT. Vendored skills keep the licence in their own directory.

### State
- Plan files are the cross-session record, read through `pentimento`. In Claude Code, the `check-plan.sh`
  `PostToolUse` hook checks each plan as it is written and the `session-end.sh` `SessionEnd`
  hook runs `pentimento backfill` to fill missing frontmatter fields, then the plans sync; in Antigravity, `install.sh` registers `pentimento hook` as a
  `PostToolUse` hook and `bin/antigravity-stop-plan.sh` (with `bin/antigravity_stop_fields.py` and `bin/antigravity_stop_nudge.py`) as a `Stop` hook in `~/.gemini/config/hooks.json`. See `core/working-agreement.md`
  for field ownership.
- `~/.claude/plans` is a checkout of your plans repository. `dot-claude/hooks/sync-plans.sh` archives
  Antigravity plans into it, commits, pulls, and pushes from both harnesses' hooks, and syncs
  Claude Code memory through it. `docs/USAGE.md` "Plan and memory sync" covers triggers, the
  log, and conflicts.
- `dot-claude/hooks/sync-settings.sh` — `SessionStart` hook that fast-forwards the config checkout
  and this checkout to `origin/main`, then runs this one's `install.sh`. It manages `AGENT_SETTINGS_DIR` (default: the checkout
  holding the hook), logs each checkout's outcome to `~/.claude/settings-sync.log`, records the
  installed commit in `~/.claude/.agent-settings-installed`, and takes `sync-settings.lock` in
  the checkout's git directory. `docs/USAGE.md` "Settings sync" covers when it skips and what
  counts as an error.
- Recall is `funes`: the `funes@huggingface` plugin, installed by `funes add claude`, indexes
  each turn and publishes at session start and end. `docs/FUNES.md` covers what runs
  automatically, token costs, new-machine setup, troubleshooting, and the keep-or-remove
  criterion.
- `~/.claude/funes-status.txt` — the last `funes status` output, kept by `check-funes.sh` (under
  Feedback).
- `bin/cline_to_parquet.py` — converts Cline session JSON transcripts into funes parquet trace format
  for cross-harness recall and derivation.

### Feedback
- `bin/check.sh` — runs every repository validation and harness test; its header lists prerequisites.
  `bin/check/` holds the Python validators and unit tests it calls, and `bin/check/fixtures/web-ui/`
  the clean and defective pages that test `verify.mjs`.
- `bin/harness/` — runs the real Claude Code and Cline binaries against a local mock API
  and asserts on the request body that the working agreement, skills, agents, commands,
  and hook output actually loaded. Antigravity has no headless entry point and is checked
  structurally.
- `.github/workflows/check.yml` — runs `install.sh` and `bin/check.sh` on pull requests, direct
  pushes to main, and monthly, along with the shared `privacy` scan of the tree and history.
- `.github/workflows/dependabot.yml` — enables auto-merge on Dependabot patch and minor updates.
- `dot-claude/hooks/check-links.sh` — `SessionStart` hook that warns if the symlinks go bad.
- `dot-claude/hooks/check-funes.sh` — `SessionStart` hook that relays `funes status` warnings: a
  stale integration, a newer release, an unreachable or unauthorized remote, pending rows holding
  secrets. It warns from the status as of the previous session start and refreshes it in the
  background.
- `dot-claude/hooks/check-sync.sh` — `SessionStart` hook that warns when the last plans, config,
  or settings sync failed.
- `dot-claude/hooks/check-audit.sh` — `SessionStart` hook that warns when a model used in the last
  day is not listed in `audited-models`.
- `audited-models` — the model IDs the instructions have had a prompt audit for, one per line.
- `bin/helpfmt.py` — argparse formatter that re-flows `--help` text to the terminal width.
- `bin/usagelib/` — the report's pricing, ledger, rendering, paging, scan-cache, and source
  modules.
- `bin/usage-report.py` — weekly Claude Code and Antigravity usage ledgers: sessions, plans,
  tokens, and cost, plus Claude's lockouts and quota; this-week-vs-normal change tables and the
  costliest sessions of a chosen week. `--help` explains how to read it.
  `dot-claude/hooks/log-quota.sh`, the quota-logging hook, appends the quota readings.
- `docs/USAGE.md` — operator manual: model and effort selection, prompt structuring for quota efficiency,
  session resumption, and local tooling.

## What's deliberately not here
Anything machine-local, secret, or that could contain account-specific detail:
session transcripts, per-project memory (synced through your plans repository),
shell snapshots, file-history, IDE state,
`~/.cline/data/settings/providers.json` (holds a live API key) and `secrets.json`, and
everything under `~/.cline/data/sessions/` and `db/`. Those stay where they are and
are never committed to this repo.

`~/.cline/data/globalState.json` is excluded on purpose, not by oversight. Every VS
Code window holds its own in-memory snapshot of that file from when it opened and
rewrites it wholesale on any settings change — there is no re-read or merge, so two
windows open at once will silently discard each other's changes. Symlinking it into
this repo wouldn't fix that; the race happens upstream of the file. Change Cline
settings in one window, then reload the others (**Developer: Reload Window**) rather
than editing multiple windows and expecting the values to merge. Cline's `next`-core
provider settings (`providers.json`, model/effort/provider) are a separate,
non-symlinked store that doesn't have this problem — prefer it as the source of truth
once a given setting has migrated there.

Cline's Background Edit and Terminal Execution Mode toggles have no file-backed
representation anywhere — not in `~/.cline/data`, not as a `cline.*` key in VS Code's
`settings.json`, not in its `state.vscdb`. Set them by hand after install:
**Settings → Background Edit → on**, **Settings → Terminal Execution Mode → Background
Exec**, and disable error/usage reporting in the same panel.

Terraform-apply approval gates and credential-profile names are per-task, not global,
and belong in the task prompt, not in `overlays/cline.md`.

Per-machine keys go in `~/.claude/settings.json` under keys `dot-claude/settings.json` does not
set; the `install.sh` merge keeps them (see Environment).

## Configuration
Values that differ per owner live in one table,
`${XDG_CONFIG_HOME:-$HOME/.config}/agent-settings/config`: a key and a value per row, with blank
and `#` lines skipped.

```
plans-remote git@github.com:<owner>/<plans-repo>.git
github-settings-repo <owner>/<repo>
```

- `plans-remote` — the Git repository, private and holding at least one commit, that
  `install.sh` clones into `~/.claude/plans` when that is absent or empty.
  `AGENT_PLANS_REMOTE` overrides it. Unset, plans stay on the machine.
- `github-settings-repo` — the repository `guard-github.sh` protects (see Tools). While the
  table cannot be read, the hook denies those writes in every project and names the file.

Create the file by hand, or keep it in a repository of your own and set
`AGENT_SETTINGS_CONFIG_REMOTE` to its remote when running `install.sh`, which clones it into the
table's directory when that is absent or empty. That repository's branch is `main`;
`sync-settings.sh` keeps the clone current.

## Install
On a new machine, in order:
1. Install the tools `install.sh` requires (listed under Environment) with the OS package
   manager. On Linux that includes `sudo apt-get install bubblewrap socat` (or the dnf
   equivalent), plus the AppArmor step on Ubuntu 24.04+ (`code.claude.com/docs/en/sandboxing`).
2. For SSH remotes, set up access that works without a prompt. The config and plans clones are
   skipped otherwise.
3. Install the Claude CLI: `curl -fsSL https://claude.ai/install.sh | bash`. A native install
   updates itself in the background; `claude update` updates by hand, and `claude doctor`
   shows an `Auto-updates` line.
4. Install `uv`, then `pentimento`: `uv tool install pentimento`.
5. Clone this repository or your fork and run the installer, with the config table written or
   `AGENT_SETTINGS_CONFIG_REMOTE` set (see Configuration):
   ```sh
   git clone <this repo> <clone dir>
   <clone dir>/install.sh
   ```
   Re-run any time to rebuild and re-point the links; it's idempotent. Later changes reach each
   machine through `sync-settings.sh`.
6. Set up funes with the steps in `docs/FUNES.md` "How do I set up a new machine?", then re-run
   `install.sh`: it registers funes for Antigravity only once funes is installed.
