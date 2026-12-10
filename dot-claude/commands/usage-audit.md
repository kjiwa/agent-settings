---
description: Audit both rules (core/working-agreement.md and overlays/*.md, via funes recall) and mechanisms (docs/CAPABILITIES.md, via the changelog) from recent sessions.
disable-model-invocation: true
---

Run the DERIVATION.md re-derivation workflow (see `docs/DERIVATION.md`) against funes
instead of reading raw transcripts. Manual monthly cadence — this is a judgment
review, not something to automate further.

1. Ensure `trufflehog` is installed, then refresh the Cline bridge, both per
   `docs/FUNES.md`. Then `funes index --harness claude --yes` to drain the Claude Code backfill.
   Plan mode blocks the writes, so skip the refresh there; the `funes status` pending count
   decides whether the audit can proceed.
2. `funes sessions --since <date of the last audit>` to enumerate the window. Ask the
   user for the date if it isn't already known from the last run.
3. `funes recall` once per failure pattern: rework, ignored rules, redundant
   exploration, corrections walked back mid-session. Then `funes sketch <id>` only the
   sessions those hits cite, capped at about 20 — the distinctive-passage digest, not the
   raw transcript. This keeps the audit inside the context budget; do not sketch every
   session in the window or fall back to reading whole session files. Cross-check against
   `bin/usage-report.py`'s costliest-sessions table for the last full week (`--top N` lists
   more rows): a session that is both costly and cited by a failure-pattern recall hit
   is the strongest audit signal.
4. Transcripts show failures; plans show preferences that sessions satisfied. Run
   `pentimento list --since 12w --format json`, group the titles by topic, and treat a
   topic that recurs in 3 or more projects as a candidate domain. Read a few of its plans
   with `pentimento show <id> --full --no-pager` for the preferences and defects they
   repeat, and check each against the skills and `core/working-agreement.md`.
5. Count real funes MCP calls in the window (grep overcounts: deferred-tool listings
   repeat tool names):
   ```sh
   find ~/.claude/projects -name '*.jsonl' -newermt <since> -exec jq -r 'select(.type=="assistant") | .message.content[]? | select(.type=="tool_use") | .name' {} + | grep -c '^mcp__funes__'
   ```
   Propose keep or remove per the "Should I keep it?" section of `docs/FUNES.md`.
   Also measure whether the shell and sandbox settings held. Shell errors by class
   (top-level sessions, zsh prefix):
   ```sh
   find ~/.claude/projects -name '*.jsonl' -newermt <since> ! -path '*/subagents/*' -exec grep -ho '(eval):[0-9]*: [=a-z ]*' {} + | sed 's/^(eval):[0-9]*: //' | sort | uniq -c | sort -rn | head
   ```
   Unsandboxed Bash share:
   ```sh
   find ~/.claude/projects -name '*.jsonl' -newermt <since> -exec jq -r 'select(.type=="assistant") | .message.content[]? | select(.type=="tool_use" and .name=="Bash") | .input.dangerouslyDisableSandbox == true' {} + | sort | uniq -c
   ```
6. Ask the user to run `/doctor prompt-audit`, which catches stale facts and
   conflicting instructions, and fold its findings into step 7.

7. Propose edits to `core/working-agreement.md`, `overlays/*.md`, and `skills/*/SKILL.md`
   using the routing rules in `docs/DERIVATION.md`. Cite the session and passage, or the
   plan id, each proposed edit comes from. For each rule removed or rewritten since the
   last audit, check whether `funes recall` shows the failure it guarded against, and
   compare cost per week before and after the change with `bin/usage-report.py`.

8. Follow the "Re-deriving the capability set" procedure in `docs/DERIVATION.md` and
   propose status changes, citing the changelog version for each, as step 7 cites
   session passages.

9. Security: `funes recall` for `dangerouslyDisableSandbox` retries and auto-mode
   denials from the window. Propose `sandbox` network, `excludedCommands` or
   `credentials` edits where a pattern recurs, and review `/permissions` for drift
   from `dot-claude/settings.json`.

Output concrete diffs to core/working-agreement.md, the overlay files, the skills,
docs/CAPABILITIES.md, and `dot-claude/settings.json`, not a narrative summary. Do not
apply the edits without confirmation.
