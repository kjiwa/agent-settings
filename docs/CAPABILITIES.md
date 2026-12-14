# Capabilities

Seeded against `https://raw.githubusercontent.com/anthropics/claude-code/main/CHANGELOG.md`
at version **2.1.329**. Update per `docs/DERIVATION.md`'s "Re-deriving the capability set".

| Mechanism | Status | Note |
|---|---|---|
| `CLAUDE.md` / `GEMINI.md` rules files | in use | Built by `install.sh` from `core/working-agreement.md` + per-harness overlay. |
| Settings overlays (`overlays/*.md`) | in use | Per-harness deltas on top of core. |
| Subagents (`executor`, `investigator`, `reviewer`, `Explore`) | in use | `dot-claude/agents/*.md`. |
| Slash commands | in use | `dot-claude/commands/plans.md`, `quota-audit.md`, `usage-audit.md`. |
| Session hooks | in use | Claude Code: `check-links.sh`, `check-funes.sh`, `check-sync.sh`, `check-audit.sh`, `sync-plans.sh`, and `sync-settings.sh` on `SessionStart`; `guard-github.sh` on `PreToolUse`; `check-plan.sh` on `PostToolUse`; `log-quota.sh` on `Stop`, `StopFailure`, and `SessionEnd`; `session-end.sh` (`pentimento backfill`, then `sync-plans.sh`) on `SessionEnd`; `pin-model.sh` on `PostModelSwitch` (2.1.251) and on `ConfigChange` for `user_settings`. Antigravity: `pentimento hook` on `PostToolUse` and `bin/antigravity-stop-plan.sh` on `Stop` in `~/.gemini/config/hooks.json` (installed by `install.sh`). funes' own hooks come from its plugin. |
| `code-review` skill | in use | Pre-PR review of the branch diff, run by the main agent (`overlays/claude-code.md`). |
| `PreToolUse` gate on `gh pr create` | declined | A review marker would be written by the agent the gate polices. |
| Auto mode | in use | Entered per session from the `plan` default mode; `permissions.ask` rules (e.g. a prod `pipeline-deploy.sh`) force an operator checkpoint the classifier would otherwise deny or approve on its own. |
| Sandbox (`permissions`, Bash sandboxing) | in use | Configured in `dot-claude/settings.json`; fails closed (`failIfUnavailable`), shares `/tmp/claude` caches across sessions, excludes single-call `gh`/git-remote/`terraform`/`aws` commands, and allows localhost binding for Playwright. |
| `modelSettings` effort tiers | in use | Per-model `effortLevel` defaults in `dot-claude/settings.json`, keyed by canonical model name; re-key on each model release (Sonnet 5.5, 2.1.284). |
| `env.ANTHROPIC_MODEL` | in use | `opusplan` in `dot-claude/settings.json`; outranks the `model` key that `/model` saves, and `--model` outranks it (2.1.337). `pin-model.sh` restores that key, which the VS Code model chip follows. |
| `cleanupPeriodDays` | in use | `3650` in `dot-claude/settings.json`; see `docs/USAGE.md` "Measuring usage". |
| Skills (`skills/`) | in use | See `skills/` — verified loading in Claude Code (`bin/harness/`). `~/.gemini/GEMINI.md` is verified loading in Antigravity; `~/.gemini/antigravity/skills` is unverified pending one manual check in the Antigravity IDE. claude.ai skill sync is declined (`syncClaudeAiSkills: false`). |
| Plugins | in use (funes only) | `funes@huggingface`, installed by `funes add claude`; it records itself in `~/.claude/settings.json`, which `install.sh` merges rather than links, so the repo never carries it. `syncClaudeAiPlugins: false` (2.1.275) blocks claude.ai-enabled plugins. |
| `maxEffortLevel` | in use | 2.1.267. Per-model Sonnet 5.5 cap; the only way to split `opusplan` effort between Opus plan turns and Sonnet turns. |
| Subagent `omitClaudeMd` | in use | 2.1.271. `Explore` only; `executor`, `investigator` and `reviewer` depend on the working agreement. |
| MCP servers | in use | funes, registered at user scope by `funes add claude` and for Antigravity by `install.sh`; see `docs/FUNES.md`. |
| Output styles | not evaluated | `/config` → Output style, including the built-in "Concise" style. |
| Scheduled tasks / `/schedule` routines | not evaluated | Recurring or one-shot prompts fired without an active session. |
| `/loop` | not evaluated | Self-paced autonomous wake-up loop. |
| Background tasks | in use | Background Bash and reviewer subagents; stopped at their `timeout`, default 30 min (2.1.285). |
| Idle compaction | in use | 2.1.299, default on. Compacts a 200K+ idle conversation before the cache expires; `idleCompaction: false` disables it. |
| `/auto-mode-setup` | not evaluated | 2.1.304. Teaches the classifier the environment from recent sessions; what it writes is unverified. |
| Hook `onFailure: "block"` | declined | 2.1.295. `SessionStart` / `PostToolUse` / `SessionEnd` hooks are advisory or telemetry and must not stall sessions; `guard-github.sh` (`PreToolUse`) already emits explicit `deny` decisions, including for guarded writes when the config table cannot be read. |
| Skill `paths` frontmatter | declined | Probed at 2.1.337: a skill with `paths` is unlisted until a matching file is read or written, and a match lists it without loading its body. The skills are needed while planning, before any file matches. |
| Agent tool `effort` parameter | declined | 2.1.292. Subagent frontmatter already pins effort per agent. |
| Subagent `autoCompactWindow` | not evaluated | 2.1.296. Executor phases can reach 300+ turns. |
| `claude_code.safety_event` OTel | declined | 2.1.307. No collector; funes recall covers the audit. |
| Worktree isolation | not evaluated | Per-session git worktree, used by background/cloud sessions. |
| `CLAUDE_CODE_SHELL` | in use | `/bin/bash` in `dot-claude/settings.json` `env` (2.0.65): bash semantics for the Bash tool. zsh NOMATCH broke unquoted globs in half of sessions; 2.1.328 fixed only the `=` expansion. |
| `permissions.blockWritesOutsideWorkingDirectories` | declined | 2.1.314. Probed on 2.1.328: blocks writes to `~/.claude/plans`, which the plan and memory workflow needs. |
| `sandbox.autoAllowBashIfSandboxed` | not evaluated | 2.1.325 changed the managed-settings default. |
| `CLAUDE_CODE_SUBAGENT_EFFORT` | declined | 2.1.316. Agent frontmatter pins effort per agent. |
| `permissions.denyInsteadOfPrompting` | declined | 2.1.319. `ask` rules are the operator checkpoint. |
| `attributionProject` | declined | 2.1.327. No billing groups. |
| Code Mode | not evaluated | 2.1.323. Experimental opt-in; Claude writes JavaScript to call its tools. |

Recording `declined` with a reason is a successful outcome; the purpose of this file
is to make the decision explicit, not to drive adoption.
