"""Synthetic contracts only; no external API and no generated-code execution."""

import json

import pytest
from pydantic import ValidationError

from logicmus_eval.errors import ExtractorError
from logicmus_eval.models.evaluation import ExtractionMetadata
from logicmus_eval.models.hosted import HttpLimits
from logicmus_eval.models.llm import DirectReasoningResponse, LLMToZ3Response
from logicmus_eval.response_processing import parse_response
from logicmus_eval.runner import openrouter
from logicmus_eval.runner.config import RunConfig
from tests.hosted_fixtures import hosted_payload


def test_hosted_config_roundtrip_and_explicit_omission():
    payload = hosted_payload()
    config = RunConfig.model_validate(payload)
    assert config.config_version == "controlled-hosted-v1"
    assert RunConfig.model_validate_json(config.model_dump_json()) == config
    assert config.models[0].generation.temperature is None


@pytest.mark.parametrize(
    "mutation",
    ["hash", "endpoint", "capability", "dynamic", "retry", "production", "mixed"],
)
def test_hosted_rejects_unverified_conditions(mutation):
    payload = hosted_payload()
    profile = payload["models"][0]["hosted_profile"]
    if mutation == "hash":
        profile["capabilities_sha256"] = "0" * 64
    elif mutation == "endpoint":
        profile["endpoint_slug"] = "fixture"
    elif mutation == "capability":
        payload["models"][0]["generation"]["temperature"] = 0.0
    elif mutation == "dynamic":
        payload["models"][0]["model_id"] = "test/latest"
    elif mutation == "retry":
        payload["retry"]["max_attempts"] = 2
    elif mutation == "production":
        payload["endpoint"] = "https://openrouter.ai/api/v1"
    else:
        payload["config_version"] = "controlled-run-v1"
    with pytest.raises(ValidationError):
        RunConfig.model_validate(payload)


def test_strict_schemas_are_separate_from_legacy_schemas():
    for model in (DirectReasoningResponse, LLMToZ3Response):
        schema = openrouter.strict_schema(model)
        assert schema["additionalProperties"] is False
        assert set(schema["required"]) == set(schema["properties"])
        assert "additionalProperties" not in model.model_json_schema()


@pytest.mark.parametrize(
    "slugs", [["fixture/region", "fixture/region/variant"], ["fixture/other"]]
)
def test_endpoint_selection_must_identify_one_exact_known_endpoint(slugs):
    payload = hosted_payload()
    profile = payload["models"][0]["hosted_profile"]
    profile["capabilities"]["endpoint_pool"] = slugs
    profile["capabilities_sha256"] = openrouter.sha(profile["capabilities"])
    with pytest.raises(ValueError):
        RunConfig.model_validate(payload)


@pytest.mark.parametrize("slug", ["", " ", "fixture/*", "fixture/", "Fixture/region"])
def test_endpoint_slug_grammar_is_exact(slug):
    payload = hosted_payload()
    profile = payload["models"][0]["hosted_profile"]
    profile["endpoint_slug"] = slug
    profile["capabilities"]["endpoint_slug"] = slug
    profile["capabilities"]["endpoint_pool"] = [slug]
    profile["capabilities_sha256"] = openrouter.sha(profile["capabilities"])
    with pytest.raises(ValueError):
        RunConfig.model_validate(payload)


def test_hosted_concrete_temperature_without_reasoning_selects_hosted_type():
    payload = hosted_payload()
    generation = payload["models"][0]["generation"]
    generation["temperature"] = 0.0
    del generation["reasoning"]
    profile = payload["models"][0]["hosted_profile"]
    profile["capabilities"]["supported_parameters"].append("temperature")
    profile["capabilities_sha256"] = openrouter.sha(profile["capabilities"])
    config = RunConfig.model_validate(payload)
    assert RunConfig.model_validate_json(config.model_dump_json()) == config


def test_hosted_content_rejects_ambiguous_fields():

    raw = {
        "choices": [
            {
                "message": {
                    "content": (
                        '{"reasoning":"first","reasoning":"second",'
                        '"is_sat":true,"conflict_core":[]}'
                    )
                }
            }
        ]
    }
    with pytest.raises(ExtractorError, match="Ambiguous"):
        parse_response(
            raw, DirectReasoningResponse, ExtractionMetadata(), closed_schema=True
        )


@pytest.mark.parametrize("field", ["endpoint", "canonical", "parameter", "schema_hash"])
def test_capability_snapshot_has_finite_string_bounds(field):
    payload = hosted_payload()
    profile = payload["models"][0]["hosted_profile"]
    caps = profile["capabilities"]
    if field == "endpoint":
        profile["endpoint_slug"] = "fixture/" + "x" * 300
        caps["endpoint_slug"] = profile["endpoint_slug"]
        caps["endpoint_pool"] = [profile["endpoint_slug"]]
    elif field == "canonical":
        profile["canonical_slug"] = "test/" + "x" * 300
        caps["canonical_slug"] = profile["canonical_slug"]
    elif field == "parameter":
        caps["supported_parameters"].append("x" * 300)
    else:
        caps["strict_schema_sha256"][1] = "x" * 300
    profile["capabilities_sha256"] = openrouter.sha(caps)
    with pytest.raises(ValueError):
        RunConfig.model_validate(payload)


def test_structured_masking_preserves_json_number_types():
    raw = {
        "choices": [
            {
                "message": {
                    "content": '{"measurement":1.25,"authorization":"PLACEHOLDER"}'
                }
            }
        ]
    }
    cleaned = openrouter.sanitize_response(raw, None, HttpLimits())
    content = json.loads(cleaned["choices"][0]["message"]["content"])
    assert isinstance(content["measurement"], float)
    assert content["measurement"] == 1.25
    assert content["authorization"] == "[REDACTED]"
