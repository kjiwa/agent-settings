#!/usr/bin/env python3
"""Convert ~/.cline/data/sessions/ transcripts into the funes parquet trace format.

One row per session, `messages` a list of OpenAI-style message JSON strings.
funes reads only role, content, reasoning_content, and tool_calls[].function.{name,arguments}
from each message; everything else in a Cline content block is either folded into
`content` as text or dropped.

Block mapping:
  text        -> appended to content
  thinking    -> appended to reasoning_content (none observed in this corpus, handled anyway)
  tool_use    -> tool_calls entry: {id, type: "function", function: {name, arguments: <JSON string>}}
  tool_result -> dropped by default; --include-tool-results flattens it into content instead
  image       -> "[image: <media type>]" in content; the base64 payload is never read into
                 memory as content, let alone written out
  media       -> "[media elided]" in content, same rationale
  file        -> the file's path and content, appended to content so the passage is
                 legible on its own without the source file
"""
import argparse
import json
import math
import os
import sys
from datetime import UTC, datetime
from pathlib import Path

from helpfmt import ReflowFormatter

VENV_PYTHON = Path.home() / ".local" / "share" / "cline-funes" / ".venv" / "bin" / "python"
SESSIONS_DIR = Path.home() / ".cline" / "data" / "sessions"
REEXEC_ENV = "_CLINE_TO_PARQUET_REEXEC"


def _utf8_safe(value):
    """Coerce to str and replace lone surrogates, which pyarrow cannot encode."""
    return str(value).encode("utf-8", "replace").decode("utf-8")


def _load_json(path):
    with open(path, encoding="utf-8-sig", errors="replace") as f:
        return json.load(f)


def _drop_non_finite(value):
    """Remove NaN/Infinity, which json.dumps(allow_nan=False) rejects."""
    if isinstance(value, dict):
        return {
            k: _drop_non_finite(v)
            for k, v in value.items()
            if not (isinstance(v, float) and not math.isfinite(v))
        }
    if isinstance(value, list):
        return [
            _drop_non_finite(v)
            for v in value
            if not (isinstance(v, float) and not math.isfinite(v))
        ]
    return value


def _safe_json_dumps(value):
    return json.dumps(_drop_non_finite(value), allow_nan=False)


def _media_type(block):
    """Return the media type for an image block, Cline's flat shape first."""
    media_type = block.get("mediaType")
    if media_type:
        return media_type
    source = block.get("source")
    if isinstance(source, dict):
        return source.get("media_type", "unknown")
    return "unknown"


def _format_tool_result(content):
    if isinstance(content, str):
        return content
    if content is None:
        return ""
    if not isinstance(content, list):
        return _safe_json_dumps(content)
    parts = []
    for item in content:
        if isinstance(item, str):
            parts.append(item)
        elif isinstance(item, dict):
            if item.get("type") == "image":
                parts.append(f"[image: {_media_type(item)}]")
            elif "text" in item:
                parts.append(str(item["text"]))
            else:
                parts.append(_safe_json_dumps(item))
    return "\n".join(parts)


def _file_text(block):
    path = block.get("path") or "<unknown file>"
    content = str(block.get("content") or "")
    return f"[file: {path}]\n{content}"


def _tool_call(block):
    inp = block.get("input")
    arguments = inp if isinstance(inp, str) else _safe_json_dumps({} if inp is None else inp)
    return {
        "id": block.get("id") or "",
        "type": "function",
        "function": {"name": block.get("name") or "", "arguments": arguments},
    }


_TEXT_RENDERERS = {
    "text": lambda block: str(block.get("text") or ""),
    "image": lambda block: f"[image: {_media_type(block)}]",
    "media": lambda block: "[media elided]",
    "file": _file_text,
}


def block_text(block, include_tool_results):
    """Return (text_or_None, tool_call_or_None) for one content block."""
    kind = block.get("type")
    if kind == "tool_use":
        return None, _tool_call(block)
    if kind == "tool_result":
        return (_format_tool_result(block.get("content")) if include_tool_results else None), None
    render = _TEXT_RENDERERS.get(kind) if isinstance(kind, str) else None
    return (render(block) if render else None), None


def _resolve_role(message):
    role = message.get("role")
    if role:
        return role
    if message.get("type") == "say" and message.get("say") in ("user_feedback", "user"):
        return "user"
    return "unknown"


def _collect_block_parts(blocks, include_tool_results):
    content_parts = []
    reasoning_parts = []
    tool_calls = []
    for block in blocks:
        if not isinstance(block, dict):
            continue
        if block.get("type") == "thinking":
            thinking_text = block.get("thinking") or block.get("text") or ""
            if thinking_text:
                reasoning_parts.append(str(thinking_text))
            continue
        text, call = block_text(block, include_tool_results)
        if text:
            content_parts.append(text)
        if call:
            tool_calls.append(call)
    return content_parts, reasoning_parts, tool_calls


def _collect_parts(message, include_tool_results):
    content = message.get("content")
    if isinstance(content, str):
        return [content], [], []
    if isinstance(content, list):
        return _collect_block_parts(content, include_tool_results)
    if "text" in message and isinstance(message["text"], str):
        return [message["text"]], [], []
    return [], [], []


def convert_message(message, include_tool_results):
    content_parts, reasoning_parts, tool_calls = _collect_parts(message, include_tool_results)
    if not content_parts and not reasoning_parts and not tool_calls:
        return None

    out = {"role": _resolve_role(message), "content": "\n".join(content_parts)}
    if reasoning_parts:
        out["reasoning_content"] = "\n".join(reasoning_parts)
    if tool_calls:
        out["tool_calls"] = tool_calls
    return _safe_json_dumps(out)


def _extract_metadata(meta):
    meta_info = meta.get("metadata") if isinstance(meta.get("metadata"), dict) else {}
    metadata = {}
    cwd = meta.get("workspace_root") or meta.get("cwd") or meta_info.get("cwd")
    if cwd:
        metadata["cwd"] = cwd
    git = meta_info.get("git")
    if isinstance(git, dict) and git:
        metadata["git"] = git
    for key in ("model", "provider", "totalCost", "title"):
        val = meta.get(key)
        if val is None:
            val = meta_info.get(key)
        if val is None and key == "model":
            val = meta.get("modelId") or meta_info.get("modelId")
        if val is not None:
            metadata[key] = val
    if "title" not in metadata and meta.get("prompt"):
        prompt_lines = str(meta["prompt"]).strip().splitlines()
        if prompt_lines:
            metadata["title"] = prompt_lines[0][:120]
    return metadata


def _parse_sent_at(raw, meta_path):
    value = "" if isinstance(raw, bool) else raw
    if isinstance(value, str):
        try:
            numeric = float(value)
            if math.isfinite(numeric):
                value = numeric
        except ValueError:
            pass
    if isinstance(value, (int, float)) and math.isfinite(value):
        try:
            ts = value / 1000.0 if value > 1e11 else float(value)
            return datetime.fromtimestamp(ts, tz=UTC).isoformat()
        except (ValueError, OSError, OverflowError):
            value = ""
    elif not isinstance(value, str):
        value = ""
    if value:
        return value
    try:
        return datetime.fromtimestamp(meta_path.stat().st_mtime, tz=UTC).isoformat()
    except OSError:
        return ""


def convert_session(meta_path, messages_path, include_tool_results, harness):
    meta = _load_json(meta_path)
    if not isinstance(meta, dict):
        meta = {}
    transcript = _load_json(messages_path)

    if isinstance(transcript, list):
        raw_messages = transcript
    elif isinstance(transcript, dict):
        raw_messages = transcript.get("messages") or []
    else:
        raw_messages = []

    messages = [
        converted
        for m in raw_messages
        if isinstance(m, dict)
        and (converted := convert_message(m, include_tool_results)) is not None
    ]
    if not messages:
        return None

    row = {
        "session_id": _utf8_safe(meta.get("session_id") or meta_path.stem),
        "messages": messages,
        "sent_at": _utf8_safe(_parse_sent_at(meta.get("started_at"), meta_path)),
        "file_path": _utf8_safe(messages_path),
        "metadata": _safe_json_dumps(_extract_metadata(meta)),
    }
    if harness:
        row["harness"] = harness
    return row


def _import_pyarrow():
    try:
        import pyarrow as pa
        import pyarrow.parquet as pq
        return pa, pq
    except ImportError:
        if (
            os.environ.get(REEXEC_ENV) != "1"
            and VENV_PYTHON.is_file()
            and Path(sys.executable).resolve() != VENV_PYTHON.resolve()
        ):
            os.environ[REEXEC_ENV] = "1"
            os.execv(
                str(VENV_PYTHON),
                [str(VENV_PYTHON), str(Path(__file__).resolve())] + sys.argv[1:],
            )
        sys.exit(
            "error: pyarrow is required to export Cline sessions to Parquet.\n"
            "Install pyarrow or set up ~/.local/share/cline-funes/.venv"
        )


def _parse_args():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=ReflowFormatter)
    parser.add_argument(
        "-s", "--sessions-dir", type=Path, default=SESSIONS_DIR, help="Cline sessions directory"
    )
    parser.add_argument("-o", "--output", type=Path, help="Output .parquet path")
    parser.add_argument(
        "--include-tool-results",
        action="store_true",
        help="Flatten tool_result blocks into content instead of dropping them",
    )
    parser.add_argument(
        "--harness",
        default="cline",
        help='Value for the harness column, or "" to leave it unset',
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="Verify runtime dependencies (pyarrow) and exit 0",
    )
    return parser, parser.parse_args()


def _collect_sessions(sessions_dir, include_tool_results, harness):
    rows = []
    for session_dir in sorted(sessions_dir.iterdir()):
        if not session_dir.is_dir():
            continue
        sid = session_dir.name
        meta_path = session_dir / f"{sid}.json"
        messages_path = session_dir / f"{sid}.messages.json"
        if not meta_path.is_file() or not messages_path.is_file():
            continue
        try:
            row = convert_session(meta_path, messages_path, include_tool_results, harness)
            if row is not None:
                rows.append(row)
        except Exception as err:  # noqa: BLE001 -- one bad session must not stop the export
            print(f"warning: skipping {sid}: {err}", file=sys.stderr)
    return rows


def _write_parquet(output_path, rows, harness, pa, pq):
    fields = [
        ("session_id", pa.string()),
        ("messages", pa.list_(pa.string())),
        ("sent_at", pa.string()),
        ("file_path", pa.string()),
        ("metadata", pa.string()),
    ]
    if harness:
        fields.append(("harness", pa.string()))
    columns = {name: [r[name] for r in rows] for name, _ in fields}
    output_path.parent.mkdir(parents=True, exist_ok=True)
    table = pa.Table.from_pydict(columns, schema=pa.schema(fields))
    temp_path = output_path.with_name(f".{output_path.name}.{os.getpid()}.tmp")
    try:
        pq.write_table(table, temp_path)
        os.replace(temp_path, output_path)
    except BaseException:
        temp_path.unlink(missing_ok=True)
        raise


def main():
    parser, args = _parse_args()
    pa, pq = _import_pyarrow()
    if args.check:
        return
    if not args.output:
        parser.error("the following arguments are required: -o/--output")

    harness = args.harness or None
    sessions_dir = args.sessions_dir.expanduser()
    if not sessions_dir.is_dir():
        print(f"error: sessions directory {sessions_dir} not found", file=sys.stderr)
        sys.exit(1)
    rows = _collect_sessions(sessions_dir, args.include_tool_results, harness)
    output_path = args.output.expanduser()
    _write_parquet(output_path, rows, harness, pa, pq)
    print(f"wrote {len(rows)} sessions to {output_path}", file=sys.stderr)


if __name__ == "__main__":
    main()
