# Operator guide: model selection, quota efficiency, and prompting

Guidance for driving coding agents (Claude Code, Antigravity) to maximize output
quality while extending usage quota.

## Model selection and effort levels

Reasoning effort dictates hidden thinking token volume. Thinking tokens are billed at
output rates and consume significant quota. Scale effort to problem uncertainty, not
task phase.

| Task profile | Model | Mode | Effort | Rationale |
|---|---|---|---|---|
| Unknown root cause, cross-system tradeoff, new architecture | Opus | Plan | `high` or `xhigh` | Unlocks deep frontier reasoning to explore invariants and edge cases. |
| Hard, ambiguous work orchestrated end to end | Fable (`claude --model fable`, per session) | Any | `high` | Twice Opus 5.5 for input, output, and cache writes (reads match) and may bill to usage credits. `executor`, `Explore`, and `reviewer` stay on Sonnet via frontmatter; agents without a `model:` pin run on Fable. |
| Known pattern applied to a new instance, standard refactoring | Opus or Sonnet | Plan | `medium` | Architecture is established; validates consistency without burning quota. |
| Executing an approved, concrete plan file | Sonnet (`executor`) | Act | `medium` or `low` | Plan is already vetted. Deterministic execution requires precision, not exploration. |
| Named, mechanical, single-file bug fix or edit | Sonnet | Act | `low` | Bypasses planning overhead; implements directly. |
| Wide read-only codebase search | Sonnet (`Explore`) | Any | `medium` | Search needs breadth, not deep reasoning; keeps raw reads out of the main context. |
| Forensic investigation, IAM/CloudTrail anomalies | Opus (`investigator`) | Any | `high` | Requires rigorous hypothesis evaluation against live metrics. |
| Public-release code review, convention audit | Sonnet (`reviewer`) | Any | `medium` | Thorough inspection without recursive subagent cost. |

Claude Code settings (`dot-claude/settings.json`) pin new sessions to `opusplan` through
`env.ANTHROPIC_MODEL`: a `/model` pick lasts only for its session, and `--model` overrides
per session. A pick also saves `model` to `~/.claude/settings.json`, which the VS Code model
chip reads; `dot-claude/hooks/pin-model.sh` puts the repository's value back on
`PostModelSwitch` and `ConfigChange`, and the session that picked keeps its model.
The settings persist per-model defaults via `modelSettings`. Under `opusplan`,
`claude-sonnet-5-5` sets effort for a session that starts in plan mode, Opus included, and
the VS Code effort picker saves there too; `claude-opus-5-5` only applies when a session
switches into plan mode partway through.
The `claude-sonnet-5-5` `maxEffortLevel: medium` cap clamps each request by the model that
runs, so Sonnet turns stay at `medium` while Opus plan turns keep `high`. In plan mode,
subagents run on their own `model:` (observed with Claude Code 2.1.335: `Explore` ran on
`claude-sonnet-5-5`).
The `claude-fable-5-2` key pins `high`, since Fable 5.2 defaults to `medium` and ignores the
top-level `effortLevel` in user settings. Fable 5.2 requires Claude Code
2.1.321; the key does not cover other Fable versions.

## Prompt phrasing and lifecycle authorization

Turn round-trips re-send the cumulative context window. A task that pauses for confirmation
at every intermediate step costs significantly more tokens than an autonomous run.

### Front-loaded authorization
Authorize the complete lifecycle in the opening message for execution tasks:
> "Execute the plan to completion: implement changes, verify with `<test_command>`, commit,
> and push. Stop and prompt only if destructive actions, unverified breaking changes, or
> scope alterations arise."

### Exploration fences
Prevent agents from mutating files during open investigations:
> "Root-cause `<issue>` using read-only inspection. Do not modify files or run mutating
> commands. Output findings and a concrete plan naming files touched and verification
> commands."

### Scoped execution from a reference
Avoid vague prompts that invite exploratory searching:
> "Apply the convention in `<path/to/reference>` to `<path/to/target>`. Run `<command>`
> to verify. Do not generate documentation."

### Web UI work
`web-ui` loads on its own for HTML and CSS work. Type `/frontend-design` as well only for
a new surface with no design language yet or a deliberate redesign; on a consistency pass
it pushes against matching existing surfaces.

## Context hygiene and session lifecycle

### Plan mode and context clearing
Flush exploration history before implementation (`/clear` or accept-clearing), then point
the agent directly at the approved plan file (see `core/working-agreement.md`).

### Lean plan files and `Progress` sections
See `core/working-agreement.md` for what a plan file must contain and how `Progress` is
kept. To resume after a quota limit, network interruption, or long gap: do not send a
bare "Continue". Point directly to the plan file:
> "Resume implementation from `<path/to/plan.md>`. Read the Progress section and continue
> from the first unfinished milestone."

### Plan status, intent, and lineage
Plan files accumulate under `~/.claude/plans` with no status, no starring, and no record
of which plan supersedes which. [`pentimento`](https://github.com/kjiwa/pentimento) reads
that directory, derives a small frontmatter block per plan (`status`, `intent`, `parent`,
`project`, `created`), and renders it as a filterable list or a lineage tree via `/plans`
or the `pentimento` CLI directly. A `SessionEnd` hook runs `pentimento backfill`, logging
its output, so every plan's missing frontmatter fields get filled in, without overwriting
an operator's values. See `core/working-agreement.md` for who authors which field and the
allowed vocabularies.

A `PostToolUse` hook, `dot-claude/hooks/check-plan.sh`, runs on every plan write or
edit: `pentimento hook` writes missing frontmatter synchronously, then `pentimento check`
findings exit 2 so they reach the agent. The same hook flags a `- [x]` line under
`## Progress` in the text just written that cites no evidence: a commit hash, a `#number`,
a backticked command, or `observed:`. An edit checks only the lines it writes, a full
rewrite checks every tick, and plans without `## Progress` are not checked. In Antigravity,
`pentimento hook` runs on `PostToolUse` and `bin/antigravity-stop-plan.sh` runs
`pentimento backfill --quiet --only` on `Stop` with a one-time parent-update nudge.

### Plan and memory sync
`~/.claude/plans` is a checkout of the repository named by `plans-remote` (README
"Configuration"); keep it private. With none configured and no checkout, the sync logs that it
skipped and does nothing. `dot-claude/hooks/sync-plans.sh` archives Antigravity plans into
`antigravity/<conversation-uuid>/` (`pentimento archive`, which deletes nothing), commits every change, pulls with rebase, and pushes. It runs after the
backfill on Claude Code's `SessionEnd`, in the background on `SessionStart`, and in
Antigravity, which has no session end, at each idle stop of a conversation that has a plan.

Each run logs its outcome to `~/.claude/plans-sync.log`, and a failed one is marked `error:`.
When the last outcome from either harness is an error, `dot-claude/hooks/check-sync.sh`
warns at the next Claude Code session start. After a failed pull or push, local
commits wait for the next run. A conflict between machines fails every run until you run
`git pull --rebase` in the plans directory and resolve it; the script commits nothing while a
rebase, merge, or cherry-pick is unfinished. One run at a time holds the lock; a lock whose
holder is dead or that is over 30 minutes old is taken over, and git's SSH connections time out
instead of hanging.

On a new machine, `install.sh` clones the repository, restoring Claude Code plans in place.
pentimento reads archived Antigravity plans from the checkout, so nothing is copied back into
Antigravity's `brain/` directory.

The sync runs outside Claude Code's sandbox and copies into memory that later sessions load,
so `sandbox.filesystem.denyWrite` keeps sandboxed commands out of the checkout's `.git` and
`memory/`.

#### Claude Code memory
The same run copies auto memory between `~/.claude/projects/<project>/memory/` and
`memory/<key>/` in the checkout, where `<key>` is the project directory name without the home
prefix. Machines share a project's memory when its checkout sits at the same path under home.
Projects outside home are not synced. The local directories stay ordinary directories, because
Claude Code refuses to write memory through a symlink.

- Git merges against what the machine held after its last sync (`refs/memory/synced`).
- `MEMORY.md` keeps both sides' lines. For any other file changed on both sides, the machine
  syncing later wins and the log names the commit holding the other version.
- With no `refs/memory/synced` (a machine's first sync, or after re-cloning the checkout), the
  shared version wins and `refs/memory/overridden` keeps the local one. Files deleted
  elsewhere that are still present locally come back.
- Local memory changes only after the push is accepted.
- A file edited on one side and deleted on the other is kept. Removing a project's whole
  memory directory deletes nothing; the next sync restores it.
- A session loads `MEMORY.md` before its `SessionStart` sync finishes, so another machine's
  new entries load from a later session.

### Settings sync
`dot-claude/hooks/sync-settings.sh` keeps this repository's checkout current on every machine.
In the background on `SessionStart` it fetches `origin` and fast-forwards `main` when it is
behind. It then runs `./install.sh`, which rebuilds `build/`, removes links for rows dropped
from `links`, and re-merges `settings.json`, unless that already succeeded at the checked-out
commit (`~/.claude/.agent-settings-installed`), so a failed install is retried and a pull made
by hand is installed. The new settings apply from the next session. Set `AGENT_SETTINGS_DIR`
to manage another checkout.

The sync changes nothing unless the checkout is on `main`, has no uncommitted changes, and has
no rebase, merge, or cherry-pick in progress; it logs `note: skipped` with the reason. A machine
with local commits or a dirty checkout therefore is not updated until you commit, push, and
clean it. A checkout ahead of or diverged from `origin/main`, or a failed fetch, merge, or
install, logs `error:`. A failed fetch does not stop the install of what the checkout already
holds.

The config checkout (README "Configuration"), when it is a Git repository, is fast-forwarded
first, under the same conditions, except that one not on `main` is an error. A change there runs
no install. Failing to sync it does not stop the settings checkout, and the run exits non-zero.

Each run logs an outcome per checkout to `~/.claude/settings-sync.log`, tagged `sync-config`
or `sync-settings`, the latter after any `install.sh` output. `check-sync.sh` warns at the next
session start for each tag whose last outcome is an error. A skipped checkout is not an
outcome, so it leaves an earlier error standing; having no config checkout is one.

### Automated settings vs. operator discipline

| Concern | Automated in settings | Requires operator discipline |
|---|---|---|
| Planning first | `permissions.defaultMode: "plan"` | Reject vague plans; insist on verification commands before approving. |
| Model & effort defaults | `modelSettings` in `dot-claude/settings.json` | Override effort when the problem uncertainty departs from the default. |
| Context clearing | `showClearContextOnPlanAccept: true` | Accept the clear prompt; do not preserve bulky transcripts into act mode. |
| Quota limit pauses | `autoContinueAtUsageLimit: true` arms continuation timer | When resuming after an interruption, point to the plan file's Progress section. |
| Subagent bounds | `executor` / `investigator` / `reviewer` `tools:` allowlists exclude `Agent` | Do not dispatch subagents when a single read or grep answers the question. |
| Plan validity | `check-plan.sh` `PostToolUse` hook | Fix reported findings before continuing. |
| Verification | CI runs `bin/check.sh` | Front-load verification commands in prompts so the model self-validates. |

## Measuring usage

`bin/usage-report.py` prints a section per tool, Claude Code and Antigravity: one row per
week, oldest first, then three this-week-vs-normal change tables and the costliest sessions of
one week. Weeks follow the Claude weekly quota window. `--harness claude` or
`--harness antigravity` limits the report to one tool. `bin/usage-report.py --help` defines the
flags, the columns, and how to read them, including why `quota%` and `extra` are lower bounds.

A sandboxed run reads the report's transcript cache but cannot update it, and says so on stderr.

Claude quota readings come from `~/.claude/quota-log.jsonl`, appended by
`dot-claude/hooks/log-quota.sh` from the undocumented `cachedUsageUtilization` in
`~/.claude.json`. The hook runs on `Stop`, `StopFailure`, and `SessionEnd`, and logs each cache
refresh once. It also logs the extra-usage `spend`, which feeds the `extra` column. Weeks with no
readings show `-`, as does the plans column when `pentimento` cannot be read. The report skips
unreadable transcripts, databases, and log records, warning on stderr. Transcripts and plans back
the other Claude columns, so `cleanupPeriodDays: 3650` keeps them for a decade; the default of 30
deletes both. Antigravity
columns come from its conversation databases under `~/.gemini` and plans. Antigravity has no
retention setting and can lose conversations, so its plans are archived (see "Plan and
memory sync").

`usd` is API list-price-equivalent cost, computed from local token counts — no billing API
involved. It stands in for quota% as a finer-grained, per-turn and per-session cost signal;
`usd/%` in the change table tests whether that stand-in still tracks quota, since the report has
no way to confirm the proportionality holds.

### What a turn costs

Every Claude turn re-reads its entire prior context at 0.05x to 0.1x the input token price. A
turn whose cache has expired (or was never written) instead rewrites that context: 1.25x input
price under the 5-minute cache TTL, or 2x under the 1-hour TTL, which is 12.5x to 40x what a
warm re-read costs for the same tokens (see `PRICES` in `bin/usagelib/pricing.py`). Even so,
warm re-reads are a large share of total cost, because a session runs many turns and each one
re-reads the full context. The levers are turns per plan and context size, not idle gaps between
turns — the report shows current percentages live rather than hardcoding them, since they drift.

### Related tools

- [`ccusage`](https://github.com/ryoppippi/ccusage) (`npx ccusage@latest`) — calendar-aligned
  cost ledger and a live 5-hour block view, with `daily`, `weekly`, `monthly`, `session`,
  `blocks`, and `statusline` subcommands, `--json` output, and LiteLLM-sourced prices. Useful
  as a statusline and to cross-check `usd`.
- `claude-usage-analyzer` (`ccwhy`; Homebrew or Cargo; runs locally, no LLM calls) — cost by
  tool and project, anomaly sessions, and suggestions.
- `/insights` — a built-in HTML report analyzing up to 200 recent sessions on this machine:
  what you work on, friction points, and suggestions.

None of the three tracks plans, quota readings, or reset-aligned weeks, so `bin/usage-report.py`
stays the tool for those.

## Memory and recall tooling (`funes`)

`funes` indexes every turn (via its Claude Code plugin) and lets the model recall past sessions mid-session.
Setup, costs, and troubleshooting are in [`FUNES.md`](FUNES.md).
