"""One explicit OpenAI-compatible HTTP POST. No SDK rewriting or retries."""

import hashlib
import json
import os
import signal
import subprocess
import sys
import tempfile
import threading
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

from pydantic import JsonValue

from logicmus_eval.enums import EvaluationErrorType
from logicmus_eval.models.hosted import (
    HOSTED_RESULT,
    MAX_CREDENTIAL_BYTES,
    MAX_URL_BYTES,
    WORKER_INPUT_BYTES,
    HostedAttemptResult,
    HostedBackend,
    HostedGeneration,
    HostedProfile,
    HostedUsage,
    UnknownReason,
    WireResult,
    WorkerInput,
)
from logicmus_eval.runner.openrouter import (
    bounded_json,
    contains_credential,
    fixture_url,
    json_text,
    object_field,
    observation,
    validate_profile,
    validate_schema,
)

__all__ = ["TransportError", "request_completion", "request_hosted"]


class TransportError(Exception):
    def __init__(
        self, error_type: EvaluationErrorType, response: dict[str, Any] | None = None
    ) -> None:
        super().__init__(f"HTTP request failed: {error_type.value}")
        self.error_type = error_type
        self.response = response


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(  # pylint: disable=too-many-arguments,too-many-positional-arguments
        self, req: Any, fp: Any, code: int, msg: str, headers: Any, newurl: str
    ) -> None:
        return None


def _envelope(data: bytes, status: int, request_id: str | None) -> dict[str, Any]:
    text = data.decode("utf-8", errors="replace")
    try:
        parsed = json.loads(text)
    except ValueError:
        parsed = None
    return {
        **(parsed if isinstance(parsed, dict) else {}),
        "raw_body": text,
        "http_status": status,
        "request_id": request_id,
        "body_json_error": not isinstance(parsed, dict),
    }


def request_completion(
    *,
    url: str,
    body: dict[str, Any],
    timeout: float,
    transport: dict[str, Any],
    api_key: str | None,
) -> dict[str, Any]:
    validate_transport(transport)
    headers = {"Content-Type": "application/json", "Accept": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    request = Request(
        url,
        data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
        headers=headers,
        method="POST",
    )
    # No implicit proxy/env selection, redirect following, retry or prompt mutation.
    opener = build_opener(ProxyHandler({}), NoRedirect())
    try:
        with opener.open(request, timeout=timeout) as response:
            return _envelope(response.read(), 200, response.headers.get("x-request-id"))
    except HTTPError as error:
        envelope = _envelope(
            error.read(), error.code, error.headers.get("x-request-id")
        )
        kind = classify_http_error(error.code, envelope)
        raise TransportError(kind, envelope) from error
    except TimeoutError as error:
        raise TransportError(EvaluationErrorType.API_TIMEOUT) from error
    except URLError as error:
        kind = (
            EvaluationErrorType.API_TIMEOUT
            if isinstance(error.reason, TimeoutError)
            else EvaluationErrorType.API_CONNECTION
        )
        raise TransportError(kind) from error


def classify_http_error(
    status: int, envelope: dict[str, JsonValue]
) -> EvaluationErrorType:
    detail = envelope.get("error")
    code = detail.get("code") if isinstance(detail, dict) else None
    if code in ("context_length_exceeded", "context_window_exceeded"):
        return EvaluationErrorType.CONTEXT_ERROR
    if status == 429:
        return EvaluationErrorType.API_RATE_LIMIT
    if status in {408, 504}:
        return EvaluationErrorType.API_TIMEOUT
    if status in {500, 502, 503}:
        return EvaluationErrorType.API_UNAVAILABLE
    return EvaluationErrorType.API_ERROR


def validate_transport(transport: dict[str, JsonValue]) -> None:
    if transport != {
        "automatic_retries": 0,
        "follow_redirects": False,
        "environment_proxies": False,
    }:
        raise ValueError("Unsupported transport policy")


def validate_request(  # pylint: disable=too-many-boolean-expressions
    url: str,
    body: dict[str, JsonValue],
    backend: HostedBackend,
    profile: HostedProfile,
    api_key: str | None,
) -> str:
    fixture_url(url)
    if (
        sys.platform != "linux"
        or sys.implementation.name != "cpython"
        or sys.version_info[:2] != (3, 13)
    ):
        raise ValueError("Hosted bounded HTTP is verified only on Linux CPython 3.13")
    if set(body) - {
        "model",
        "messages",
        "response_format",
        "stream",
        "provider",
        "max_tokens",
        "temperature",
        "top_p",
        "seed",
        "reasoning",
    }:
        raise ValueError("Unsupported hosted request fields")
    if len(url.encode()) > MAX_URL_BYTES or (
        api_key is not None and len(api_key.encode()) > MAX_CREDENTIAL_BYTES
    ):
        raise ValueError("Hosted URL/credential exceeds byte cap")
    if api_key and contains_credential(body, api_key):
        raise ValueError("Credential occurs in persistable request")
    sent_fields = set(body) & {
        "max_tokens",
        "temperature",
        "top_p",
        "seed",
        "reasoning",
        "response_format",
    }
    if not sent_fields <= set(profile.capabilities.supported_parameters):
        raise ValueError("Unsupported or unknown hosted parameter on wire")
    if any(body[field] is None for field in sent_fields):
        raise ValueError("Explicit wire null is forbidden; use config omission")
    generation = HostedGeneration.model_validate(
        {
            "temperature": None,
            **{
                key: value
                for key, value in body.items()
                if key in {"max_tokens", "temperature", "top_p", "seed", "reasoning"}
            },
        }
    )
    model = body.get("model")
    if not isinstance(model, str):
        raise ValueError("Single exact model required")  # noqa: TRY004
    validate_profile(model, profile, generation)
    provider = object_field(body.get("provider"))
    if (
        provider.get("allow_fallbacks") is not False
        or provider.get("require_parameters") is not True
        or provider
        != {
            "only": [profile.endpoint_slug],
            "allow_fallbacks": False,
            "require_parameters": True,
        }
        or body.get("stream") is not False
    ):
        raise ValueError("Unsupported routing/stream policy")
    response_format = object_field(body.get("response_format"))
    schema = object_field(response_format.get("json_schema"))
    if (
        set(response_format) != {"type", "json_schema"}
        or response_format.get("type") != "json_schema"
        or set(schema) != {"name", "schema", "strict"}
        or schema.get("strict") is not True
    ):
        raise ValueError("Strict JSON schema required")
    validate_schema(profile, object_field(schema.get("schema")))
    messages = body.get("messages")
    if (
        not isinstance(messages, list)
        or len(messages) != 1
        or not isinstance(messages[0], dict)
        or set(messages[0]) != {"role", "content"}
        or messages[0].get("role") != "user"
        or not isinstance(messages[0].get("content"), str)
    ):
        raise ValueError("Exact production user message required")
    sent = json_text(body)
    if len(sent.encode()) > backend.limits.request_bytes:
        raise ValueError("Request exceeds byte cap")
    if api_key and (api_key in sent or api_key in url):
        raise ValueError("Credential occurs in persistable request")
    return sent


def _cleanup_http_worker(
    process: subprocess.Popen[bytes], communication: threading.Thread, seconds: float
) -> Literal["reaped", "failed"]:
    """A done communication thread is not proof that its child was waited for."""
    deadline = time.monotonic() + seconds
    failed = False
    if sys.platform == "linux" and process.poll() is None:
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        except OSError:
            failed = True
    try:
        process.wait(timeout=max(0.0, deadline - time.monotonic()))
    except (OSError, subprocess.TimeoutExpired):
        failed = True
    if communication.ident is not None:
        communication.join(max(0.0, deadline - time.monotonic()))
    if communication.is_alive() or process.returncode is None:
        return "failed"
    if process.stdin is not None and not process.stdin.closed:
        try:
            process.stdin.close()
        except OSError:
            failed = True
    return "failed" if failed else "reaped"


def request_hosted(  # pylint: disable=too-many-arguments,too-many-locals,too-many-statements,too-many-branches
    *,
    url: str,
    body: dict[str, JsonValue],
    timeout: float,
    transport: dict[str, JsonValue],
    hosted: dict[str, JsonValue],
    hosted_profile: dict[str, JsonValue],
    api_key: str | None,
    cancel: threading.Event | None = None,
) -> HostedAttemptResult:
    del (
        timeout
    )  # Explicit hosted total/connect/read fields govern v1; identity retains both.
    validate_transport(transport)
    backend = HostedBackend.model_validate(hosted)
    profile = HostedProfile.model_validate(hosted_profile)
    sent = validate_request(url, body, backend, profile, api_key)
    limits = backend.limits
    started_at = datetime.now(UTC).isoformat()
    started = time.monotonic()
    deadline = started + limits.http_total_deadline_seconds
    reason: UnknownReason | None = None
    wire = WireResult()
    cleanup: Literal["reaped", "failed"] = "failed"
    with tempfile.TemporaryDirectory(prefix="logicmus-http-") as temporary:
        output = Path(temporary) / "response.json"
        incoming = (
            WorkerInput(url=url, sent_body=sent, api_key=api_key, limits=limits)
            .model_dump_json()
            .encode()
        )
        if len(incoming) > WORKER_INPUT_BYTES:
            raise ValueError("Hosted IPC frame exceeds byte cap")
        process = subprocess.Popen(  # pylint: disable=consider-using-with
            [
                sys.executable,
                "-m",
                "logicmus_eval.runner.hosted_http_worker",
                str(output),
            ],
            stdin=subprocess.PIPE,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
        done, failed = threading.Event(), threading.Event()

        def communicate_once() -> None:
            try:
                process.communicate(incoming)
            except (OSError, ValueError):
                failed.set()
            finally:
                done.set()

        # Exactly one communication call owns stdin progress and closes the pipe.
        # The supervisor cancels the underlying process, then bounds thread/reap cleanup.
        communication = threading.Thread(target=communicate_once, daemon=True)
        try:
            communication.start()
            while not done.is_set():
                remaining = deadline - time.monotonic()
                if cancel is not None and cancel.is_set():
                    reason = "cancelled"
                    break
                if remaining <= 0:
                    reason = "deadline_exceeded"
                    break
                done.wait(min(remaining, 0.05))
        finally:
            cleanup = _cleanup_http_worker(
                process, communication, limits.cleanup_deadline_seconds
            )
        if failed.is_set() and reason is None:
            reason = "io_error"
        if output.exists():
            # Trusted worker output has a finite cap including JSON escaping overhead.
            cap = (
                6 * max(limits.success_bytes, limits.error_bytes)
                + 6 * limits.header_bytes
                + 8192
            )
            with output.open("rb") as stream:
                result_bytes = stream.read(cap + 1)
            if len(result_bytes) <= cap:
                wire = WireResult.model_validate_json(result_bytes)
        if reason is None and time.monotonic() > deadline:
            reason = "deadline_exceeded"
    if cleanup == "failed" or (reason is None and process.returncode != 0):
        reason = "io_error"
    if reason is not None:
        wire.reason = reason
    if wire.reason is not None:
        wire.incomplete = True
    elif wire.status is None or wire.incomplete:
        wire.reason = "incomplete" if wire.status is not None else "io_error"
        wire.incomplete = True
    envelope: dict[str, JsonValue] = {}
    if not wire.incomplete:
        try:
            envelope = bounded_json(wire.prefix, limits.json_depth, limits.json_nodes)
        except ValueError:
            # Complete malformed JSON remains a processing error with a bounded body.
            envelope = {"body_json_error": True}
    envelope.update(
        {
            "raw_body": wire.prefix,
            "http_status": wire.status,
            "request_id": wire.headers.get("x-request-id"),
        }
    )
    observed = observation(body, profile, envelope)
    usage: HostedUsage = observed.usage
    result = {
        "kind": "transport_unknown"
        if wire.reason
        else (
            "success"
            if wire.status is not None and 200 <= wire.status < 300
            else "http_error"
        ),
        "sent_body": sent,
        "sent_body_sha256": hashlib.sha256(sent.encode()).hexdigest(),
        "sanitized_url": url,
        "started_at": started_at,
        "finished_at": datetime.now(UTC).isoformat(),
        "elapsed_seconds": time.monotonic() - started,
        "deadline_seconds": limits.http_total_deadline_seconds,
        "cleanup": cleanup,
        "observed_bytes": wire.observed_bytes,
        "incomplete": wire.incomplete,
        "sanitized_prefix": wire.prefix,
        "response_sha256": None
        if wire.incomplete
        else hashlib.sha256(wire.prefix.encode()).hexdigest(),
        "headers": wire.headers,
        "observation": observed.model_dump(mode="json"),
        "envelope": envelope,
        "charging": "reported" if usage.cost is not None else "unknown",
        "http_status": wire.status,
    }
    if wire.reason:
        result["reason"] = wire.reason
    return HOSTED_RESULT.validate_python(result)
