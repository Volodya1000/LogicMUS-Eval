# OpenRouter stage A: offline transport contract

Implements only A of `docs/plans/openrouter-experiment-roadmap.md`, based on
master `fac8c442e15d2b1fcaec2b07411e77dee49f032d`. S/B/C/D/E, real inference,
keys, payments, external configuration, scientific hosted admission and changes
to existing data/results/local gates are outside this change.

## Scope and entry points

Existing `experiment-preflight`, `experiment-initialize`, `experiment-start`,
`experiment-resume` and saved-run readers accept `controlled-hosted-v1` with an
explicit `hosted.backend=openrouter`, `hosted.mode=offline-fixture`. Only an HTTP
URL with numeric `127.0.0.1` and an explicit port is permitted. The loopback
fixture is a synthetic transport check, never evidence of real model behavior.
There is deliberately no production hosted execution switch. All hosted Z3
execution is blocked before transport and before constructing its evaluation
strategy, including replay of saved responses. Both request schemas can be
prepared and checked offline. No new release/admission command is introduced.

Local `controlled-run-v1` configs retain their required temperature and original
request serialization/schema. Optional hosted fields are omitted from local
serialization. The local golden body digest was checked against the builder
extracted from the exact master above. Existing fixtures and local admission
rules remain authoritative; synthetic hosted evidence cannot satisfy them.

The new config requires an exact model ID, canonical slug, explicit revision
(null means unknown), full endpoint slug, versioned capability record and its
SHA256 of sorted compact UTF-8 JSON. Capabilities currently accept only
`evidence_kind=offline-fixture`: their asserted endpoint selection, schema
hashes, parameter list, reasoning efforts and optional response provider name
and unique matching endpoint pool prove **only the synthetic fixture contract**. No real provider capability or
endpoint uniqueness has been verified. Unknown support rejects the request;
no parameter, schema, model or provider is silently substituted. Unknown
weights, tokenizer, template, effective settings and revision remain unknown.

Hosted generation requires `temperature` as a value or explicit null; null is
recorded in config and omitted on the wire. Optional top_p/seed/reasoning follow
the same explicit protocol choices. Hosted `reasoning` is its own typed field;
local `reasoning_effort` is never translated implicitly. One non-streaming Chat
Completions request uses existing messages and closed strict versions of the
existing schemas, with every property required. Responses are also checked
locally for exact fields and strict types. Provider routing is exactly
`only=[endpoint_slug], allow_fallbacks=false, require_parameters=true`.
Fallback arrays, routers/latest/variants, plugins, transforms, response healing,
streaming, environment proxies, redirects and automatic retries are unavailable.

## Bounded I/O and durable observations

Version `hosted-http-limits-v1` pins request/success/error/header/chunk byte caps
(default 8 MiB / 8 MiB / 64 KiB / 64 KiB / 16 KiB), JSON depth/node bounds
(32 / 200000), total monotonic deadline (120 s), cleanup (2 s) and connect/read
inactivity limits (10 s each). Config validation rejects non-finite values.
Limits, capabilities, backend and requests participate in resume identity and
analysis comparison conditions. Request bytes are validated before durable
intent, then the same exact UTF-8 body and SHA256 are persisted and sent.

A disposable trusted urllib process performs one POST. The adapter currently
fails closed outside Linux CPython 3.13; its private HTTP parser hooks and
socket access are deliberately confined to that process. Aggregate status,
interim headers, chunk metadata and trailers share one actual-read header cap.
Success and HTTP-error bodies are read incrementally, with at most cap+1 body
bytes to detect overflow, independent of Content-Length/chunked/EOF framing.
Compression is rejected. JSON nesting/value limits are checked before parsing both the envelope and
message.content. Ambiguous duplicate fields are rejected. Cheap progress
checkpoints contain only counts and a redaction marker; full body sanitation
runs once at completion;
body and IPC/envelope sizes have finite bounds. IPC permits the complete JSON
escaping bound `6*(8 MiB+4096+4096)+4096` bytes; URL and credential strings
are separately capped at 4096 bytes. These are per-attempt limits,
not a concurrency/queue or global run-memory implementation (B).

One communication thread owns the complete stdin write and close; cancellation
terminates its underlying subprocess before bounded thread/reap cleanup.
A parent monotonic deadline supervises startup, input IPC, connect/upload,
headers/body and transport close. Socket inactivity timeouts do not replace
this deadline. Cancellation or deadline termination kills the owned process
group and bounds reaping by a separate cleanup deadline. Successful workers
never spawn children. Failed cleanup is an unknown transport outcome and stops
execution. A responsive OS is required: SIGKILL cannot guarantee scheduling or
terminate an uninterruptible kernel operation. Elapsed time includes adapter
normalization; scientific processing is outside the HTTP I/O deadline. The
CLI subprocess test checks observed I/O elapsed/cleanup and peak RSS below
512 MiB for its fixed small synthetic fixture; it is not a general memory
benchmark or a hard OS resource isolation claim.

New intent/result events use `hosted-event-v1`; typed results use
`hosted-attempt-v1` and observations `hosted-observation-v1`. Tagged
success/http_error/transport_unknown preserve requested/observed identities,
generation/request IDs, timestamps, finish/native finish, usage, exact decimal
cost text and exact decimal text in cost details, preserving unknowns. Zero charge differs from absent/null charge.
An observed provider display name does not establish an endpoint slug.

Response text is sanitized before any temporary or journal write, including
JSON keys and values. Only the configured credential is read from its named
environment variable; credential values/headers are never journaled. Header
allowlist: x-request-id, retry-after and x-ratelimit-limit/remaining/reset.
Unparseable or incomplete opaque bodies are conservatively replaced with a
bounded redaction marker, preserving observed byte count and incomplete status.
If structured redaction requires reserialization, decimal tokens are retained
as text to avoid rounding monetary observations. Raw/normalized observations
come from this one sanitized envelope. Response SHA256 covers sanitized complete
text only; incomplete bodies have no complete-response hash. Persisted envelopes
and reports may contain several bounded copies, not a claim of zero overhead.

After possible delivery, cap/header/compression/I/O/timeout/cancellation failures
are indeterminate and charging is unknown. A durable unknown result halts;
resume, including `--indeterminate-policy retry`, cannot blindly resend it.
Complete HTTP rejection is a separate one-attempt result and does not imply
zero cost. A crash after intent has the same conservative halt behavior. Saved
responses replay without resending; a completed default resume makes zero POSTs.
There is no budget reservation/settlement ledger yet (C), and no assertion of
remote exactly-once delivery. Source/runtime/config/capability drift and saved
model/provider mismatches deny resume before further dispatch.

## Documentation checked 2026-12-01 UTC

Public official documentation was read without authentication or inference:

- [Provider selection](https://openrouter.ai/docs/guides/routing/provider-selection):
  full slug matters; base slugs can match variants/regions; require_parameters
  is needed for rejection of unsupported parameters.
- [Structured outputs](https://openrouter.ai/docs/guides/features/structured-outputs):
  Chat Completions response_format/json_schema/strict and per-endpoint support.
- [Parameters](https://openrouter.ai/docs/api_reference/parameters): omission
  preserves upstream defaults and differs from an explicitly sent value.
- [Reasoning](https://openrouter.ai/docs/guides/best-practices/reasoning-tokens):
  supported reasoning controls depend on model/provider.
- [Usage](https://openrouter.ai/docs/cookbook/administration/usage-accounting):
  usage is automatic; usage.include is deprecated; account and upstream costs
  have different meanings. Missing observations remain unknown.

No model catalog snapshot or real schema compatibility is asserted by this PR.
Real API/account behavior, hosted execution isolation, Linux production setup,
Windows hosted runtime and scientific eligibility remain unverified/blocked.

## Revision after independent request changes

Legacy confirmation contracts, freeze/prospective inventory/binding, admission,
backend calibration and development/infrastructure smoke verification explicitly
require the existing local backend and local saved identity. Hosted configuration,
synthetic capability records and hosted observations/attempts are refused before
legacy evidence can pass. This adds no hosted admission route; that remains E.
Existing valid local rules, data, evidence files and historical reports are not
rewritten.

The worker also sanitizes the known JSON document in `message.content`, with the
same depth/node bounds, before its first temporary write or returned envelope.
Sensitive structured values are masked while field names/shape are retained, so
sanitation cannot turn an extra-field schema failure into a valid prediction.
Opaque content is masked; a bounded structure-limit marker retains its processing
error category. No returned Python is executed.

Communication completion is distinct from child reaping. Cleanup confirms a
bounded `wait` and thread termination under one common monotonic cleanup deadline;
otherwise it reports failed cleanup/unknown delivery and stops dispatch. Benign
controllable communication-error and blocked-input fixtures check this contract.
Framing accounting includes the CRLF after every data chunk as well as size lines,
status/interim headers, zero chunk and trailers; exact-cap and cap-minus-one tests
use ordinary well-formed chunked JSON. Explicit null for a supported wire option
is also refused, preserving config omission as the separate supported choice.

Hosted crash-after-intent recovery stays halted without another POST, and its CLI
message/help does not advise retry. The existing local explicit retry policy is
unchanged. These revisions use only synthetic placeholders and numeric loopback
fixtures; they add no model API access, funded run, generated-code execution,
scientific artifacts or stages S/B/C/D/E.

The subsequent independent review additionally required two strict properties.
Inner and outer masking now preserve JSON number types and the original decimal
number tokens. A separately bounded token view supplies exact numeric spellings
only to the serializer; it never converts provider metadata into string values.
Monetary observations are still extracted separately as exact decimal text.
The HTTP response replaces CPython's untouched default buffer before reading,
using an unbuffered socket file and a reader whose every raw read is bounded by
its caller. Header lines are read without read-ahead. Status, headers, chunk size
lines and trailers must have their CRLF terminators; premature EOF stays
`incomplete`/unknown without a full response hash. Benign numeric placeholders,
ordinary interrupted framing and exact reader-position tests cover these fixes.
A completed worker with only an incomplete progress checkpoint is also normalized
as unknown: process completion cannot supply the missing response-completeness
evidence. This property is checked using an inert typed checkpoint fixture.

The latest independent review also required strict UTF-8 decoding before JSON
validation. A controlled decoding-error fixture checks the safe opaque marker
without supplying malformed model content. No replacement decoding can repair
an invalid response. Any informational `1xx` status returned by the selected
CPython parser is treated as incomplete/unknown, since it does not establish a
final response; it receives no full response hash. Ordinary synthetic `103`
headers and masked numeric metadata cover those properties without real API use.

Response transfer coding must be absent or one exact supported `chunked` value.
Unknown, stacked or repeated values are refused before any body read as unknown
unsupported compression, without a complete response hash. All content-encoding
header values are also checked; only absence or a single `identity` is supported. Plain inert JSON with
ordinary unsupported header metadata checks the boundary; no encoded payload is
needed. Hosted profile traces retain only correctly typed known fields, with
unknown values kept in the sanitized raw envelope. A non-string observed model
becomes a typed profile mismatch, so saved-response replay cannot get stuck on a
Python type error. Existing local profile handling is unchanged.

Length framing is explicitly single-valued: a present Content-Length must be one
nonnegative ASCII decimal value, with no Transfer-Encoding alongside it. Repeated
lengths are unsupported even when equal. The benign loopback property uses equal
length declarations; a pure metadata check covers choosing one framing scheme,
without sending conflicting traffic or reproducing any vulnerability.

Body completeness is confirmed only after successful response-context exit.
Every worker error, abnormal exit or unconfirmed cleanup is normalized before
parsing an envelope or computing its hash/charging observation: incomplete,
unknown charging, no complete response hash, and halted dispatch. Controlled typed
checkpoints and a completion-status fixture cover these failure properties; thread
completion and even readable output alone cannot prove a successful worker exit.

Numeric framing tokens are checked before conversion: chunk sizes use only
`1*HEXDIG`; status codes are three ASCII digits 100–599, with HTTP/1.0 or HTTP/1.1.
Ordinary chunk extensions remain supported under the shared metadata cap. Pure
metadata-token tests cover these lexical boundaries without network reproduction.

Every nonempty field line also uses the supported HTTP token-name/value grammar
before CPython's header parser sees it, including interim headers and trailers.
Obsolete folding and recovery parsing are unsupported, so a partial recovered
field set cannot establish missing length/coding metadata. Pure field-metadata
checks do not send malformed traffic. At typed-record deserialization as well as
live transport, HostedUnknown requires charging unknown and monetary cost None;
a saved indeterminate attempt cannot become a reported charge by self-consistency.
