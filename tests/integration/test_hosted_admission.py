"""Hosted fixtures cannot supply legacy scientific admission evidence."""

import pytest
from test_confirmation_release import fixture_release_root
from test_controlled_runner import config_for, fixture_series
from typer.testing import CliRunner

from logicmus_eval.cli import app
from logicmus_eval.confirmation.evidence import check_backend, check_smoke
from logicmus_eval.confirmation.infrastructure_evidence import (
    _real_http,
    check_development_smoke,
)
from logicmus_eval.confirmation.models import ReleaseSpec, SmokeEvidence
from logicmus_eval.confirmation.prospective import validate_template
from logicmus_eval.confirmation.service import contracts
from logicmus_eval.runner.config import RunConfig
from logicmus_eval.runner.execution import new_run
from logicmus_eval.runner.snapshot import read_snapshot
from tests.hosted_fixtures import fake_http, hosted_payload

__all__ = ["fixture_release_root", "fixture_series"]


def fixture_config(series, url="http://127.0.0.1:12345/api/v1"):
    payload = hosted_payload()
    payload["series_manifest"] = str(series[0] / "series.manifest.json")
    payload["endpoint"] = url
    return RunConfig.model_validate(payload)


def test_legacy_contracts_explicitly_reject_hosted_config(release_root, series):
    config = fixture_config(series)
    (release_root / "run.json").write_text(config.model_dump_json())
    frozen = (release_root / "release.manifest.json").read_bytes()
    with pytest.raises(ValueError, match="Hosted|hosted|Stage E"):
        contracts(release_root)
    result = CliRunner().invoke(
        app, ["release-freeze", "--release-dir", str(release_root)]
    )
    assert result.exit_code == 1
    assert "Hosted" in result.output
    assert (release_root / "release.manifest.json").read_bytes() == frozen


@pytest.mark.parametrize("checker", [check_backend, check_smoke])
def test_legacy_evidence_rejects_hosted_before_reading_artifacts(
    release_root, series, checker
):
    spec = ReleaseSpec.model_validate_json(
        (release_root / "release.spec.json").read_text()
    )
    with pytest.raises(ValueError, match="Hosted|hosted|Stage E"):
        checker(release_root, spec, {"main": fixture_config(series)})


def test_primary_template_rejects_hosted_without_changing_local_contracts(
    release_root, series
):
    _spec, plan, configs, template = contracts(release_root)
    assert validate_template(plan, configs, template)
    with pytest.raises(ValueError, match="Hosted|hosted|Stage E"):
        validate_template(plan, {"main": fixture_config(series)}, template)
    assert configs["main"].config_version == "controlled-run-v1"


def test_development_evidence_rejects_hosted_before_artifacts(series, tmp_path):
    evidence = SmokeEvidence.model_validate(
        {
            "evidence_version": "development-smoke-v1",
            "run_dir": "absent",
            "attested_real_http": True,
            "checked_by": "synthetic placeholder",
            "checked_at": "2026-12-01",
            "resume_before_report": "before.json",
            "resume_after_report": "after.json",
            "analysis_dir": "analysis",
            "longest_input_accounting": "accounting.json",
            "artifacts": {"unused": "0" * 64},
        }
    )
    with pytest.raises(ValueError, match="Hosted|hosted|Stage E"):
        check_development_smoke(tmp_path, fixture_config(series), evidence)


def test_loopback_http_is_not_legacy_real_model_evidence(series, tmp_path, monkeypatch):
    monkeypatch.setenv("LOGICMUS_FAKE_KEY", "FAKE_ONLY_KEY")
    root = tmp_path / "fixture-run"
    with fake_http() as (url, _received):
        new_run(fixture_config(series, url.removesuffix("/chat/completions")), root)
    snapshot = read_snapshot(root, [root / "report.json"])
    with pytest.raises(ValueError, match="Hosted|hosted|Stage E"):
        _real_http(snapshot)


def test_local_config_contract_is_unchanged(release_root, series):
    _spec, plan, configs, template = contracts(release_root)
    assert validate_template(plan, configs, template)
    assert configs["main"].models == config_for(series).models
