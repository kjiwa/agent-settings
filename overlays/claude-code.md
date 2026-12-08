# Claude Code specifics

## Execution handoff
When executing an approved plan:
- Flush exploration context via plan-accept context clearing or `/clear` before starting implementation.
- Delegate mechanical execution of an approved plan file to the `executor` subagent (`~/.claude/agents/executor.md`) using `Agent(subagent_type="executor", ...)`. Make one call per phase, in order: a group of steps that share files and end at a verification command. Pass the plan path and the step numbers. Never hand one call a whole multi-phase plan.
- Judge any renderings or screenshots the executor returns, then run the `code-review` skill at `medium` on the branch diff before `gh pr create`.
- When a plan outlasts one sitting, tick Progress at the phase boundary and recommend `/clear` and resuming from Progress.

## Sandbox
- Set `dangerouslyDisableSandbox` only on a call whose every command needs it. Run an excluded command (`gh`, `git push`/`fetch`/`pull`, `terraform`, `aws`) as its own unpiped call without the flag and without `git -C`: `sandbox.excludedCommands` exempts a call only when every command in it matches. Pass `aws` `--profile` and `--region` instead of exporting them.

## Subagent discipline
- Use `Agent(subagent_type="Explore", ...)` for wide codebase searches, dependency audits, or cross-file pattern discovery.
- Do not spawn subagents when grep via Bash or a single `Read` answers the query.
