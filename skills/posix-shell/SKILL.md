---
name: posix-shell
description: Use when writing or editing POSIX sh scripts, hooks, or shell libraries — function design, error handling, argument parsing, macOS and Linux portability, or shellcheck verification.
---

# POSIX shell conventions

Carries the procedure behind the working agreement's shell principles
(`set -eu`, `main()`, naming). Scripts run under `dash` on Linux and `/bin/sh` on macOS.

## Failures that hide
`set -e` misses each of these, and a check then passes when its input step failed.
- A pipeline returns only its last command's status, and `dash` has no `pipefail`. Capture the
  first command into a variable, then use the variable.
- A `while read` loop fed by a pipe runs in a subshell: its variables and its `exit` are lost.
  Feed it a here-document, and skip the one empty line an empty result still yields.
- A function called in `if`, `&&`, `||`, or `!` runs with `set -e` off for its whole body.
- `$(...)` inside another command's arguments discards its status. Assign it first.
- `exit` inside `$(...)` ends only that subshell.
- A failed read is an error. Never report it as "nothing found".

```sh
_main_rows=$(_list_rows) || exit 1
while IFS= read -r _main_row; do
  [ -n "$_main_row" ] || continue
  _handle_row "$_main_row"
done <<EOF
$_main_rows
EOF
```

## Skeleton
```sh
#!/bin/sh
set -eu

readonly PROGRAM="${0##*/}"

_usage() {
  printf 'usage: %s <file>\n' "$PROGRAM" >&2
}

_require_tools() {
  for _rt_tool in "$@"; do
    if ! command -v "$_rt_tool" >/dev/null 2>&1; then
      printf '%s is required but not installed\n' "$_rt_tool" >&2
      exit 1
    fi
  done
}

_do_thing() {
  _do_thing_file="$1"
  # ...
}

main() {
  if [ "$#" -ne 1 ]; then
    _usage
    exit 2
  fi
  _require_tools jq
  _do_thing "$1"
}

main "$@"
```

## Functions
- `main` only calls named steps. A step does one job, takes its inputs as arguments, and
  answers through stdout or its exit status.
- No nested function definitions. No lowercase variables shared between functions.
- No `local`: it is not POSIX. Prefix each variable with its function's name or initials
  (`_do_thing_file`, `_rt_tool`), unique within the file.
- A sourced library has no `set -eu` and no `main`.
- No Python in a `.sh` file. A `jq` or `awk` program longer than one line goes in its own
  file, run with `-f`.

## Arguments and preflight
- Parse positional arguments directly (`$1`, `$2`, `shift`); for flags, a `case "$1" in` loop
  with `shift` per iteration.
- Quote every expansion. `[ ... ]`, not `[[ ... ]]`.
- Check every required tool and input before the first side effect, so a missing tool cannot
  leave the work half done.

## Errors
- Guard a command whose failure is expected (existence checks, `grep` as a predicate) with `if`.
- A real failure exits non-zero with a message on stderr. Never exit 0 after skipping required
  work.
- An unattended network call carries a timeout.

## Files and cleanup
- `mktemp -d "${TMPDIR:-/tmp}/name.XXXXXX"`: without a template, macOS ignores `TMPDIR`.
- Clean up with `trap '_cleanup' EXIT`, `trap 'exit 130' INT`, and `trap 'exit 143' TERM`.
- Replace a file atomically: write `"$file.tmp.$$"`, then `mv -f`.

## Data
- `printf '%s\n' "$value"`, not `echo`, for anything holding a variable.
- `while IFS= read -r line`.
- Tab is IFS whitespace, so `read` drops an empty tab-separated field. Separate fields that
  can be empty with `\037`.

## Portability
macOS ships BSD tools and Linux ships GNU. Avoid `sed -i`, `stat` format flags, `getopt`, and
`echo -e`. BSD `wc` pads its count with spaces: compare it as a number.

## Verification
- `shellcheck -s sh -x "$file"` and `sh -n "$file"` are mandatory. Run them locally before
  relying on CI. `-x` follows sourced files; give each a `# shellcheck source=<path>` directive.
- Run the script under `dash` as well as `/bin/sh`.
- Test with stub commands first on `PATH` and a temporary `HOME`. Write the test to fail
  first, and include a case where a dependency fails.
- Shell inside YAML or a template is never linted. Keep it in a `.sh` file.
