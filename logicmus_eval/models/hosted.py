"""Versioned hosted boundary. Unknown observations are never inferred from requests."""

from typing import Annotated, Literal, Self

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    JsonValue,
    TypeAdapter,
    model_validator,
)

ALLOWED_RESPONSE_HEADERS = (
    "x-request-id",
    "retry-after",
    "x-ratelimit-limit",
    "x-ratelimit-remaining",
    "x-ratelimit-reset",
)


EndpointSlug = Annotated[
    str,
    Field(
        min_length=1,
        max_length=256,
        pattern=r"^[a-z0-9][a-z0-9._-]*(/[a-z0-9][a-z0-9._-]*)*$",
    ),
]
ParameterName = Annotated[str, Field(min_length=1, max_length=64)]
Sha256 = Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]


class HostedModel(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)


class HostedReasoning(HostedModel):
    effort: Literal["none", "minimal", "low", "medium", "high"]


class HostedGeneration(HostedModel):
    max_tokens: int = Field(gt=0)
    # Required null records intentional omission, separately from explicit values.
    temperature: float | None = Field(ge=0, le=2)
    top_p: float | None = Field(default=None, gt=0, le=1)
    seed: int | None = None
    reasoning: HostedReasoning | None = None


class Capabilities(HostedModel):
    version: Literal["openrouter-capabilities-v1"]
    evidence_kind: Literal["offline-fixture"]
    source: str = Field(min_length=1, max_length=2048)
    captured_at: str = Field(min_length=1, max_length=64)
    model_id: str = Field(min_length=1, max_length=256)
    canonical_slug: str = Field(min_length=1, max_length=256)
    endpoint_slug: EndpointSlug
    endpoint_pool: list[EndpointSlug] = Field(min_length=1, max_length=128)
    endpoint_selection_verified: Literal[True]
    supported_parameters: list[ParameterName] = Field(max_length=64)
    strict_schema_sha256: list[Sha256] = Field(max_length=2)
    response_provider: str | None = Field(default=None, max_length=256)
    reasoning_efforts: list[ParameterName] = Field(max_length=8)


class HostedProfile(HostedModel):
    canonical_slug: str = Field(min_length=1, max_length=256)
    revision: str | None = Field(max_length=256)
    endpoint_slug: EndpointSlug
    capabilities: Capabilities
    capabilities_sha256: str = Field(pattern=r"^[a-f0-9]{64}$")


class HttpLimits(HostedModel):
    version: Literal["hosted-http-limits-v1"] = "hosted-http-limits-v1"
    request_bytes: int = Field(default=8 * 1024 * 1024, gt=0, le=8 * 1024 * 1024)
    success_bytes: int = Field(default=8 * 1024 * 1024, gt=0, le=8 * 1024 * 1024)
    error_bytes: int = Field(default=64 * 1024, gt=0, le=64 * 1024)
    header_bytes: int = Field(default=64 * 1024, gt=0, le=64 * 1024)
    chunk_bytes: int = Field(default=16 * 1024, gt=0, le=16 * 1024)
    json_depth: int = Field(default=32, gt=0, le=32)
    json_nodes: int = Field(default=200000, gt=0, le=200000)
    http_total_deadline_seconds: float = Field(default=120.0, gt=0, le=3600)
    cleanup_deadline_seconds: float = Field(default=2.0, gt=0, le=10)
    connect_timeout_seconds: float = Field(default=10.0, gt=0, le=120)
    read_timeout_seconds: float = Field(default=10.0, gt=0, le=120)


class HostedBackend(HostedModel):
    backend: Literal["openrouter"]
    mode: Literal["offline-fixture"]
    limits: HttpLimits


class HostedUsage(HostedModel):
    prompt_tokens: int | None = Field(default=None, ge=0)
    completion_tokens: int | None = Field(default=None, ge=0)
    total_tokens: int | None = Field(default=None, ge=0)
    reasoning_tokens: int | None = Field(default=None, ge=0)
    cached_tokens: int | None = Field(default=None, ge=0)
    # Decimal text preserves reported monetary values; None is unknown, not zero.
    cost: str | None = None
    cost_details: dict[str, JsonValue] | None = None


class HostedObservation(HostedModel):
    version: Literal["hosted-observation-v1"] = "hosted-observation-v1"
    requested_model: str
    canonical_slug: str = Field(min_length=1, max_length=256)
    requested_endpoint: str
    capabilities_sha256: str
    observed_model: str | None = None
    observed_provider: str | None = None
    observed_endpoint: str | None = None
    generation_id: str | None = None
    request_id: str | None = None
    finish_reason: str | None = None
    native_finish_reason: str | None = None
    usage: HostedUsage
    # No supported response field proves applied settings, weights or template.
    applied_settings: None = None
    upstream_revision: None = None
    upstream_template: None = None


class AttemptBase(HostedModel):
    version: Literal["hosted-attempt-v1"] = "hosted-attempt-v1"
    adapter: Literal["openrouter-urllib-process-v1"] = "openrouter-urllib-process-v1"
    sent_body: str
    sent_body_sha256: str
    sanitized_url: str
    started_at: str
    finished_at: str
    elapsed_seconds: float = Field(ge=0)
    deadline_seconds: float = Field(gt=0)
    cleanup: Literal["reaped", "failed"]
    observed_bytes: int = Field(ge=0)
    incomplete: bool
    sanitized_prefix: str
    response_sha256: str | None
    headers: dict[str, str]
    observation: HostedObservation
    envelope: dict[str, JsonValue]
    # Receiving a complete HTTP error does not establish zero charge either.
    charging: Literal["reported", "unknown"]


class HostedSuccess(AttemptBase):
    kind: Literal["success"]
    http_status: int
    delivery: Literal["response_received"] = "response_received"


class HostedHttpError(AttemptBase):
    kind: Literal["http_error"]
    http_status: int
    delivery: Literal["response_received"] = "response_received"


UnknownReason = Literal[
    "response_too_large",
    "headers_too_large",
    "deadline_exceeded",
    "cancelled",
    "incomplete",
    "unsupported_compression",
    "invalid_response",
    "io_error",
]


class HostedUnknown(AttemptBase):
    charging: Literal["unknown"]
    kind: Literal["transport_unknown"]
    http_status: int | None = None
    delivery: Literal["indeterminate"] = "indeterminate"
    reason: UnknownReason

    @model_validator(mode="after")
    def unknown_cost(self) -> Self:
        if self.observation.usage.cost is not None:
            raise ValueError("Indeterminate attempt cannot report a monetary cost")
        return self


HostedAttemptResult = Annotated[
    HostedSuccess | HostedHttpError | HostedUnknown, Field(discriminator="kind")
]
HOSTED_RESULT: TypeAdapter[HostedAttemptResult] = TypeAdapter(HostedAttemptResult)


MAX_CREDENTIAL_BYTES = 4096
MAX_URL_BYTES = 4096
# Worst-case JSON string escaping, three bounded strings and config overhead.
WORKER_INPUT_BYTES = 6 * (8 * 1024 * 1024 + MAX_CREDENTIAL_BYTES + MAX_URL_BYTES) + 4096


class WorkerInput(HostedModel):
    url: str = Field(max_length=MAX_URL_BYTES)
    sent_body: str = Field(max_length=8 * 1024 * 1024)
    api_key: str | None = Field(repr=False, max_length=MAX_CREDENTIAL_BYTES)
    limits: HttpLimits


class WireResult(HostedModel):
    status: int | None = None
    reason: UnknownReason | None = None
    observed_bytes: int = 0
    incomplete: bool = True
    prefix: str = ""
    headers: dict[str, str] = Field(default_factory=dict)
