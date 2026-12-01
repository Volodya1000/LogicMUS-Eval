"""Small OpenRouter capability/normalization boundary; no discovery or inference."""

import hashlib
import json
import re
from decimal import Decimal, InvalidOperation
from typing import cast
from urllib.parse import urlsplit

from pydantic import BaseModel, JsonValue, TypeAdapter

from logicmus_eval.extractor_metadata import token_count
from logicmus_eval.models.hosted import (
    HostedGeneration,
    HostedObservation,
    HostedProfile,
    HostedUsage,
    HttpLimits,
)

JSON_OBJECT = TypeAdapter(dict[str, JsonValue])


def json_text(value: object) -> str:
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    )


def json_text_with_numbers(value: JsonValue, tokens: JsonValue) -> str:
    """Serialize sanitized JSON while retaining the original decimal number tokens."""
    if isinstance(value, dict):
        original = object_field(tokens)
        return (
            "{"
            + ",".join(
                json_text(key) + ":" + json_text_with_numbers(item, original.get(key))
                for key, item in sorted(value.items())
            )
            + "}"
        )
    if isinstance(value, list):
        if not isinstance(tokens, list) or len(value) != len(tokens):
            raise ValueError("Sanitized JSON array identity differs")
        return (
            "["
            + ",".join(
                json_text_with_numbers(item, token)
                for item, token in zip(value, tokens, strict=True)
            )
            + "]"
        )
    if isinstance(value, float):
        if (
            not isinstance(tokens, str)
            or re.fullmatch(
                r"-?(?:0|[1-9][0-9]*)(?:\.[0-9]+)?(?:[eE][+-]?[0-9]+)?", tokens
            )
            is None
            or float(tokens) != value
        ):
            raise ValueError("Sanitized JSON number identity differs")
        return tokens
    return json_text(value)


def sha(value: object) -> str:
    return hashlib.sha256(json_text(value).encode()).hexdigest()


def strict_schema(model: type[BaseModel]) -> dict[str, JsonValue]:
    schema = JSON_OBJECT.validate_python(model.model_json_schema())

    def close(value: JsonValue) -> None:
        if isinstance(value, dict):
            if value.get("type") == "object":
                value["additionalProperties"] = False
                properties = value.get("properties")
                if isinstance(properties, dict):
                    value["required"] = list(properties)
            for item in list(value.values()):
                close(item)
        elif isinstance(value, list):
            for item in value:
                close(item)

    close(schema)
    return schema


def fixture_url(url: str) -> None:  # pylint: disable=too-many-boolean-expressions
    parts = urlsplit(url)
    if (
        parts.scheme != "http"
        or parts.hostname != "127.0.0.1"
        or parts.port is None
        or any((parts.username, parts.password, parts.query, parts.fragment))
    ):
        raise ValueError(
            "Stage A permits only numeric loopback offline-fixture HTTP; "
            "real hosted execution is blocked"
        )


def validate_profile(
    model_id: str, profile: HostedProfile, generation: HostedGeneration
) -> None:
    for identity in (model_id, profile.canonical_slug):
        if (
            not re.fullmatch(r"[a-z0-9_.-]+/[a-z0-9_.-]+", identity)
            or any(part in {"auto", "latest", "router"} for part in identity.split("/"))
            or "latest" in identity
        ):
            raise ValueError("Exact static model/canonical identity required")
    caps = profile.capabilities
    slugs = [profile.endpoint_slug, *caps.endpoint_pool]
    if any(
        re.fullmatch(r"[a-z0-9][a-z0-9._-]*(?:/[a-z0-9][a-z0-9._-]*)*", slug) is None
        for slug in slugs
    ) or len(set(caps.endpoint_pool)) != len(caps.endpoint_pool):
        raise ValueError("Exact nonempty endpoint slug grammar required")
    matches = [
        slug
        for slug in caps.endpoint_pool
        if slug == profile.endpoint_slug or slug.startswith(profile.endpoint_slug + "/")
    ]
    if matches != [profile.endpoint_slug]:
        raise ValueError(
            "Endpoint selection is unknown or ambiguous in capability snapshot"
        )
    if (caps.model_id, caps.canonical_slug, caps.endpoint_slug) != (
        model_id,
        profile.canonical_slug,
        profile.endpoint_slug,
    ) or sha(caps.model_dump(mode="json")) != profile.capabilities_sha256:
        raise ValueError("Capability identity/digest differs")
    # The synthetic record proves only fixture behavior, never real compatibility.
    fields = set(generation.model_dump(exclude_none=True)) | {"response_format"}
    if not fields <= set(caps.supported_parameters):
        raise ValueError("Unsupported or unknown hosted parameter")
    if (
        generation.reasoning
        and generation.reasoning.effort not in caps.reasoning_efforts
    ):
        raise ValueError("Unknown reasoning capability")


def validate_schema(profile: HostedProfile, schema: dict[str, JsonValue]) -> None:
    if sha(schema) not in profile.capabilities.strict_schema_sha256:
        raise ValueError("Exact strict schema capability is unknown")


SENSITIVE_FIELDS = frozenset(
    {
        "authorization",
        "api_key",
        "access_token",
        "secret",
        "cookie",
        "set_cookie",
        "headers",
    }
)


def sanitize(
    value: JsonValue, credential: str | None, *, mask_fields: bool = False
) -> JsonValue:
    if isinstance(value, dict):
        cleaned: dict[str, JsonValue] = {}
        for key, item in value.items():
            sensitive = key.lower().replace("-", "_") in SENSITIVE_FIELDS
            if sensitive and not mask_fields:
                continue
            cleaned[str(sanitize(key, credential))] = (
                "[REDACTED]"
                if sensitive
                else sanitize(item, credential, mask_fields=mask_fields)
            )
        return cleaned
    if isinstance(value, list):
        return [sanitize(item, credential, mask_fields=mask_fields) for item in value]
    if isinstance(value, str) and credential:
        return value.replace(credential, "[REDACTED]")
    return value


CONTENT_STRUCTURE_LIMIT = "[REDACTED content: JSON structure limit exceeded]"
CONTENT_OPAQUE = "[REDACTED content: not a bounded JSON object]"


def sanitize_response(
    raw: dict[str, JsonValue], credential: str | None, limits: HttpLimits
) -> dict[str, JsonValue]:
    """Sanitize the known structured content boundary before any output or write."""
    cleaned = JSON_OBJECT.validate_python(sanitize(raw, credential))
    choices = cleaned.get("choices")
    if not isinstance(choices, list):
        return cleaned
    for choice in choices:
        if not isinstance(choice, dict):
            continue
        message = choice.get("message")
        if not isinstance(message, dict) or not isinstance(message.get("content"), str):
            continue
        content = message["content"]
        assert isinstance(content, str)
        if not content.strip():
            continue
        try:
            check_json_structure(content, limits.json_depth, limits.json_nodes)
        except ValueError:
            message["content"] = CONTENT_STRUCTURE_LIMIT
            continue
        try:
            structured = bounded_json(content, limits.json_depth, limits.json_nodes)
        except ValueError:
            message["content"] = CONTENT_OPAQUE
            continue
        # Preserve field shape so sanitation cannot heal an invalid schema.
        sanitized = sanitize(structured, credential, mask_fields=True)
        if sanitized != structured:
            message["content"] = json_text_with_numbers(
                sanitized,
                bounded_json(
                    content, limits.json_depth, limits.json_nodes, decimal_text=True
                ),
            )
    return cleaned


def text_field(value: JsonValue) -> str | None:
    return value if isinstance(value, str) else None


def object_field(value: JsonValue) -> dict[str, JsonValue]:
    return value if isinstance(value, dict) else {}


def observation(
    body: dict[str, JsonValue], profile: HostedProfile, raw: dict[str, JsonValue]
) -> HostedObservation:
    usage = object_field(raw.get("usage"))
    completion = object_field(usage.get("completion_tokens_details"))
    prompt = object_field(usage.get("prompt_tokens_details"))
    choices = raw.get("choices")
    choice = object_field(choices[0]) if isinstance(choices, list) and choices else {}
    cost = usage.get("cost")
    exact_usage = usage
    raw_text = raw.get("raw_body")
    if (
        isinstance(raw_text, str)
        and "usage" in raw
        and raw.get("body_json_error") is not True
    ):
        try:
            exact = JSON_OBJECT.validate_python(
                json.loads(
                    raw_text,
                    parse_float=str,
                    object_pairs_hook=unique_pairs,
                    parse_constant=reject_nonfinite,
                )
            )
            exact_usage = object_field(exact.get("usage"))
            cost = exact_usage.get("cost")
        except ValueError:
            pass
    monetary = None
    if isinstance(cost, (str, int, float)) and not isinstance(cost, bool):
        try:
            decimal = Decimal(str(cost))
            if decimal.is_finite() and decimal >= 0:
                monetary = str(decimal)
        except InvalidOperation:
            pass
    return HostedObservation(
        requested_model=cast(str, body["model"]),
        canonical_slug=profile.canonical_slug,
        requested_endpoint=profile.endpoint_slug,
        capabilities_sha256=profile.capabilities_sha256,
        observed_model=text_field(raw.get("model")),
        observed_provider=text_field(raw.get("provider")),
        observed_endpoint=text_field(raw.get("provider_endpoint")),
        # A provider display name is not proof of its selected endpoint slug.
        generation_id=text_field(raw.get("id")),
        request_id=text_field(raw.get("request_id")),
        finish_reason=text_field(choice.get("finish_reason")),
        native_finish_reason=text_field(choice.get("native_finish_reason")),
        usage=HostedUsage(
            prompt_tokens=token_count(usage.get("prompt_tokens")),
            completion_tokens=token_count(usage.get("completion_tokens")),
            total_tokens=token_count(usage.get("total_tokens")),
            reasoning_tokens=token_count(completion.get("reasoning_tokens")),
            cached_tokens=token_count(prompt.get("cached_tokens")),
            cost=monetary,
            cost_details=object_field(exact_usage["cost_details"])
            if isinstance(exact_usage.get("cost_details"), dict)
            else None,
        ),
    )


def check_json_structure(text: str, depth: int, nodes: int) -> None:  # pylint: disable=too-many-branches
    # Check nesting before json.loads allocates a deep structure.
    level, quoted, escape = 0, False, False
    tokens, primitive = 0, False
    for char in text:
        if quoted:
            if escape:
                escape = False
            elif char == "\\":
                escape = True
            elif char == '"':
                quoted = False
        elif char == '"':
            quoted = True
            tokens += 1
            primitive = False
        elif char in "[{":
            level += 1
            tokens += 1
            primitive = False
            if level > depth:
                raise ValueError("JSON depth exceeded")
        elif char in "]}":
            level -= 1
            primitive = False
        elif char in " ,:\r\n\t":
            primitive = False
        elif not primitive:
            primitive = True
            tokens += 1
        if tokens > nodes:
            raise ValueError("JSON nodes exceeded")


def bounded_json(  # pylint: disable=too-many-branches
    text: str, depth: int, nodes: int, *, decimal_text: bool = False
) -> dict[str, JsonValue]:
    check_json_structure(text, depth, nodes)
    parsed = (
        JSON_OBJECT.validate_python(
            json.loads(
                text,
                parse_float=str,
                object_pairs_hook=unique_pairs,
                parse_constant=reject_nonfinite,
            )
        )
        if decimal_text
        else JSON_OBJECT.validate_python(
            json.loads(
                text, object_pairs_hook=unique_pairs, parse_constant=reject_nonfinite
            )
        )
    )
    pending: list[JsonValue] = [parsed]
    visited = 0
    while pending:
        item = pending.pop()
        visited += 1
        if visited > nodes:
            raise ValueError("JSON nodes exceeded")
        if isinstance(item, dict):
            pending.extend(item.values())
        elif isinstance(item, list):
            pending.extend(item)
    return parsed


def unique_pairs(items: list[tuple[str, JsonValue]]) -> dict[str, JsonValue]:
    result = {}
    for key, value in items:
        if key in result:
            raise ValueError("Ambiguous JSON field names")
        result[key] = value
    return result


def contains_credential(value: JsonValue, credential: str) -> bool:
    if isinstance(value, str):
        return credential in value
    if isinstance(value, dict):
        return any(
            credential in key or contains_credential(item, credential)
            for key, item in value.items()
        )
    if isinstance(value, list):
        return any(contains_credential(item, credential) for item in value)
    return False


def reject_nonfinite(value: str) -> None:
    raise ValueError("Non-finite JSON constant: " + value)
