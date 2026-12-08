# Re-deriving the instruction set from transcripts

Periodically, re-read a corpus of real sessions and ask two questions per model:
what does it already do natively, and what does it need told. The answer changes as
models change — a weaker or newer model needs more spelled out; a stronger one needs
less, and over-specifying it dilutes the rules that do matter.

## Where the corpora live
- Claude Code: `~/.claude/projects/`, one directory per working directory.
- Cline: `~/.cline/data/sessions/*/*.json` for metadata (model, cost, status, title),
  `*.messages.json` for the transcript. Messages carry base64-encoded screenshots
  inline — read metadata and text content, not whole files, or a handful of sessions
  will exhaust the context budget.
- Antigravity: `~/.gemini/antigravity/`.

## What the output is
Edits to `core/working-agreement.md`, to one overlay (`overlays/*.md`), or to a skill
(`skills/<domain>/`). A finding that applies to every model belongs in core; a finding
that compensates for one model's specific gaps belongs in its overlay; a preference that
recurs across projects but matters only for one kind of work belongs in that domain's
skill. When a harness already enforces something itself
(Claude Code refuses unsolicited `.md` file creation on its own, for instance), stating
it again in that harness's overlay is redundant — check the harness's own system
prompt before adding a rule to compensate for a gap it doesn't have.

## Confirming a rules file actually loads
Grepping a persisted transcript for the rule's text proves nothing — Cline's
persisted `system_prompt` is the harness's base prompt, not the injected rules, so
injected content never appears there even when it was delivered. The only reliable
check is a canary: put a distinctive, harmless instruction in the rules file (a code
phrase to answer with, say), ask for it in a fresh task unrelated to any repo, and
read the resulting session's message sequence. A reply with **no preceding tool call**
against the rules file path proves injection. A reply that reads the file first proves
only that the model can find it, not that it was loaded.

## Routing tiers

| Tier | Scope | Loaded |
|---|---|---|
| `core/working-agreement.md` | every task, every harness | always |
| `overlays/<harness>.md` | one harness, every task | always |
| `skills/<name>/` | one domain, cross-harness | on demand |

A finding that never fits in the always-loaded budget, but is only relevant to a
minority of sessions, belongs in a skill rather than compressed into core or an
overlay. Skills use the open `SKILL.md` format and load on demand; see `docs/CAPABILITIES.md` for
which harnesses are verified. They add depth on top of core without bloating base prompt
context.

Shell and UX principles stay in core; skills carry procedure.

## Skill frontmatter keys
Skills (`skills/<name>/SKILL.md`) accept the frontmatter fields listed in
`bin/check/frontmatter.py`'s `ALLOWED_KEYS["skill"]` -- sourced from Claude Code's documented skill
schema and applied here as the strictest common denominator across harnesses (unverified
for Cline and Antigravity beyond `name` and `description`). `description` and `name` are
both required; `name` must equal the skill's directory name -- Cline documents `name` as
required and directory-matching, Claude Code merely defaults it, so this repo satisfies
the strictest harness.

- `paths:` scopes a skill to matching files and removes it from the skill listing —
  and, observed, from slash autocomplete — in sessions where nothing has matched yet.
  A fresh session has read no file, so a `paths:`-scoped skill is invisible at startup.
- Therefore: set `paths:` only when the domain is genuinely confined to those files.
  No current skill is; each relies on `description` alone.

## Re-deriving the capability set

Sibling procedure to re-deriving instructions: ask not what the model needs told, but
what the *harness* can now do that the setup isn't using.

- Source: `https://raw.githubusercontent.com/anthropics/claude-code/main/CHANGELOG.md`,
  per-version bullets naming new settings and commands, low-noise enough to skim from the
  last audit's version (recorded at the top of `docs/CAPABILITIES.md`) to `HEAD`.
- Deliberately not a source: blogs, community posts, "what everyone else is doing." High
  noise, unverifiable, and the changelog already names every mechanism authoritatively.
  Community practice is worth reading, but not worth encoding as a recurring ritual.
- The question to ask per new mechanism: does it replace something currently done by
  instruction, or by hand? An instruction the harness could enforce is the strongest
  signal.
- Removal is half the job. Each audit also asks which listed mechanism is no longer
  earning its place, per the existing rule that over-specifying dilutes what matters.
- Record the outcome — `in use`, `declined` with a reason, or `not evaluated` — in
  `docs/CAPABILITIES.md`, and update the changelog version recorded at its top.

## Subagent frontmatter keys
Claude Code subagents (`dot-claude/agents/*.md`) accept the frontmatter fields listed in
`bin/check/frontmatter.py`'s `ALLOWED_KEYS["agent"]`. The same check requires `Skill` in an
explicit `tools` list and out of `disallowedTools`: a subagent without the `Skill` tool cannot
load the skills that carry the working agreement's procedures.
