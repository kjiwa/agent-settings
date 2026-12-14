---
description: Audit Claude quota utilization and token accounting from ~/.claude data since the last reset.
disable-model-invocation: true
---

Reproducible re-run of the weekly token/quota accounting audit. Complements
`usage-audit.md` (rules and mechanisms via `funes`) — this one is raw accounting,
no `funes` dependency.

1. Run `bin/usage-report.py --harness claude --weeks 2 --no-pager`. Its ledger,
   change tables and costliest sessions are the accounting: quota%, output and
   cache-read volume, usd by model, cold and re-read shares. `--help` defines
   every column. Do not recompute them.
2. Add what the report lacks, from the deduplicated assistant turns in
   `~/.claude/projects` for the current window, which began one week before
   `seven_day.resets_at` in `~/.claude.json` (that field is the next reset):
   - Usage by repository, from each session's working directory.
   - Top sessions by peak context size, to surface context ballooning.
3. Report the runway: current quota utilization against the reset date, from
   `~/.claude.json`.
4. Recommendations go in a separate, clearly-labeled section, since they depend
   on judgment this audit doesn't automate — do not fold them into the numbers.
