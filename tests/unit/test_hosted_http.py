"""Benign loopback HTTP with bounded synthetic responses only."""

import hashlib
import io
import json
import threading
import time

import pytest

from logicmus_eval.models.hosted import HOSTED_RESULT, HttpLimits
from logicmus_eval.models.llm import LLMToZ3Response
from logicmus_eval.runner import hosted_http_worker, transport
from logicmus_eval.runner.openrouter import strict_schema
from logicmus_eval.runner.transport import request_hosted
from tests.hosted_fixtures import fake_http, request_for


@pytest.mark.parametrize("framing", [{}, {"chunked": True}, {"eof": True}])
def test_exact_bytes_unknown_usage_and_no_redirect_retry(framing):
    with fake_http(**framing) as (url, received):
        request = request_for(url)
        result = request_hosted(**request, api_key="FAKE_ONLY_KEY")
    assert result.kind == "success"
    assert received == [result.sent_body.encode()]
    assert result.sent_body_sha256 == hashlib.sha256(received[0]).hexdigest()
    assert result.observation.usage.cost is None
    assert result.charging == "unknown"
    assert result.observation.observed_endpoint is None
    assert result.response_sha256 is not None
    assert "set-cookie" not in result.headers
    assert result.cleanup == "reaped"


@pytest.mark.parametrize("status", [200, 429, 503, 302])
@pytest.mark.parametrize("chunked", [False, True])
def test_body_limit_plus_one_is_indeterminate(status, chunked):
    with fake_http(status=status, raw=b"x" * 65, chunked=chunked) as (url, received):
        result = request_hosted(
            **request_for(url, success_bytes=64, error_bytes=64, chunk_bytes=16),
            api_key=None,
        )
    assert len(received) == 1
    assert result.kind == "transport_unknown"
    assert result.reason == "response_too_large"
    assert result.observed_bytes == 65
    assert len(result.sanitized_prefix) <= 64
    assert result.incomplete is True
    assert result.response_sha256 is None
    assert result.charging == "unknown"


@pytest.mark.parametrize("status", [429, 503, 302])
def test_complete_errors_are_one_attempt(status):
    with fake_http(status=status, raw=b'{"error":{"code":"fixture"}}') as (
        url,
        received,
    ):
        result = request_hosted(**request_for(url), api_key=None)
    assert result.kind == "http_error"
    assert result.http_status == status
    assert len(received) == 1
    assert result.charging == "unknown"


@pytest.mark.parametrize(
    "mode",
    ["headers", "body", "chunked", "partial", "compressed", "header_limit", "cancel"],
)
def test_finite_io_and_cleanup(mode):
    options = {"raw": b"x" * 160}
    limits = {
        "http_total_deadline_seconds": 0.5,
        "cleanup_deadline_seconds": 0.5,
        "read_timeout_seconds": 2.0,
    }
    expected = "deadline_exceeded"
    cancel = threading.Event()
    if mode == "headers":
        options["header_delay"] = 1.0
    elif mode in {"body", "chunked", "cancel"}:
        options["delay"] = 0.15
        options["chunked"] = mode == "chunked"
    elif mode == "partial":
        options["declared_length"] = 200
        expected = "incomplete"
    elif mode == "compressed":
        options["encoding"] = "gzip"
        expected = "unsupported_compression"
    elif mode == "header_limit":
        options["huge_header"] = True
        limits["header_bytes"] = 512
        expected = "headers_too_large"
    if mode == "cancel":
        timer = threading.Timer(0.35, cancel.set)
        timer.start()
        expected = "cancelled"
    with fake_http(**options) as (url, received):
        start = time.monotonic()
        result = request_hosted(
            **request_for(url, **limits), api_key=None, cancel=cancel
        )
        elapsed = time.monotonic() - start
    assert result.kind == "transport_unknown"
    assert result.reason == expected
    assert result.cleanup == "reaped"
    assert elapsed < 1.2
    assert len(received) == 1


def test_redaction_precedes_all_persistence_and_preserves_zero_cost():
    key = "FAKE_ONLY_KEY"
    payload = {
        "model": "test/model-20261201",
        "provider": key,
        "id": "gen-fixture",
        "authorization": key,
        key: key,
        "choices": [
            {
                "finish_reason": "stop",
                "native_finish_reason": "stop",
                "message": {"content": key},
            }
        ],
        "usage": {
            "cost": 0,
            "total_tokens": 0,
            "cost_details": {"upstream_inference_cost": None},
        },
    }
    with fake_http(payload=payload) as (url, _received):
        result = request_hosted(**request_for(url), api_key=key)
    assert key not in result.model_dump_json()
    assert "must-not-persist" not in result.model_dump_json()
    assert result.observation.usage.cost == "0"
    assert result.observation.usage.total_tokens == 0
    assert result.charging == "reported"


@pytest.mark.parametrize(
    "field", ["provider", "stream", "plugins", "temperature", "model"]
)
def test_invalid_request_is_rejected_before_http(field):
    with fake_http() as (url, received):
        request = request_for(url)
        request["body"][field] = (
            {"only": ["fixture"], "allow_fallbacks": True}
            if field == "provider"
            else True
        )
        with pytest.raises(ValueError):
            request_hosted(**request, api_key=None)
    assert not received


@pytest.mark.parametrize(
    "limit,raw",
    [("json_depth", b'{"a":{"b":{"c":1}}}'), ("json_nodes", b'{"a":[1,2,3,4,5]}')],
)
def test_json_structure_limits_are_enforced(limit, raw):
    with fake_http(raw=raw) as (url, _received):
        result = request_hosted(**request_for(url, **{limit: 2}), api_key=None)
    assert result.envelope["body_json_error"] is True


def test_request_byte_cap_rejected_before_send():
    with fake_http() as (url, received):
        with pytest.raises(ValueError, match="byte cap"):
            request_hosted(**request_for(url, request_bytes=10), api_key=None)
        assert not received


@pytest.mark.parametrize(
    "framing", [{"huge_status": True}, {"chunked": True, "trailer": True}]
)
def test_status_line_and_chunk_trailers_share_header_cap(framing):
    with fake_http(raw=b"{}", **framing) as (url, received):
        result = request_hosted(**request_for(url, header_bytes=512), api_key=None)
    assert len(received) == 1
    assert result.kind == "transport_unknown"
    assert result.reason == "headers_too_large"


def test_reported_decimal_cost_preserves_wire_precision():
    raw = (
        b'{"model":"test/model-20261201",'
        b'"usage":{"cost":0.1234567890123456789012345},"choices":[]}'
    )
    with fake_http(raw=raw) as (url, _received):
        result = request_hosted(**request_for(url), api_key=None)
    assert result.observation.usage.cost == "0.1234567890123456789012345"


def test_large_benign_request_crosses_pipe_and_json_ipc_expansion():
    with fake_http() as (url, received):
        request = request_for(url, http_total_deadline_seconds=5.0)
        request["body"]["messages"][0]["content"] = '"' * 3_000_000
        result = request_hosted(**request, api_key=None)
    assert result.kind == "success"
    assert len(received) == 1
    assert received[0] == result.sent_body.encode()
    assert len(received[0]) > 5 * 1024 * 1024


def test_ambiguous_json_is_not_preserved_as_raw_text():
    raw = b'{"model":"test/model-20261201","notice":"first","notice":"second","choices":[]}'
    with fake_http(raw=raw) as (url, _received):
        result = request_hosted(**request_for(url), api_key="FAKE_ONLY_KEY")
    assert result.envelope.get("body_json_error") is True
    assert "first" not in result.sanitized_prefix
    assert "second" not in result.sanitized_prefix


def test_wire_null_cannot_bypass_unsupported_parameter_check():
    with fake_http() as (url, received):
        request = request_for(url)
        request["body"]["temperature"] = None
        with pytest.raises(ValueError, match="Unsupported|unknown"):
            request_hosted(**request, api_key=None)
        assert not received


def test_observed_endpoint_and_cost_details_are_exact():
    raw = (
        b'{"model":"test/model-20261201","provider_endpoint":"fixture/region",'
        b'"choices":[],"usage":{"cost":0,"cost_details":'
        b'{"upstream_inference_cost":0.123456789012345678901}}}'
    )
    with fake_http(raw=raw) as (url, _received):
        result = request_hosted(**request_for(url), api_key=None)
    assert result.observation.observed_endpoint == "fixture/region"
    assert (
        result.observation.usage.cost_details["upstream_inference_cost"]
        == "0.123456789012345678901"
    )


@pytest.mark.parametrize("status", [200, 429])
def test_z3_response_records_are_inert_synthetic_fixtures(status):
    content = json.dumps(
        {"reasoning": "synthetic fixture", "python_z3_code": "fixture-only"}
    )
    payload = {
        "model": "test/model-20261201",
        "choices": [{"finish_reason": "stop", "message": {"content": content}}],
    }
    with fake_http(status=status, payload=payload) as (url, received):
        request = request_for(url)
        request["body"]["response_format"]["json_schema"] = {
            "name": "LLMToZ3Response",
            "strict": True,
            "schema": strict_schema(LLMToZ3Response),
        }
        result = request_hosted(**request, api_key=None)
    assert len(received) == 1
    assert result.kind == ("success" if status == 200 else "http_error")
    assert HOSTED_RESULT.validate_json(result.model_dump_json()) == result
    assert (
        json.loads(result.envelope["choices"][0]["message"]["content"])[
            "python_z3_code"
        ]
        == "fixture-only"
    )


def test_nonfinite_json_body_is_a_saved_processing_error():
    with fake_http(raw=b'{"usage":{"cost":NaN},"choices":[]}') as (url, _received):
        result = request_hosted(**request_for(url), api_key=None)
    assert result.kind == "success"
    assert result.envelope["body_json_error"] is True
    assert result.charging == "unknown"


def test_structured_content_is_sanitized_before_envelope_output():
    content = {
        "reasoning": "benign fixture",
        "is_sat": True,
        "conflict_core": [],
        "authorization": "STRUCTURED_PLACEHOLDER",
        "nested": {"cookie": "COOKIE_PLACEHOLDER"},
    }
    payload = {
        "model": "test/model-20261201",
        "choices": [{"message": {"content": json.dumps(content)}}],
    }
    with fake_http(payload=payload) as (url, _received):
        result = request_hosted(**request_for(url), api_key=None)
    assert "STRUCTURED_PLACEHOLDER" not in result.model_dump_json()
    assert "COOKIE_PLACEHOLDER" not in result.model_dump_json()
    assert (
        json.loads(result.envelope["choices"][0]["message"]["content"])["reasoning"]
        == "benign fixture"
    )


@pytest.mark.parametrize("parameter", ["seed", "reasoning"])
def test_supported_wire_null_is_rejected_before_post(parameter):
    with fake_http() as (url, received):
        request = request_for(url)
        request["body"][parameter] = None
        with pytest.raises(ValueError, match="null|omission"):
            request_hosted(**request, api_key=None)
        assert not received


def test_complete_chunk_framing_budget_includes_data_delimiters():
    raw = b" " * 30 + b"{}"  # Two ordinary 16-byte data chunks.
    with fake_http(raw=raw, chunked=True) as (url, received):
        first = request_hosted(**request_for(url), api_key=None)
    assert first.kind == "success"
    # Two size lines (4 bytes each), two CRLF data delimiters, final 0 line and trailer terminator.
    exact = received.response_header_bytes[0] + 8 + 4 + 3 + 2
    for limit, expected in ((exact, "success"), (exact - 1, "transport_unknown")):
        with fake_http(raw=raw, chunked=True) as (url, _received):
            result = request_hosted(
                **request_for(url, header_bytes=limit), api_key=None
            )
        assert result.kind == expected
        if expected == "transport_unknown":
            assert result.reason == "headers_too_large"


def test_communication_exception_still_requires_actual_reaping(monkeypatch):
    actual_popen = transport.subprocess.Popen
    children = []

    def launch(*args, **kwargs):
        child = actual_popen(*args, **kwargs)  # pylint: disable=consider-using-with

        def unavailable(*_args, **_kwargs):
            raise OSError("controllable communication fixture")

        monkeypatch.setattr(child, "communicate", unavailable)
        children.append(child)
        return child

    monkeypatch.setattr(transport.subprocess, "Popen", launch)
    try:
        with fake_http() as (url, received):
            result = request_hosted(
                **request_for(url, cleanup_deadline_seconds=0.5), api_key=None
            )
        assert result.kind == "transport_unknown"
        assert result.cleanup == "reaped"
        assert children[0].returncode is not None
        assert not received
    finally:
        for child in children:
            if child.poll() is None:
                child.kill()
            child.wait(timeout=1)


def test_unconfirmed_reap_is_reported_as_failed_cleanup(monkeypatch):
    actual_popen = transport.subprocess.Popen
    children, waits = [], []

    def launch(*args, **kwargs):
        child = actual_popen(*args, **kwargs)  # pylint: disable=consider-using-with
        original_wait = child.wait

        def communication_error(*_args, **_kwargs):
            raise OSError("controllable communication fixture")

        def unavailable_wait(timeout=None):
            waits.append(timeout)
            raise transport.subprocess.TimeoutExpired("trusted fixture", timeout)

        monkeypatch.setattr(child, "communicate", communication_error)
        monkeypatch.setattr(child, "wait", unavailable_wait)
        children.append((child, original_wait))
        return child

    monkeypatch.setattr(transport.subprocess, "Popen", launch)
    try:
        with fake_http() as (url, _received):
            result = request_hosted(
                **request_for(url, cleanup_deadline_seconds=0.5), api_key=None
            )
        assert result.kind == "transport_unknown"
        assert result.cleanup == "failed"
        assert result.charging == "unknown"
        assert waits and 0 <= waits[0] <= 0.5
    finally:
        for child, wait in children:
            if child.poll() is None:
                child.kill()
            wait(timeout=1)


def test_total_deadline_interrupts_blocked_input_pipe(monkeypatch):
    actual_popen = transport.subprocess.Popen
    children = []

    def launch(_command, **kwargs):
        # Trusted benign harness deliberately does not consume stdin.
        child = actual_popen(  # pylint: disable=consider-using-with
            [transport.sys.executable, "-c", "import time; time.sleep(5)"], **kwargs
        )
        children.append(child)
        return child

    monkeypatch.setattr(transport.subprocess, "Popen", launch)
    try:
        with fake_http() as (url, received):
            request = request_for(
                url, http_total_deadline_seconds=0.4, cleanup_deadline_seconds=0.4
            )
            request["body"]["messages"][0]["content"] = "benign fixture " * 20000
            started = time.monotonic()
            result = request_hosted(**request, api_key=None)
            elapsed = time.monotonic() - started
        assert result.kind == "transport_unknown"
        assert result.reason == "deadline_exceeded"
        assert result.cleanup == "reaped"
        assert elapsed < 1.2
        assert children[0].returncode is not None
        assert not received
    finally:
        for child in children:
            if child.poll() is None:
                child.kill()
            child.wait(timeout=1)


@pytest.mark.parametrize(
    "interruption",
    [
        {"interrupted_headers": True, "eof": True},
        {"interrupted_trailer": True, "chunked": True},
    ],
)
def test_partial_framing_never_gets_complete_response_hash(interruption):
    with fake_http(raw=b"{}", **interruption) as (url, received):
        result = request_hosted(**request_for(url), api_key=None)
    assert len(received) == 1
    assert result.kind == "transport_unknown"
    assert result.reason == "incomplete"
    assert result.incomplete is True
    assert result.response_sha256 is None
    assert result.charging == "unknown"


def test_selected_http_response_reader_does_not_read_ahead():

    factory = getattr(hosted_http_worker, "ExactReader", None)
    assert factory is not None
    raw = io.BytesIO(b"H: v\r\nBODY")
    with factory(raw) as reader:
        assert reader.readline(6) == b"H: v\r\n"
        assert raw.tell() == 6
        assert reader.read1(2) == b"BO"
        assert raw.tell() == 8
        assert reader.read(1) == b"D"
        assert raw.tell() == 9


def test_incomplete_progress_record_stays_unknown_after_worker_completion(monkeypatch):
    # A benign typed checkpoint, not a full response, is all the supervisor observed.
    monkeypatch.setattr(
        transport.WireResult,
        "model_validate_json",
        classmethod(lambda _cls, _data: transport.WireResult(status=200)),
    )
    with fake_http() as (url, received):
        result = request_hosted(**request_for(url), api_key=None)
    assert len(received) == 1
    assert result.kind == "transport_unknown"
    assert result.reason == "incomplete"
    assert result.cleanup == "reaped"
    assert result.response_sha256 is None
    assert result.charging == "unknown"


@pytest.mark.parametrize(
    "name,value", [("allow_fallbacks", 0), ("require_parameters", 1)]
)
def test_routing_flags_require_json_booleans_before_post(name, value):
    with fake_http() as (url, received):
        request = request_for(url)
        request["body"]["provider"][name] = value
        with pytest.raises(ValueError, match="routing"):
            request_hosted(**request, api_key=None)
        assert not received


def test_controlled_decode_failure_stays_an_opaque_processing_error():
    class DecodeFailure(bytes):
        def decode(self, encoding="utf-8", errors="strict"):
            assert encoding == "utf-8"
            if errors == "replace":
                return "{}"
            raise UnicodeDecodeError(encoding, b"fixture", 0, 1, "controlled fixture")

    assert (
        hosted_http_worker.sanitized_body(DecodeFailure(b"fixture"), None, HttpLimits())
        == hosted_http_worker.BODY_OPAQUE
    )


def test_masking_preserves_outer_number_types_and_exact_monetary_tokens():
    raw = (
        b'{"provider":1.25,"metadata":{"measurement":2.75},'
        b'"authorization":"PLACEHOLDER","choices":[],"usage":'
        b'{"cost":0.1234567890123456789012345,"cost_details":'
        b'{"upstream_inference_cost":0.123456789012345678901}}}'
    )
    with fake_http(raw=raw) as (url, received):
        result = request_hosted(**request_for(url), api_key=None)
    assert len(received) == 1
    assert "PLACEHOLDER" not in result.model_dump_json()
    assert result.envelope["provider"] == 1.25
    assert result.envelope["metadata"]["measurement"] == 2.75
    assert result.observation.observed_provider is None
    assert result.observation.usage.cost == "0.1234567890123456789012345"
    assert (
        result.observation.usage.cost_details["upstream_inference_cost"]
        == "0.123456789012345678901"
    )


def test_returned_informational_status_is_not_a_final_response():
    with fake_http(status=103, raw=b"", eof=True) as (url, received):
        result = request_hosted(**request_for(url), api_key=None)
    assert len(received) == 1
    assert result.kind == "transport_unknown"
    assert result.reason == "incomplete"
    assert result.incomplete is True
    assert result.response_sha256 is None
    assert result.charging == "unknown"


@pytest.mark.parametrize("codings", [["gzip"], ["gzip, chunked"], ["chunked", "gzip"]])
def test_unsupported_transfer_metadata_is_unknown_before_body_read(codings):
    with fake_http(raw=b"{}", eof=True, transfer_encoding=codings) as (url, received):
        result = request_hosted(**request_for(url), api_key=None)
    assert len(received) == 1
    assert result.kind == "transport_unknown"
    assert result.reason == "unsupported_compression"
    assert result.incomplete is True
    assert result.observed_bytes == 0
    assert result.response_sha256 is None
    assert result.charging == "unknown"


def test_all_content_coding_metadata_is_checked_before_body_read():
    with fake_http(raw=b"{}", encoding=["identity", "gzip"]) as (url, received):
        result = request_hosted(**request_for(url), api_key=None)
    assert len(received) == 1
    assert result.kind == "transport_unknown"
    assert result.reason == "unsupported_compression"
    assert result.incomplete is True
    assert result.observed_bytes == 0
    assert result.response_sha256 is None
    assert result.charging == "unknown"


def test_repeated_equal_length_metadata_is_refused_before_body_read():
    with fake_http(raw=b"{}", declared_length=[2, 2]) as (url, received):
        result = request_hosted(**request_for(url), api_key=None)
    assert len(received) == 1
    assert result.kind == "transport_unknown"
    assert result.incomplete is True
    assert result.observed_bytes == 0
    assert result.response_sha256 is None
    assert result.charging == "unknown"


def test_only_one_length_or_transfer_framing_is_supported():
    headers = hosted_http_worker.http.client.HTTPMessage()
    headers["Content-Length"] = "2"
    headers["Transfer-Encoding"] = "chunked"
    with pytest.raises(ValueError, match="framing"):
        hosted_http_worker.response_length(headers)


def test_worker_error_cannot_retain_a_complete_checkpoint(monkeypatch):
    checkpoint = transport.WireResult(
        status=200, incomplete=False, reason="io_error", prefix='{"usage":{"cost":0}}'
    )
    monkeypatch.setattr(
        transport.WireResult,
        "model_validate_json",
        classmethod(lambda _cls, _data: checkpoint),
    )
    with fake_http() as (url, received):
        result = request_hosted(**request_for(url), api_key=None)
    assert len(received) == 1
    assert result.kind == "transport_unknown"
    assert result.incomplete is True
    assert result.response_sha256 is None
    assert result.charging == "unknown"


def test_nonzero_worker_exit_cannot_confirm_a_complete_checkpoint(monkeypatch):
    actual_popen = transport.subprocess.Popen

    def launch(*args, **kwargs):
        child = actual_popen(*args, **kwargs)  # pylint: disable=consider-using-with
        communicate = child.communicate

        def completed_with_error(*_args, **_kwargs):
            output = communicate(*_args, **_kwargs)
            child.returncode = (
                1  # Controlled completion status, after actual wait/reap.
            )
            return output

        monkeypatch.setattr(child, "communicate", completed_with_error)
        return child

    monkeypatch.setattr(transport.subprocess, "Popen", launch)
    with fake_http() as (url, received):
        result = request_hosted(**request_for(url), api_key=None)
    assert len(received) == 1
    assert result.cleanup == "reaped"
    assert result.kind == "transport_unknown"
    assert result.incomplete is True
    assert result.response_sha256 is None
    assert result.charging == "unknown"


@pytest.mark.parametrize("token", [b"0xa", b"+a", b"1_0", b" a"])
def test_http_chunk_metadata_requires_hex_digits(token):
    with pytest.raises(ValueError, match="chunk"):
        hosted_http_worker.chunk_length(token)


@pytest.mark.parametrize("token", ["+200", "0200", "600"])
def test_http_status_metadata_requires_three_supported_ascii_digits(token):
    with pytest.raises(ValueError, match="status"):
        hosted_http_worker.response_status("HTTP/1.1", token)


def test_http_version_metadata_requires_a_supported_version():
    with pytest.raises(ValueError, match="status"):
        hosted_http_worker.response_status("HTTP/1.2", "200")


def test_ordinary_http_numeric_metadata_and_extensions_remain_supported():
    assert hosted_http_worker.response_status("HTTP/1.0", "200") == 200
    assert hosted_http_worker.response_status("HTTP/1.1", "599") == 599
    assert hosted_http_worker.chunk_length(b"a;fixture=yes") == 10
    assert hosted_http_worker.chunk_length(b"0;fixture=yes") == 0
    assert hosted_http_worker.chunk_length(b"F") == 15


@pytest.mark.parametrize(
    "line", [b"Fixture-Label\r\n", b" X-Fixture: value\r\n", b"X Fixture: value\r\n"]
)
def test_http_field_metadata_cannot_use_recovery_parsing(line):
    with pytest.raises(ValueError, match="field"):
        hosted_http_worker.validate_header_field(line)


def test_ordinary_http_field_metadata_is_supported():
    hosted_http_worker.validate_header_field(b"Content-Length: 2\r\n")
    hosted_http_worker.validate_header_field(b"X-Fixture: value\tvalue\r\n")


@pytest.mark.parametrize(
    "charging,cost", [("reported", None), ("unknown", "0"), ("reported", "0")]
)
def test_unknown_attempt_typed_record_cannot_claim_reported_cost(charging, cost):
    with fake_http(raw=b"x" * 65) as (url, _received):
        result = request_hosted(**request_for(url, success_bytes=64), api_key=None)
    assert result.kind == "transport_unknown"
    record = result.model_dump(mode="json")
    record["charging"] = charging
    record["observation"]["usage"]["cost"] = cost
    with pytest.raises(ValueError):
        HOSTED_RESULT.validate_python(record)
