"""Trusted, one-attempt urllib worker. Never evaluates returned model code."""

import http.client
import io
import os
import re
import sys
from collections.abc import Callable
from pathlib import Path
from socket import socket
from typing import IO, BinaryIO, Protocol, cast
from urllib.error import HTTPError, URLError
from urllib.request import (
    HTTPHandler,
    HTTPRedirectHandler,
    ProxyHandler,
    Request,
    build_opener,
)

from logicmus_eval.models.hosted import (
    ALLOWED_RESPONSE_HEADERS,
    WORKER_INPUT_BYTES,
    HttpLimits,
    WireResult,
    WorkerInput,
)
from logicmus_eval.runner.openrouter import (
    bounded_json,
    fixture_url,
    json_text_with_numbers,
    sanitize,
    sanitize_response,
)


class RawReader(Protocol):
    def read(self, size: int, /) -> bytes | None: ...
    def close(self) -> None: ...


class ExactReader(io.RawIOBase):
    """No read-ahead: every raw read is bounded by its caller's remaining bytes."""

    def __init__(self, raw: RawReader) -> None:
        self.raw = raw

    def read1(self, size: int = -1) -> bytes:
        if size < 0:
            raise ValueError("Unbounded HTTP read is forbidden")
        part = self.raw.read(size)
        if part is None:
            raise OSError("Socket read did not confirm data or EOF")
        return part

    def read(self, size: int = -1) -> bytes:
        if size < 0:
            raise ValueError("Unbounded HTTP read is forbidden")
        result = bytearray()
        while len(result) < size:
            part = self.read1(size - len(result))
            if not part:
                break
            result.extend(part)
        return bytes(result)

    def readline(self, size: int | None = -1) -> bytes:
        if size is None or size < 0:
            raise ValueError("Unbounded HTTP line read is forbidden")
        result = bytearray()
        while len(result) < size:
            part = self.read1(1)
            if not part:
                break
            result.extend(part)
            if part == b"\n":
                break
        return bytes(result)

    def close(self) -> None:
        try:
            self.raw.close()
        finally:
            super().close()


class ResponseStream(Protocol):
    fp: ExactReader | None


class ExactHTTPResponse(http.client.HTTPResponse):
    def __init__(
        self,
        sock: socket,
        debuglevel: int = 0,
        method: str | None = None,
        url: str | None = None,
    ) -> None:
        super().__init__(sock, debuglevel=debuglevel, method=method, url=url)
        buffered = self.fp
        # Replace the untouched default BufferedReader before begin() reads anything.
        cast(ResponseStream, self).fp = ExactReader(sock.makefile("rb", buffering=0))
        if buffered is not None:
            buffered.close()


class ExactHTTPConnection(http.client.HTTPConnection):
    response_class = ExactHTTPResponse


class ExactHTTPHandler(HTTPHandler):
    def http_open(self, req: Request) -> http.client.HTTPResponse:
        return self.do_open(ExactHTTPConnection, req)


class HeaderParser(Protocol):
    _read_headers: Callable[[BinaryIO], list[bytes]]


class ResponseParser(Protocol):
    _read_status: Callable[[http.client.HTTPResponse], tuple[str, int, str]]
    _read_next_chunk_size: Callable[[http.client.HTTPResponse], int]
    _read_and_discard_trailer: Callable[[http.client.HTTPResponse], None]
    _get_chunk_left: Callable[[http.client.HTTPResponse], int | None]


class SocketReader(Protocol):
    _sock: socket


class BufferedSocket(Protocol):
    raw: SocketReader


class HeaderLimit(Exception):
    pass


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(  # pylint: disable=too-many-arguments,too-many-positional-arguments
        self,
        req: Request,
        fp: IO[bytes],
        code: int,
        msg: str,
        headers: http.client.HTTPMessage,
        newurl: str,
    ) -> None:
        return None


def validate_header_field(line: bytes) -> None:
    if (
        re.fullmatch(rb"[!#$%&'*+\-.^_`|~0-9A-Za-z]+:[\t\x20-\x7e\x80-\xff]*\r\n", line)
        is None
    ):
        raise ValueError("Invalid or unsupported HTTP field line")


def response_status(version: str, token: str) -> int:
    if (
        version not in {"HTTP/1.0", "HTTP/1.1"}
        or re.fullmatch(r"[1-5][0-9]{2}", token) is None
    ):
        raise ValueError("Invalid or unsupported HTTP status/version")
    return int(token)


def chunk_length(metadata: bytes) -> int:
    token = metadata.split(b";", 1)[0]
    if re.fullmatch(rb"[0-9A-Fa-f]+", token) is None:
        raise ValueError("Invalid chunk size token")
    return int(token, 16)


def response_length(headers: http.client.HTTPMessage) -> int | None:
    lengths = headers.get_all("Content-Length")
    if not lengths:
        return None
    if (
        len(lengths) != 1
        or headers.get_all("Transfer-Encoding") is not None
        or re.fullmatch(r"[0-9]+", lengths[0]) is None
    ):
        raise ValueError("Unsupported response length/framing metadata")
    return int(lengths[0])


BODY_OPAQUE = "[REDACTED unparseable or incomplete provider body]"


def sanitized_body(raw: bytes, credential: str | None, limits: HttpLimits) -> str:
    try:
        text = raw.decode("utf-8")
        value = bounded_json(text, limits.json_depth, limits.json_nodes)
        cleaned = sanitize_response(value, credential, limits)
        if cleaned == value:
            return text
        tokens = bounded_json(
            text, limits.json_depth, limits.json_nodes, decimal_text=True
        )
        return json_text_with_numbers(cleaned, tokens)
    except (ValueError, RecursionError):
        return BODY_OPAQUE


def main() -> None:  # pylint: disable=too-many-locals,too-many-statements,too-many-branches
    incoming = WorkerInput.model_validate_json(
        sys.stdin.buffer.read(WORKER_INPUT_BYTES + 1)
    )
    fixture_url(incoming.url)
    limits = incoming.limits
    target = Path(sys.argv[1])
    result = WireResult()
    raw = bytearray()

    def save() -> None:
        marker = BODY_OPAQUE
        text = (
            marker
            if result.incomplete
            else sanitized_body(bytes(raw), incoming.api_key, limits)
        )
        cap = (
            limits.success_bytes
            if result.status is not None and 200 <= result.status < 300
            else limits.error_bytes
        )
        encoded = text.encode("utf-8")
        if len(encoded) > cap and not result.incomplete:
            result.reason = "response_too_large"
            result.incomplete = True
            encoded = marker.encode()
        result.prefix = encoded[:cap].decode("utf-8", errors="ignore")
        temporary = target.with_suffix(".tmp")
        temporary.write_text(result.model_dump_json(), encoding="utf-8")
        os.replace(temporary, target)

    header_count = 0

    def header_line(stream: BinaryIO) -> bytes:
        nonlocal header_count
        line = stream.readline(min(65537, limits.header_bytes - header_count + 1))
        header_count += len(line)
        if header_count > limits.header_bytes:
            raise HeaderLimit
        if not line.endswith(b"\r\n"):
            raise http.client.IncompleteRead(b"")
        return line

    def bounded_headers(stream: BinaryIO) -> list[bytes]:
        lines: list[bytes] = []
        while True:
            line = header_line(stream)
            if line == b"\r\n":
                return [*lines, line]
            validate_header_field(line)
            lines.append(line)

    def status_line(response: http.client.HTTPResponse) -> tuple[str, int, str]:
        assert response.fp is not None
        line = header_line(response.fp).decode("iso-8859-1")
        try:
            version, status, reason = (line.rstrip("\r\n") + " ").split(" ", 2)
            code = response_status(version, status)
        except ValueError as error:
            raise http.client.BadStatusLine(line) from error
        return version, code, reason.strip()

    def chunk_size(response: http.client.HTTPResponse) -> int:
        assert response.fp is not None
        return chunk_length(header_line(response.fp)[:-2])

    def trailer(response: http.client.HTTPResponse) -> None:
        assert response.fp is not None
        bounded_headers(response.fp)

    def chunk_left(response: http.client.HTTPResponse) -> int | None:
        remaining = response.chunk_left
        if not remaining:
            if remaining is not None:
                assert response.fp is not None
                nonlocal header_count
                # Include the data delimiter in the same actual-read framing cap.
                delimiter = response.fp.read(
                    min(2, limits.header_bytes - header_count + 1)
                )
                header_count += len(delimiter)
                if header_count > limits.header_bytes:
                    raise HeaderLimit
                if delimiter != b"\r\n":
                    raise http.client.IncompleteRead(b"")
            remaining = chunk_size(response)
            if remaining == 0:
                trailer(response)
                response.close()
                remaining = None
            response.chunk_left = remaining
        return remaining

    # Private CPython 3.13 parser hooks are confined to this disposable process.
    # Count status/interim headers/chunk metadata/trailers in one shared byte cap.
    cast(HeaderParser, cast(object, http.client))._read_headers = bounded_headers  # pylint: disable=protected-access
    parser = cast(ResponseParser, cast(object, http.client.HTTPResponse))
    parser._get_chunk_left = chunk_left  # pylint: disable=protected-access
    parser._read_status = status_line  # pylint: disable=protected-access
    parser._read_next_chunk_size = chunk_size  # pylint: disable=protected-access
    parser._read_and_discard_trailer = trailer  # pylint: disable=protected-access
    headers = {
        "Content-Type": "application/json",
        "Accept": "application/json",
        "Accept-Encoding": "identity",
    }
    if incoming.api_key:
        headers["Authorization"] = "Bearer " + incoming.api_key
    request = Request(
        incoming.url, data=incoming.sent_body.encode(), headers=headers, method="POST"
    )
    save()
    body_complete = False
    try:
        try:
            response = build_opener(
                ProxyHandler({}), NoRedirect(), ExactHTTPHandler()
            ).open(request, timeout=limits.connect_timeout_seconds)
        except HTTPError as error:
            response = error
        with response:
            result.status = response.code
            if 100 <= response.code < 200:
                # A returned interim response does not confirm any final status/body.
                result.reason = "incomplete"
                return
            result.headers = {
                name: str(sanitize(value, incoming.api_key))
                for name in ALLOWED_RESPONSE_HEADERS
                if (value := response.headers.get(name)) is not None
            }
            encodings = response.headers.get_all("Content-Encoding", [])
            codings = response.headers.get_all("Transfer-Encoding", [])
            content_supported = not encodings or (
                len(encodings) == 1 and encodings[0].lower() == "identity"
            )
            transfer_supported = not codings or (
                len(codings) == 1 and codings[0].lower() == "chunked"
            )
            if not content_supported or not transfer_supported:
                result.reason = "unsupported_compression"
                return
            length = response_length(response.headers)
            # Connect timeout includes headers/upload. Parent supervises *all* I/O.
            actual = cast(
                http.client.HTTPResponse,
                response.fp if isinstance(response, HTTPError) else response,
            )
            stream = actual.fp if actual is not None else None
            if stream is not None:
                connection = cast(BufferedSocket, stream).raw._sock  # pylint: disable=protected-access
                connection.settimeout(limits.read_timeout_seconds)
            cap = (
                limits.success_bytes
                if 200 <= response.code < 300
                else limits.error_bytes
            )
            while True:
                part = response.read1(min(limits.chunk_bytes, cap - len(raw) + 1))
                result.observed_bytes += len(part)
                room = max(0, cap - len(raw))
                raw.extend(part[:room])
                if result.observed_bytes > cap:
                    result.reason = "response_too_large"
                    break
                save()
                if not part:
                    if length is not None and length != result.observed_bytes:
                        result.reason = "incomplete"
                    else:
                        body_complete = True
                    break
        # A successful read alone does not prove successful response close/exit.
        if body_complete:
            result.incomplete = False
    except http.client.IncompleteRead:
        result.reason = "incomplete"
    except HeaderLimit:
        result.reason = "headers_too_large"
    except TimeoutError:
        result.reason = "deadline_exceeded"
    except (OSError, URLError, ValueError, http.client.HTTPException):
        result.reason = "io_error"
    finally:
        save()


if __name__ == "__main__":
    main()
