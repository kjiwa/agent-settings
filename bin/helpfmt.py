"""An argparse formatter that re-flows a hard-wrapped docstring to the terminal width."""
import argparse
import re
import textwrap

TERM = re.compile(r"^  (\S+)\s+(.*)$")
# argparse colors the usage on a terminal; the codes take no columns.
ANSI = re.compile(r"\x1b\[[0-9;]*m")


def _blocks(text):
    """Group lines into (blank_before, term, words): `  term  text` entries and plain paragraphs."""
    blocks = []
    blank = False
    for line in text.splitlines():
        match = TERM.match(line)
        if not line.strip():
            blank = True
            continue
        if match:
            blocks.append([blank, match.group(1), [match.group(2)]])
        elif line[0] == " " and blocks and blocks[-1][1]:
            blocks[-1][2].append(line.strip())
        elif blank or not blocks or blocks[-1][1]:
            blocks.append([blank, None, [line.strip()]])
        else:
            blocks[-1][2].append(line.strip())
        blank = False
    return blocks


def _usage_part(action):
    usage = argparse.HelpFormatter("", width=10_000)._format_usage(None, [action], [], "")
    return ANSI.sub("", usage).strip()


class ReflowFormatter(argparse.HelpFormatter):
    def _fill_text(self, text, width, indent):
        blocks = _blocks(text)
        term_width = max((len(term) for _, term, _ in blocks if term), default=0)
        out = []
        for blank, term, words in blocks:
            if blank and out:
                out.append("")
            first = indent if term is None else f"{indent}  {term.ljust(term_width)}  "
            hanging = indent if term is None else " " * len(first)
            out.append(
                textwrap.fill(
                    " ".join(words), width, initial_indent=first, subsequent_indent=hanging, break_on_hyphens=False
                )
            )
        return "\n".join(out)

    def _format_usage(self, usage, actions, groups, prefix):
        text = super()._format_usage(usage, actions, groups, prefix)
        if all(len(ANSI.sub("", line)) <= self._width for line in text.splitlines()):
            return text
        parts = "".join(f"  {_usage_part(action)}\n" for action in actions)
        return f"{'usage: ' if prefix is None else prefix}{self._prog}\n{parts}\n"
