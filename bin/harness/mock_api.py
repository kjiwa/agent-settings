#!/usr/bin/env python3
"""Mock Anthropic + OpenAI-compatible chat endpoint for hermetic harness tests.

Serves POST /v1/messages (Anthropic) and POST /v1/chat/completions
(OpenAI-compatible) on 127.0.0.1:0, appends each completion request body (not count_tokens) to a capture
file as one JSON line, and replies with a canned one-token completion so the
calling CLI's turn finishes instead of streaming forever. Stdlib only.

Prints the bound port on stdout, then blocks serving requests until killed.
"""
import http.server
import json
import sys
import threading


def _anthropic_reply():
    return {
        "id": "msg_mock",
        "type": "message",
        "role": "assistant",
        "model": "mock-model",
        "content": [{"type": "text", "text": "ok"}],
        "stop_reason": "end_turn",
        "usage": {"input_tokens": 1, "output_tokens": 1},
    }


def _anthropic_sse_events():
    yield "message_start", {
        "type": "message_start",
        "message": {
            "id": "msg_mock",
            "type": "message",
            "role": "assistant",
            "model": "mock-model",
            "content": [],
            "stop_reason": None,
            "usage": {"input_tokens": 1, "output_tokens": 0},
        },
    }
    yield "content_block_start", {
        "type": "content_block_start",
        "index": 0,
        "content_block": {"type": "text", "text": ""},
    }
    yield "content_block_delta", {
        "type": "content_block_delta",
        "index": 0,
        "delta": {"type": "text_delta", "text": "ok"},
    }
    yield "content_block_stop", {"type": "content_block_stop", "index": 0}
    yield "message_delta", {
        "type": "message_delta",
        "delta": {"stop_reason": "end_turn", "stop_sequence": None},
        "usage": {"output_tokens": 1},
    }
    yield "message_stop", {"type": "message_stop"}


def _openai_reply():
    return {
        "id": "chatcmpl_mock",
        "object": "chat.completion",
        "model": "mock-model",
        "choices": [
            {
                "index": 0,
                "message": {"role": "assistant", "content": "ok"},
                "finish_reason": "stop",
            }
        ],
        "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2},
    }


def _openai_sse_chunks():
    yield {
        "id": "chatcmpl_mock",
        "object": "chat.completion.chunk",
        "model": "mock-model",
        "choices": [{"index": 0, "delta": {"role": "assistant", "content": "ok"}, "finish_reason": None}],
    }
    yield {
        "id": "chatcmpl_mock",
        "object": "chat.completion.chunk",
        "model": "mock-model",
        "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}],
    }


def _is_captured_path(path):
    if path.startswith("/v1/messages"):
        return not path.startswith("/v1/messages/count_tokens")
    return path.startswith("/v1/chat/completions")


class Handler(http.server.BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        pass

    def _capture(self, parsed):
        if not _is_captured_path(self.path):
            return
        with self.server.capture_lock, open(self.server.capture_path, "a", encoding="utf-8") as f:
            f.write(json.dumps({"path": self.path, "body": parsed}) + "\n")

    def _read_chunked(self):
        chunks = []
        while True:
            size = int(self.rfile.readline().split(b";")[0].strip() or b"0", 16)
            if size == 0:
                break
            chunks.append(self.rfile.read(size))
            self.rfile.readline()
        while self.rfile.readline().strip():
            pass
        return b"".join(chunks)

    def _read_body(self):
        if self.headers.get("Content-Length") is None and "chunked" in self.headers.get("Transfer-Encoding", "").lower():
            return self._read_chunked() or b"{}"
        length = int(self.headers.get("Content-Length", 0))
        return self.rfile.read(length) if length else b"{}"

    def do_GET(self):
        if self.path.startswith("/v1/models"):
            model = {"id": "mock-model", "object": "model", "type": "model", "display_name": "mock-model"}
            self._reply_json({"object": "list", "data": [model], "has_more": False})
        else:
            self._reply_json({"error": {"type": "not_found_error", "message": "not found"}}, status=404)

    def do_POST(self):
        body = self._read_body()
        try:
            parsed = json.loads(body)
        except ValueError:
            parsed = None
        captured = parsed if parsed is not None else {"raw": body.decode("utf-8", errors="replace")}
        self._capture(captured)
        if self.path.startswith("/v1/messages/count_tokens"):
            self._reply_json({"input_tokens": 1})
            return
        wants_stream = isinstance(parsed, dict) and bool(parsed.get("stream"))

        is_anthropic = self.path.startswith("/v1/messages")
        if wants_stream:
            self._reply_sse(is_anthropic)
        else:
            reply = _anthropic_reply() if is_anthropic else _openai_reply()
            self._reply_json(reply)

    def _reply_json(self, reply, status=200):
        payload = json.dumps(reply).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def _reply_sse(self, is_anthropic):
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        if is_anthropic:
            for event, data in _anthropic_sse_events():
                chunk = f"event: {event}\ndata: {json.dumps(data)}\n\n"
                self.wfile.write(chunk.encode("utf-8"))
        else:
            for data in _openai_sse_chunks():
                chunk = f"data: {json.dumps(data)}\n\n"
                self.wfile.write(chunk.encode("utf-8"))
            self.wfile.write(b"data: [DONE]\n\n")


def main():
    if len(sys.argv) != 2:
        sys.exit(f"usage: {sys.argv[0]} <capture-file>")

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.capture_path = sys.argv[1]
    server.capture_lock = threading.Lock()
    print(server.server_address[1], flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
