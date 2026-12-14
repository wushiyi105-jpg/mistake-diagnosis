"""Shared fixtures: synthetic sample case and a local HTTP model double."""

from __future__ import annotations

import json
import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pytest

from tests.fixture_model import valid_output

ROOT = Path(__file__).resolve().parents[1]
SAMPLE_PATH = ROOT / "examples" / "mistake-diagnosis-case.json"


def sample_case() -> dict[str, Any]:
    return json.loads(SAMPLE_PATH.read_text(encoding="utf-8"))


def envelope(payload: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": "chatcmpl-synthetic",
        "object": "chat.completion",
        "choices": [
            {
                "index": 0,
                "message": {
                    "role": "assistant",
                    "content": json.dumps(payload, ensure_ascii=False),
                },
            }
        ],
    }


class ModelState:
    """Mutable state shared by the synthetic HTTP server and tests."""

    def __init__(self) -> None:
        self.payload: dict[str, Any] = {}
        self.queue: list[dict[str, Any]] = []
        self.status = 200
        self.requests = 0
        self.raw_body: bytes = b""
        self.last_messages: list[dict[str, str]] = []
        self.last_body: dict[str, Any] | None = None
        self.last_headers: dict[str, str] = {}

    def enqueue(self, *payloads: dict[str, Any]) -> None:
        self.queue.extend(payloads)


@pytest.fixture()
def model_state() -> ModelState:
    return ModelState()


def handler_for(model_state: ModelState) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:  # noqa: N802
            length = int(self.headers.get("Content-Length", "0"))
            body = self.rfile.read(length)
            model_state.requests += 1
            model_state.raw_body = body
            model_state.last_headers = dict(self.headers.items())
            try:
                model_state.last_body = json.loads(body.decode("utf-8"))
            except (KeyError, json.JSONDecodeError, UnicodeDecodeError):
                model_state.last_body = None
            try:
                model_state.last_messages = json.loads(body.decode("utf-8"))["messages"]
            except (KeyError, json.JSONDecodeError):
                model_state.last_messages = []
            if model_state.status != 200:
                self.send_response(model_state.status)
                self.end_headers()
                self.wfile.write(b'{"error":"synthetic"}')
                return
            payload = model_state.queue.pop(0) if model_state.queue else model_state.payload
            data = json.dumps(envelope(payload), ensure_ascii=False).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *_args: Any) -> None:
            return

    return Handler


@pytest.fixture()
def model_server(model_state: ModelState) -> Iterator[str]:
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler_for(model_state))
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}"
    finally:
        server.shutdown()
        server.server_close()


@pytest.fixture()
def sample_payload() -> dict[str, Any]:
    from mistake_diagnosis.domain.facts import build_facts

    return valid_output(build_facts(sample_case()))
