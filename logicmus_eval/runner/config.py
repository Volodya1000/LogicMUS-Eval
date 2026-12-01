"""Explicit, secret-free inference contract, independent of generation plans."""

from pathlib import Path
from typing import Literal, Self
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, model_validator

from logicmus_eval.models.hosted import HostedBackend, HostedGeneration, HostedProfile
from logicmus_eval.runner.openrouter import fixture_url, validate_profile


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)


class GenerationConfig(StrictModel):
    max_tokens: int = Field(gt=0)
    temperature: float = Field(ge=0)
    top_p: float | None = Field(default=None, gt=0, le=1)
    seed: int | None = None
    reasoning_effort: Literal["none", "minimal", "low", "medium", "high"] | None = None


class ModelProfile(StrictModel):
    """All fields here are user assertions, never inferred from an alias."""

    served_model_id: str | None = None
    revision: str | None = None
    model_file: str | None = None
    quantization: str | None = None
    context_tokens: int | None = Field(default=None, gt=0)
    backend_version: str | None = None
    chat_template: str | None = None
    tokenizer: str | None = None


class ModelConfig(StrictModel):
    model_id: str = Field(min_length=1)
    expected_profile: ModelProfile
    generation: GenerationConfig | HostedGeneration
    hosted_profile: HostedProfile | None = Field(
        default=None, exclude_if=lambda value: value is None
    )

    @model_validator(mode="before")
    @classmethod
    def select_generation(cls, value: object) -> object:
        if isinstance(value, dict) and value.get("hosted_profile") is not None:
            value = {
                **value,
                "generation": HostedGeneration.model_validate(value.get("generation")),
            }
        return value

    @model_validator(mode="after")
    def check_context(self) -> Self:
        context = self.expected_profile.context_tokens
        if context is not None and self.generation.max_tokens >= context:
            raise ValueError("Output budget leaves no input context")
        return self


class RetryConfig(StrictModel):
    max_attempts: int = Field(ge=1)
    initial_delay_seconds: float = Field(ge=0)
    max_delay_seconds: float = Field(ge=0)
    transient_errors: list[
        Literal["api_timeout", "api_connection", "api_rate_limit", "api_unavailable"]
    ]

    @model_validator(mode="after")
    def check_retry(self) -> Self:
        if self.max_delay_seconds < self.initial_delay_seconds:
            raise ValueError("max_delay_seconds must cover initial_delay_seconds")
        if len(set(self.transient_errors)) != len(self.transient_errors):
            raise ValueError("Duplicate transient error")
        return self


class InfrastructureSmokeConfig(StrictModel):
    selection_path: str
    selection_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")


class RunConfig(StrictModel):
    config_version: Literal["controlled-run-v1", "controlled-hosted-v1"]
    hosted: HostedBackend | None = Field(
        default=None, exclude_if=lambda value: value is None
    )
    series_manifest: str
    endpoint: str
    api_key_env: str | None = Field(default=None, pattern=r"^[A-Za-z_][A-Za-z0-9_]*$")
    models: list[ModelConfig] = Field(min_length=1)
    strategies: list[Literal["direct", "z3"]] = Field(min_length=1)
    request_timeout_seconds: float = Field(gt=0)
    retry: RetryConfig
    z3_timeout_seconds: float = Field(gt=0)
    diagnostic_parent_run: str | None = None
    infrastructure_smoke: InfrastructureSmokeConfig | None = None

    @model_validator(mode="after")
    def check_selection(self) -> Self:
        if self.infrastructure_smoke is not None and set(self.strategies) != {
            "direct",
            "z3",
        }:
            raise ValueError(
                "Infrastructure smoke requires both direct and z3 strategies"
            )
        if self.config_version == "controlled-hosted-v1":
            if self.hosted is None or self.infrastructure_smoke is not None:
                raise ValueError(
                    "Hosted requires explicit backend; local admission is unavailable"
                )
            fixture_url(self.endpoint)
            if self.retry.max_attempts != 1 or self.retry.transient_errors:
                raise ValueError("Hosted automatic retry is forbidden")
            for model in self.models:
                if model.hosted_profile is None or not isinstance(
                    model.generation, HostedGeneration
                ):
                    raise ValueError("Hosted requires typed profile/generation")
                validate_profile(model.model_id, model.hosted_profile, model.generation)
        elif self.hosted is not None or any(
            model.hosted_profile is not None
            or isinstance(model.generation, HostedGeneration)
            for model in self.models
        ):
            raise ValueError("Local configuration cannot contain hosted conditions")
        ids = [model.model_id for model in self.models]
        if len(set(ids)) != len(ids) or len(set(self.strategies)) != len(
            self.strategies
        ):
            raise ValueError("Duplicate model or strategy")
        endpoint = urlsplit(self.endpoint)
        if (
            endpoint.scheme not in {"http", "https"}
            or not endpoint.hostname
            or any(
                (
                    endpoint.username,
                    endpoint.password,
                    endpoint.query,
                    endpoint.fragment,
                )
            )
        ):
            raise ValueError(
                "endpoint must be an HTTP(S) URL without credentials/query/fragment"
            )
        return self


def load_config(path: Path) -> RunConfig:
    config = RunConfig.model_validate_json(path.read_text(encoding="utf-8"))
    manifest = Path(config.series_manifest)
    if not manifest.is_absolute():
        config.series_manifest = str((path.parent / manifest).resolve())
    if config.infrastructure_smoke is not None:
        selection = Path(config.infrastructure_smoke.selection_path)
        if not selection.is_absolute():
            config.infrastructure_smoke.selection_path = str(
                (path.parent / selection).resolve()
            )
    return config
