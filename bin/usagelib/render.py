"""Ledger, change and costliest-session tables, headings and the legend, fitted to
the terminal width."""
import itertools
import os
import shutil
import sys
import unicodedata
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from . import ledger, pager, pricing

COST_ROWS = tuple((name, name, True, "{:.1f}") for name in ("re-reads", "growth", "cold idle", "cold bust", "output", "subagents"))
CHANGE_HEADERS = ("metric", "baseline", "last full", "current")
PLAN_TABLE_TITLE = "First plan approved, by planning model"
COSTLIEST_TEXT_COLUMNS = {"start", "project"}
COLUMN_GAP = "  "
CONTINUATION = "  "
MIN_TEXT_WIDTH = 20  # an elastic column narrower than this moves to the next block


def fmt_cell(value, fmt):
    return "-" if value is None else fmt.format(value)


def _extra_cell(row):
    suffix = "+" if row["extra"] is not None and row["extra_is_lower_bound"] else ""
    return fmt_cell(row["extra"], "{:.2f}") + suffix


def _ledger_cells(start, row, is_current):
    metrics = ledger.derive_metrics(row)
    return {
        "week": start.strftime("%Y-%m-%d") + ("*" if is_current else ""),
        "sess": str(row["sessions"]),
        "plans": fmt_cell(row["plans"], "{}"),
        "out_M": f"{row['out'] / 1_000_000:.1f}",
        "read_M": f"{row['cache'] / 1_000_000:.1f}",
        "locks": f"{row['lockouts']['5h']}/{row['lockouts']['wk']}",
        "quota%": "-" if metrics["quota"] is None else str(metrics["quota"]),
        "p/10%": fmt_cell(metrics["p/10%"], "{:.2f}"),
        "hit%": fmt_cell(metrics["hit%"], "{:.1f}"),
        "prem%": fmt_cell(metrics["prem%"], "{:.1f}"),
        "usd": f"{row['usd']:.2f}",
        "usd/%": fmt_cell(metrics["usd/%"], "{:.3f}"),
        "extra": _extra_cell(row),
    }


def format_row(source, start, row, is_current):
    cells = _ledger_cells(start, row, is_current)
    return [cells[column] for column in source.ledger_columns]


def terminal_width():
    return shutil.get_terminal_size((80, 24)).columns


def _char_width(char):
    if unicodedata.category(char) in ("Mn", "Me", "Cf"):
        return 0
    return 2 if unicodedata.east_asian_width(char) in ("W", "F") else 1


def display_width(text):
    return sum(_char_width(char) for char in text)


def _split_at(text, width):
    """Split text where it fills width, after a hyphen if one fits, taking at least one
    character."""
    used = 0
    for index, char in enumerate(text):
        used += _char_width(char)
        if used > width and index:
            cut = text.rfind("-", 1, index) + 1 or index
            return text[:cut], text[cut:]
    return text, ""


def wrap_text(text, width):
    """Wrap text to a display width, indenting later lines and splitting overlong words."""
    indent = CONTINUATION if width > len(CONTINUATION) + 1 else ""
    lines = []
    line = ""

    def room():
        return width - (len(indent) if lines else 0)

    for word in text.split():
        joined = f"{line} {word}" if line else word
        if display_width(joined) <= room():
            line = joined
            continue
        if line:
            lines.append(line)
        line = word
        while display_width(line) > room():
            head, line = _split_at(line, room())
            lines.append(head)
    if line or not lines:
        lines.append(line)
    return lines[:1] + [indent + later for later in lines[1:]]


def _column_widths(headers, rows, width, first_width):
    """Natural column widths, the first at least first_width, capped so any column fits beside it."""
    natural = [max(map(display_width, column)) for column in zip(headers, *rows)]
    natural[0] = max(natural[0], first_width)
    key = min(natural[0], max(1, width // 2))
    room = max(1, width - key - len(COLUMN_GAP))
    return [key] + [min(w, room) for w in natural[1:]]


def _column_blocks(widths, width, elastic_last):
    """Group column indices into blocks that fit width, each led by column 0."""
    needed = list(widths)
    if elastic_last:
        needed[-1] = min(needed[-1], MIN_TEXT_WIDTH)
    blocks = [[0]]
    used = widths[0]
    for index in range(1, len(widths)):
        cost = len(COLUMN_GAP) + needed[index]
        if len(blocks[-1]) > 1 and used + cost > width:
            blocks.append([0])
            used = widths[0]
        blocks[-1].append(index)
        used += cost
    return blocks


def _fit_last_width(widths, width):
    """The block's column widths, the last shrunk to the space left."""
    spare = width - sum(widths[:-1]) - len(COLUMN_GAP) * (len(widths) - 1)
    return widths[:-1] + [max(1, min(widths[-1], spare))]


def _format_line(cells, widths, right):
    parts = []
    for cell, width, is_right in zip(cells, widths, right):
        padding = " " * (width - display_width(cell))
        parts.append(padding + cell if is_right else cell + padding)
    return COLUMN_GAP.join(parts).rstrip()


def _format_row(cells, widths, right):
    """One row's lines, each cell wrapped within its column."""
    wrapped = [wrap_text(cell, width) for cell, width in zip(cells, widths)]
    return [
        _format_line(line, widths, right) for line in itertools.zip_longest(*wrapped, fillvalue="")
    ]


def _block_table(block, headers, rows):
    """The block's header and the rows that have a value beyond the first column."""
    selected = [[row[i] for i in block] for row in rows if any(row[i] for i in block[1:])]
    return [[headers[i] for i in block]] + selected


def _render_block(table, block_widths, right, width):
    fitted = _fit_last_width(block_widths, width)
    return "\n".join(line for cells in table for line in _format_row(cells, fitted, right))


def render_table(table, right_align, width, elastic_last=False, first_width=0):
    """The table, its header row first, within width: columns that do not fit move to
    further blocks. An elastic last column takes the space left and wraps."""
    headers, *rows = table
    widths = _column_widths(headers, rows, width, first_width)
    return "\n\n".join(
        _render_block(
            _block_table(block, headers, rows),
            [widths[i] for i in block],
            [i in right_align for i in block],
            width,
        )
        for block in _column_blocks(widths, width, elastic_last)
    )


def render_ledger(source, table, width):
    columns = source.ledger_columns
    return render_table([columns, *table], set(range(len(columns))), width)


def use_bold():
    return (
        sys.stdout.isatty()
        and not os.environ.get("NO_COLOR")
        and os.environ.get("TERM") != "dumb"
    )


def heading(text, width):
    lines = wrap_text(text, width)
    return "\n".join(f"{pager.BOLD}{line}{pager.RESET}" if use_bold() else line for line in lines)


def render_legend():
    entries = (
        "* partial week",
        (f"! moved from the median of the {ledger.BASELINE_WEEKS} weeks before it "
        f"(>{ledger.CHANGE_FLAG:.0%}, shares >{ledger.SHARE_FLAG_POINTS:g} points)"),
        "+ lower bound",
    )
    width = terminal_width()
    return "\n".join(line for entry in entries for line in wrap_text(entry, width))


@dataclass(frozen=True)
class _Weeks:
    full: list
    prior: list
    last_full: dict
    current: dict


def _weeks(rows, models):
    full = [ledger.derive_metrics(r, models) for r in rows[:-1]]
    return _Weeks(full, full[:-1], full[-1] if full else {}, ledger.derive_metrics(rows[-1], models))


def _week_values(key, weeks):
    """(baseline, last full's baseline, last full, current) of the metric."""
    return (
        ledger.baseline_median([m.get(key) for m in weeks.full]),
        ledger.baseline_median([m.get(key) for m in weeks.prior]),
        weeks.last_full.get(key),
        weeks.current.get(key),
    )


def _is_thin(key, week):
    """True when the week is too small a sample to flag the metric."""
    if week.get("turns", 0) < ledger.MIN_FLAG_TURNS:
        return True
    return key == "plan1%" and week.get("first_plans", 0) < ledger.MIN_FLAG_PLANS


def _flag(value, baseline, is_share, key, week):
    return "!" if not _is_thin(key, week) and ledger.flagged(value, baseline, is_share) else ""


def _change_cells(row, weeks):
    label, key, is_share, fmt = row
    base, prior_base, last_full, current = _week_values(key, weeks)
    return [
        label,
        fmt_cell(base, fmt),
        fmt_cell(last_full, fmt) + _flag(last_full, prior_base, is_share, key, weeks.last_full),
        fmt_cell(current, fmt) + _flag(current, base, is_share, key, weeks.current),
    ]


def _has_share(row, weeks):
    base, _, last_full, current = _week_values(row[1], weeks)
    return any((base, last_full, current))


def _change_table(rows, weeks, width, first_width, levers=None):
    cells = [_change_cells(row, weeks) for row in rows]
    headers = [*CHANGE_HEADERS]
    if levers is not None:
        cells = [line + [levers.get(row[1], "")] for line, row in zip(cells, rows)]
        headers.append("lever")
    return render_table([headers, *cells], {1, 2, 3}, width, elastic_last=levers is not None, first_width=first_width)


def _model_rows(models, weeks):
    """Share rows for the models that have a share in some column."""
    rows = [(pricing.short_model_name(model), f"{ledger.MODEL_KEY}{model}", True, "{:.1f}") for model in models]
    return [row for row in rows if _has_share(row, weeks)]


def _plan_cell(rows, model):
    """approved/presented first plans of the model over rows, "-" when none."""
    counts = [row["first_plans"].get(model, (0, 0)) for row in rows]
    presented = sum(count[1] for count in counts)
    return f"{sum(count[0] for count in counts)}/{presented}" if presented else "-"


def _first_plan_cells(rows):
    """One line per planning model: counts for the baseline weeks summed, last full and current."""
    full = rows[:-1]
    columns = (full[-ledger.BASELINE_WEEKS:], full[-1:], rows[-1:])
    models = sorted({model for row in rows for model in row["first_plans"]})
    cells = [[pricing.short_model_name(model), *(_plan_cell(weeks, model) for weeks in columns)] for model in models]
    return [line for line in cells if any(cell != "-" for cell in line[1:])]


def render_changes(source, rows, width):
    """Titled (title, table) pairs: outcome metrics, the usd partition, per-model shares."""
    models = sorted({model for r in rows for model in r["model_usd"]})
    weeks = _weeks(rows, models)
    outcome = [(key, key, is_share, fmt) for key, is_share, fmt in source.outcome_rows]
    model_rows = _model_rows(models, weeks)
    plan_cells = _first_plan_cells(rows)
    first_width = max(display_width(row[0]) for row in [*outcome, *COST_ROWS, *model_rows, *plan_cells])
    tables = [
        ("This week vs normal", _change_table(outcome, weeks, width, first_width)),
        ("Where the usd went, % of usd", _change_table(COST_ROWS, weeks, width, first_width, source.levers)),
    ]
    if model_rows:
        tables.append(("Model share, % of usd", _change_table(model_rows, weeks, width, first_width)))
    if plan_cells:
        tables.append((PLAN_TABLE_TITLE, render_table([CHANGE_HEADERS, *plan_cells], {1, 2, 3}, width, first_width=first_width)))
    return tables


def _costliest_cells(session, meta, week_usd):
    start = meta.get("start")
    premium_pct = (session["usd_premium"] / session["usd"] * 100) if session["usd"] else None
    wk_pct = (session["usd"] / week_usd * 100) if week_usd and session["usd"] else None
    return {
        "start": start.strftime("%Y-%m-%dT%H:%MZ") if start else "-",
        "project": Path(meta.get("cwd", "")).name or "-",
        "turns": str(session["turns"]),
        "cold": str(session["cold"]),
        "in_M": f"{session['ctx'] / 1_000_000:.2f}",
        "prem%": fmt_cell(premium_pct, "{:.1f}"),
        "usd": f"{session['usd']:.2f}",
        "wk%": fmt_cell(wk_pct, "{:.1f}"),
    }


def rank_costliest(turns, week_start, top_n):
    """(session_id, totals) for the week starting week_start, top top_n by usd."""
    by_session = ledger.aggregate_week_sessions(turns, week_start)
    return sorted(by_session.items(), key=lambda kv: kv[1]["usd"], reverse=True)[:top_n]


def render_costliest(source, ranked, sessions, week_usd, width):
    """Table of ranked sessions, each with its share of week_usd."""
    if not ranked:
        return "(no sessions)"

    columns = source.costliest_columns
    right_align = {i for i, column in enumerate(columns) if column not in COSTLIEST_TEXT_COLUMNS}
    rows = []
    for session_id, session in ranked:
        meta = sessions.get(session_id, {})
        cells = _costliest_cells(session, meta, week_usd)
        rows.append([cells[column] for column in columns] + [meta.get("title") or "-"])
    return render_table([[*columns, "title"], *rows], right_align, width, elastic_last=True)


@dataclass(frozen=True)
class Selection:
    """What to show: the costliest-session count, the ledger's week limit (0 for all) and the costliest table's week
    start (None for the last full week)."""

    top_n: int
    weeks: int
    costliest_week: datetime | None


def _ledger_title(title, shown, total):
    return title if shown == total else f"{title}, last {shown} of {total} weeks"


def _costliest_week(first_boundary, rows, selection):
    """(start, row index) of the week the costliest table covers."""
    start = selection.costliest_week or first_boundary + (len(rows) - 2) * ledger.WEEK
    return start, (start - first_boundary) // ledger.WEEK


def _costliest_block(source, activity, first_boundary, rows, selection):
    start, index = _costliest_week(first_boundary, rows, selection)
    week_usd = rows[index]["usd"] if 0 <= index < len(rows) else 0.0
    ranked = rank_costliest(activity.turns, start, selection.top_n)
    partial = " (partial)" if index == len(rows) - 1 else ""
    title = f"Costliest sessions, week of {start:%Y-%m-%d}{partial}"
    return title, render_costliest(source, ranked, activity.sessions, week_usd, terminal_width())


def _ledger_notes(rows, width):
    """Lines under the ledger explaining what the shown weeks make ambiguous."""
    unpriced = sum(row["unpriced_turns"] for row in rows)
    quotas = [ledger.derive_metrics(row)["quota"] for row in rows]
    notes = {
        f"turns on unpriced models: {unpriced}; usd columns exclude them": unpriced,
        "locks is 5h/wk, the limit windows hit": any(sum(row["lockouts"].values()) for row in rows),
        "quota% over 100 sums the peak of each segment across a mid-window reset": any(
            quota is not None and quota > 100 for quota in quotas
        ),
    }
    return [line for note, shown in notes.items() if shown for line in wrap_text(note, width)]


def _ledger_block(source, first_boundary, rows, weeks, width):
    """(title, body) of the ledger's latest `weeks` rows (all when 0) and its notes."""
    table = [
        format_row(source, first_boundary + i * ledger.WEEK, row, i == len(rows) - 1)
        for i, row in enumerate(rows)
    ]
    shown = min(weeks, len(table)) if weeks else len(table)
    body = [render_ledger(source, table[-shown:], width), *_ledger_notes(rows[-shown:], width)]
    return _ledger_title(source.title, shown, len(table)), "\n".join(body)


def render_section(source, activity, first_boundary, rows, selection):
    """One source's ledger, change tables and costliest sessions, under its title."""
    width = terminal_width()
    blocks = [
        _ledger_block(source, first_boundary, rows, selection.weeks, width),
        *render_changes(source, rows, width),
    ]
    if selection.top_n > 0 and (selection.costliest_week or len(rows) >= 2):
        blocks.append(_costliest_block(source, activity, first_boundary, rows, selection))
    return "\n\n".join(f"{heading(title, width)}\n{body}" for title, body in blocks)
