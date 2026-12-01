"""Portable release-local paths and JSON objects."""

import json
from pathlib import Path
from typing import Any

from logicmus_eval.confirmation.models import ReleaseSpec
from logicmus_eval.hashing import compute_file_sha256
from logicmus_eval.models.hosted import HostedGeneration
from logicmus_eval.runner.config import RunConfig, load_config
from logicmus_eval.runner.snapshot_models import SavedIdentity


def local(root: Path, relative: str) -> Path:
    path = (root / relative).resolve()
    if Path(relative).is_absolute() or not path.is_relative_to(root.resolve()):
        raise ValueError(f"Artifact must be relative and inside release: {relative}")
    return path


def read_json(path: Path) -> dict[str, Any]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise ValueError(f"Expected a JSON object: {path.name}")  # noqa: TRY004
    return payload


def admission_files(root: Path) -> dict[str, str]:
    return {
        name: compute_file_sha256(root / name)
        for name in (
            "release.manifest.json",
            "preparation.json",
            "backend.evidence.json",
            "smoke.evidence.json",
            "bundle/binding/binding.json",
            "bundle/binding/analysis.bound.json",
        )
    }


def check_admission(root: Path) -> None:
    spec = ReleaseSpec.model_validate_json(
        (root / "release.spec.json").read_text(encoding="utf-8")
    )
    for path in spec.configs.values():
        require_local_backend(load_config(local(root, path)))
    admission = read_json(root / "admission.json")
    if (
        admission["files"] != admission_files(root)
        or admission["before_first_http"] is not True
    ):
        raise ValueError("Release admission changed")


def require_local_backend(config: RunConfig) -> None:
    """Legacy scientific admission never consumes synthetic hosted evidence."""
    if (
        config.config_version != "controlled-run-v1"
        or config.hosted is not None
        or any(
            model.hosted_profile is not None
            or isinstance(model.generation, HostedGeneration)
            for model in config.models
        )
    ):
        raise ValueError(
            "Hosted/synthetic backend cannot enter legacy admission before Stage E"
        )


def require_local_identity(identity: SavedIdentity) -> None:
    require_local_backend(identity.config)
    if (
        identity.runner_protocol not in {"controlled-run-v1", "infrastructure-smoke-v1"}
        or identity.transport_protocol != "openai-compatible-urllib-v1"
    ):
        raise ValueError(
            "Hosted/synthetic identity cannot enter legacy admission before Stage E"
        )
