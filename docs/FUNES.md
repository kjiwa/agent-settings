# funes: recall over past agent sessions

[funes](https://huggingface.co/buckets/huggingface/funes) turns past agent sessions into a
searchable memory. Here it indexes every Claude Code session, publishes the result to a
private remote memory, and lets the model consult that memory mid-session.

## What runs for you?

| Mechanism | Trigger | Where | Model tokens |
|---|---|---|---|
| Index each turn; publish to the remote memory | `Stop`, `SubagentStop`; `SessionStart`, `SessionEnd` | The `funes@huggingface` plugin (hooks in `~/.funes/agents/claude/claude-plugin/funes/hooks/hooks.json`), installed by `funes add claude` | 0 |
| MCP server (`recall`, `get`, `sketch`, ...) on the bound memory | Registered once | `funes add claude`, `~/.claude.json`, user scope | under 100 per session while unused |
| Same MCP server for Antigravity; serves the bound memory, else the local one (`funes mcp --help`) | Registered once | `install.sh`, `~/.gemini/config/mcp_config.json` | under 100 per session while unused |
| Warn on a stale integration, a newer funes release, an unreachable or unauthorized remote, or pending rows holding secrets | `SessionStart` | `dot-claude/hooks/check-funes.sh`, which relays `funes status` as of the previous session start | 0 unless it warns |
| `/usage-audit` | Manual, about monthly | `dot-claude/commands/usage-audit.md` | see below |

The read surface is MCP because tools load deferred (under 100 tokens while unused), the
Bash sandbox hides the Hub token from agent-run `funes --memory`, and every upstream
integration reads through `funes mcp`.

## When does recall help?

Use it for "why did we decide X", recovering a past fix or command, and what an earlier
session found. Do not use it for the current state of the code (read the repo) or for plan
files and memory (already loaded).

## What does it cost?

| Action | Model tokens |
|---|---|
| First funes tool call in a session | about 300-500 (loads one schema) |
| One `recall` at the defaults | about 4k |
| One `sketch` | about 850 |
| `/usage-audit`, recall-first | about 30-50k |

Tool results stay in context and are re-sent each turn as cache reads. A recall is worth
it when it replaces at least one exploratory read of similar size. For the share of your
quota, run `/quota-audit`.

## Which commands will I use?

| Command | Purpose |
|---|---|
| `funes recall "<query>"` | Ranked search over past sessions |
| `funes sketch <id>` | Digest of one session's distinctive passages |
| `funes sessions --since <date>` | List sessions in a window |
| `funes get <id>` | Read exact turns |
| `funes status [memory]` | Session count and reachability |
| `funes scrub` | Redact secrets in rows indexed before redaction existed |

`funes status` shows the memory this host is bound to; add `--memory <owner/name>` to read a
different one.

`funes index` and `funes push` require `trufflehog` on `$PATH` (step 2 of the new-machine setup below).

## How do I set up a new machine?

Do steps 1 to 5 of the README "Install" checklist first; they cover the prerequisites, the
optional Claude CLI, `uv`, `pentimento`, and `./install.sh`. Then, copying each command from
this file in the new machine's clone:

1. Install funes:
   ```sh
   curl -fsSL https://huggingface.co/buckets/huggingface/funes/resolve/install.sh | sh
   ```
2. Install TruffleHog:
   ```sh
   curl -sSfL https://raw.githubusercontent.com/trufflesecurity/trufflehog/main/scripts/install.sh | sh -s -- -b ~/.local/bin
   ```
3. Log in to the Hub:
   ```sh
   uvx --from huggingface_hub hf auth login
   ```
4. Add funes to Claude Code. This binds the host to the memory and has `claude` install the
   plugin and the MCP server, so `funes add claude` and `funes remove claude` each need a
   `claude` on `$PATH`. Without the CLI, lend them the one the newest VS Code extension
   bundles (adjust the path if VS Code keeps its extensions elsewhere):
   ```sh
   CLAUDE_DIR=$(ls -dt ~/.vscode/extensions/anthropic.claude-code-*/resources/native-binary | head -n 1)
   PATH="${CLAUDE_DIR:?no bundled claude found}:$PATH" funes add claude <owner/name>
   ```
   With no `claude` to run, funes copies the plugin files, prints the `claude` commands it
   skipped, and registers nothing. Restart Claude Code.
5. The first push to a remote sharing no chunks is refused off a terminal, so run one from a
   terminal:
   ```sh
   funes push <owner/name>
   ```
6. Verify that this returns another machine's sessions:
   ```sh
   funes recall --memory <owner/name> "<topic from another machine>"
   ```

## What if something breaks?

| Symptom | Cause | Fix |
|---|---|---|
| Push exits 2 or prints "held back N row(s) containing secrets" | A chunk contains a credential | `funes scrub` (local memory only), then push again; rotate any credential it names |
| MCP says "unreachable - showing your local memory" | Offline, or no Hub token | Reconnect, or `hf auth login` |
| A recent session is missing from recall | The plugin publishes at `SessionStart` and `SessionEnd` | Wait, or push by hand |
| Every `funes index` aborts with "the claude integration does not match this version of funes" | `funes update` replaced the binary and the integration (plugin, hooks) was not refreshed | `funes add claude`, run as in step 4 of the new-machine setup |
| `install.sh` warns "funes is not added to Claude Code", or no funes tools appear in a session | `funes add claude` ran with no `claude` on `$PATH` | Step 4 of the new-machine setup |
| Agent-run `--memory` returns local results | The sandbox hides the token | Use the MCP tools |

## Should I keep it?

Each `/usage-audit` counts real `mcp__funes__*` calls in its window. If the model almost
never calls them across a month of sessions, remove the MCP server and the push:

1. `funes remove claude`, run as in step 4 of the new-machine setup. Per `funes remove --help`
   it unregisters the read tools and removes the automation; your local memory, transcripts
   and remote memories are left untouched.
2. Delete the `_install_funes_antigravity_mcp` call in `install.sh`, and the `funes` entry in
   `~/.gemini/config/mcp_config.json`.
3. Delete the Hub dataset.

To keep a local memory for `/usage-audit` without publishing, run `funes bind local` instead
of step 1; it unbinds the host from the remote (`funes bind --help`).

## What are the limits?

- Recall has no repo filter, so passages can cross projects.
- Transcripts live in a private Hub dataset. TruffleHog redacts credentials, not other
  content.
- `/usage-audit` reads only the local memory.
