---
description: Audit Claude quota utilization and token accounting from ~/.claude data since the last reset.
disable-model-invocation: true
---

Reproducible re-run of the weekly token/quota accounting audit. Complements
`usage-audit.md` (rules and mechanisms via `funes`) — this one is raw accounting,
no `funes` dependency.

1. Read `~/.claude.json` for the current quota limits, utilization, and reset
   timestamp.
2. Parse deduplicated assistant turns and subagent JSONL records in
   `~/.claude/projects` since the last reset timestamp from step 1. Deduplicate
   streaming snapshots and intermediate tool-event chunks — count each turn once.
3. Report:
   - Current quota utilization and remaining runway against the reset date.
   - Token breakdown: output tokens (including thinking tokens as a sub-count),
     uncached input tokens, cache read tokens, and cache creation tokens. Report
     cache read volume separately from output tokens — it dominates total
     processed volume and inflates the headline figure if merged in.
   - Breakdown by model, by repository, and by main session vs. subagent.
   - Top sessions by peak context size and by turn count, to surface context
     ballooning.
4. Recommendations go in a separate, clearly-labeled section, since they depend
   on judgment this audit doesn't automate — do not fold them into the numbers.
