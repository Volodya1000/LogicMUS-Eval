"""Synthetic shared fixtures; never call a real provider."""

import hashlib
import json
import threading
import time
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from logicmus_eval.models.llm import DirectReasoningResponse, LLMToZ3Response
from logicmus_eval.runner import openrouter
from logicmus_eval.runner.config import RunConfig


def hashed(value):
    return hashlib.sha256(
        json.dumps(
            value, sort_keys=True, separators=(",", ":"), ensure_ascii=False
        ).encode()
    ).hexdigest()


def hosted_payload():
    schemas = [
        openrouter.strict_schema(m) for m in (DirectReasoningResponse, LLMToZ3Response)
    ]
    capability = {
        "version": "openrouter-capabilities-v1",
        "evidence_kind": "offline-fixture",
        "source": "synthetic-test-fixture",
        "captured_at": "2026-12-01T00:00:00Z",
        "model_id": "test/model-20261201",
        "canonical_slug": "test/model-20261201",
        "endpoint_slug": "fixture/region",
        "endpoint_selection_verified": True,
        "endpoint_pool": ["fixture/region"],
        "supported_parameters": ["max_tokens", "response_format", "reasoning", "seed"],
        "strict_schema_sha256": [hashed(s) for s in schemas],
        "reasoning_efforts": ["low"],
        "response_provider": "Fixture",
    }
    return {
        "config_version": "controlled-hosted-v1",
        "series_manifest": "unused/series.manifest.json",
        "endpoint": "http://127.0.0.1:12345/api/v1",
        "api_key_env": "LOGICMUS_FAKE_KEY",
        "hosted": {"backend": "openrouter", "mode": "offline-fixture", "limits": {}},
        "models": [
            {
                "model_id": capability["model_id"],
                "expected_profile": {},
                "generation": {
                    "max_tokens": 512,
                    "temperature": None,
                    "seed": 42,
                    "reasoning": {"effort": "low"},
                },
                "hosted_profile": {
                    "canonical_slug": capability["canonical_slug"],
                    "revision": None,
                    "endpoint_slug": capability["endpoint_slug"],
                    "capabilities": capability,
                    "capabilities_sha256": hashed(capability),
                },
            }
        ],
        "strategies": ["direct"],
        "request_timeout_seconds": 5.0,
        "retry": {
            "max_attempts": 1,
            "initial_delay_seconds": 0.0,
            "max_delay_seconds": 0.0,
            "transient_errors": [],
        },
        "z3_timeout_seconds": 2.0,
    }


class RecordedRequests(list):
    def __init__(self):
        super().__init__()
        self.methods = []
        self.response_header_bytes = []


def send_fixture_headers(handler, name, values):
    for value in values if isinstance(values, list) else [values]:
        handler.send_header(name, str(value))


@contextmanager
def fake_http(  # pylint: disable=too-many-arguments,too-many-locals
    *,
    status=200,
    payload=None,
    raw=None,
    chunked=False,
    eof=False,
    delay=0.0,
    header_delay=0.0,
    encoding=None,
    transfer_encoding=None,
    declared_length=None,
    huge_header=False,
    huge_status=False,
    trailer=False,
    location=False,
    interrupted_headers=False,
    interrupted_trailer=False,
):
    received = RecordedRequests()
    if raw is None:
        raw = json.dumps(
            payload
            if payload is not None
            else {
                "model": "test/model-20261201",
                "provider": "Fixture",
                "choices": [],
                "usage": None,
            }
        ).encode()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_args):
            pass

        def do_GET(self):  # pylint: disable=invalid-name
            received.methods.append(("GET", self.path))
            self.send_response(200)
            self.end_headers()

        def do_POST(self):  # pylint: disable=invalid-name
            received.methods.append(("POST", self.path))
            received.append(self.rfile.read(int(self.headers["Content-Length"])))
            try:
                time.sleep(header_delay)
                self.send_response(status, "x" * 512 if huge_status else None)
                self.send_header("x-request-id", "fixture-request")
                self.send_header("set-cookie", "must-not-persist")
                self.send_header("Retry-After", "1")
                if location:
                    self.send_header("Location", "/redirect-target")
                if huge_header:
                    self.send_header("X-Large", "x" * 1024)
                if encoding:
                    send_fixture_headers(self, "Content-Encoding", encoding)
                if transfer_encoding is not None:
                    send_fixture_headers(self, "Transfer-Encoding", transfer_encoding)
                if chunked:
                    self.send_header("Transfer-Encoding", "chunked")
                elif not eof:
                    send_fixture_headers(
                        self,
                        "Content-Length",
                        declared_length if declared_length is not None else len(raw),
                    )
                if interrupted_headers:
                    self.wfile.write(b"".join(self._headers_buffer))  # pylint: disable=protected-access
                    self.wfile.flush()
                    return
                received.response_header_bytes.append(
                    sum(map(len, self._headers_buffer)) + 2
                )  # pylint: disable=protected-access
                self.end_headers()
                for offset in range(0, len(raw), 16):
                    time.sleep(delay)
                    part = raw[offset : offset + 16]
                    self.wfile.write(
                        f"{len(part):x}\r\n".encode() + part + b"\r\n"
                        if chunked
                        else part
                    )
                    self.wfile.flush()
                if chunked:
                    self.wfile.write(
                        b"0\r\n"
                        + (b"X-Trailer: " + b"x" * 1024 + b"\r\n" if trailer else b"")
                        + (b"" if interrupted_trailer else b"\r\n")
                    )
            except (BrokenPipeError, ConnectionResetError):
                pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.daemon_threads = True
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}/api/v1/chat/completions", received
    finally:
        server.shutdown()
        server.server_close()
        thread.join(1)


def request_for(url, **limits):
    config = RunConfig.model_validate(hosted_payload())
    hosted = config.hosted.model_copy(deep=True)
    hosted.limits = hosted.limits.model_copy(update=limits)
    return {
        "url": url,
        "body": {
            "model": "test/model-20261201",
            "messages": [{"role": "user", "content": "benign fixture"}],
            "max_tokens": 512,
            "seed": 42,
            "reasoning": {"effort": "low"},
            "stream": False,
            "provider": {
                "only": ["fixture/region"],
                "allow_fallbacks": False,
                "require_parameters": True,
            },
            "response_format": {
                "type": "json_schema",
                "json_schema": {
                    "name": "DirectReasoningResponse",
                    "strict": True,
                    "schema": openrouter.strict_schema(
                        __import__(
                            "logicmus_eval.models.llm",
                            fromlist=["DirectReasoningResponse"],
                        ).DirectReasoningResponse
                    ),
                },
            },
        },
        "hosted": hosted.model_dump(mode="json"),
        "hosted_profile": config.models[0].hosted_profile.model_dump(mode="json"),
        "timeout": 5.0,
        "transport": {
            "automatic_retries": 0,
            "follow_redirects": False,
            "environment_proxies": False,
        },
    }
