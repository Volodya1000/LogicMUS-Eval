"""Stage A through real CLI entry points, with synthetic loopback responses only."""

import copy
import hashlib
import json
import os
import subprocess
import sys
import time

import pytest
from test_controlled_runner import config_for, fixture_series
from typer.testing import CliRunner

from logicmus_eval.analysis.sources import _condition_hash, conditions, load_snapshots
from logicmus_eval.cli import app
from logicmus_eval.runner import inference
from logicmus_eval.runner.config import RunConfig
from logicmus_eval.runner.execution import initialize_run, new_run, resume_run
from logicmus_eval.runner.inference import JournalExtractor
from logicmus_eval.runner.journal import RunJournal
from logicmus_eval.runner.manifest import resume_preflight
from logicmus_eval.runner.openrouter import sha
from logicmus_eval.runner.preflight import preflight
from logicmus_eval.runner.snapshot import read_snapshot
from logicmus_eval.runner.state import replay
from logicmus_eval.sandbox.executor import Z3CodeExecutor
from tests.hosted_fixtures import fake_http, hosted_payload

__all__ = ["fixture_series"]


def hosted_config_for(series, url):

    payload = hosted_payload()
    payload["series_manifest"] = str(series[0] / "series.manifest.json")
    payload["endpoint"] = url.removesuffix("/chat/completions")
    return RunConfig.model_validate(payload)


def test_hosted_cli_exact_intent_replay_and_secret_free(series, tmp_path, monkeypatch):

    key = "FAKE_ONLY_KEY"
    monkeypatch.setenv("LOGICMUS_FAKE_KEY", key)
    payload = {
        "id": "gen-fixture",
        "model": "test/model-20261201",
        "provider": "Fixture",
        "choices": [
            {
                "finish_reason": "stop",
                "message": {
                    "content": json.dumps(
                        {"reasoning": key, "is_sat": True, "conflict_core": []}
                    )
                },
            }
        ],
        "usage": {"cost": 0, "total_tokens": 0},
    }
    root = tmp_path / "hosted-run"
    path = tmp_path / "hosted.json"
    with fake_http(payload=payload) as (url, received):
        path.write_text(hosted_config_for(series, url).model_dump_json())
        runner = CliRunner()
        for command in ("experiment-preflight", "experiment-initialize"):
            args = [command, "--config", str(path)]
            if command.endswith("initialize"):
                args += ["--run-dir", str(root)]
            result = runner.invoke(app, args)
            assert result.exit_code == 0, result.output + str(result.exception)
            assert not received
        result = runner.invoke(app, ["experiment-resume", "--run-dir", str(root)])
        assert result.exit_code == 0, result.output + str(result.exception)
        assert len(received) == 8
        result = runner.invoke(app, ["experiment-resume", "--run-dir", str(root)])
        assert result.exit_code == 0, result.output + str(result.exception)
        assert len(received) == 8
    assert_saved_hosted_run(root, received, key)


def assert_saved_hosted_run(root, received, key):
    manifest, _ready = resume_preflight(root)
    with RunJournal(root, manifest["manifest_sha256"]) as journal:
        intents = [e for e in journal.events if e["kind"] == "started"]
        responses = [e for e in journal.events if e["kind"] == "response"]
        assert [e["sent_body"].encode() for e in intents] == received
        assert all(e["event_version"] == "hosted-event-v1" for e in intents + responses)
        assert all(e["hosted_result"]["charging"] == "reported" for e in responses)
    snapshot = read_snapshot(root, [root / "report.json"])
    assert len(snapshot.states) == 8
    analyzed = load_snapshots([root])[0]
    before = _condition_hash(conditions(analyzed, "test/model-20261201", "direct"))
    analyzed.payload.identity.config.hosted.limits.chunk_bytes = 4096
    after = _condition_hash(conditions(analyzed, "test/model-20261201", "direct"))
    assert before != after  # Transport limit changes are part of comparison identity.

    report = json.loads((root / "report.json").read_text())
    assert report["runner_provenance"]["protocol"] == "hosted-offline-fixture-v1"
    assert all(
        d["metadata"]["hosted"]["usage"]["cost"] == "0" for d in report["details"]
    )
    # Every persistent file, including SQLite, must be free of the reflected key.
    assert all(
        key.encode() not in p.read_bytes() for p in root.rglob("*") if p.is_file()
    )


def test_hosted_unknown_halts_and_denies_explicit_blind_retry(
    series, tmp_path, monkeypatch
):

    monkeypatch.setenv("LOGICMUS_FAKE_KEY", "FAKE_ONLY_KEY")
    with fake_http(raw=b"x" * 65) as (url, received):
        config = hosted_config_for(series, url)
        config.hosted.limits.success_bytes = 64
        root = tmp_path / "unknown"
        with pytest.raises(ValueError, match="indeterminate"):
            new_run(config, root)
        assert len(received) == 1
        for policy in ("halt", "retry"):
            with pytest.raises(ValueError, match="indeterminate|retry"):
                resume_run(root, indeterminate_policy=policy)
            assert len(received) == 1
    report = json.loads((root / "report.json").read_text())
    assert report["runner_provenance"]["indeterminate"] == 1
    assert report["runner_provenance"]["attempts_with_unknown_cost"] == 1


def test_hosted_z3_is_blocked_before_transport_or_execution(
    series, tmp_path, monkeypatch
):

    monkeypatch.setenv("LOGICMUS_FAKE_KEY", "FAKE_ONLY_KEY")

    def forbidden(*_args, **_kwargs):
        pytest.fail("hosted Z3 must never execute")

    monkeypatch.setattr(Z3CodeExecutor, "execute", forbidden)
    with fake_http() as (url, received):
        config = hosted_config_for(series, url)
        config.strategies = ["z3"]
        assert preflight(config).jobs  # Schema/request preparation stays offline.
        with pytest.raises(ValueError, match="Stage S|hosted Z3"):
            new_run(config, tmp_path / "blocked")
        assert not received


@pytest.mark.parametrize(
    "change,expected",
    [
        ("extra", "schema_error"),
        ("missing", "schema_error"),
        ("schema", "schema_error"),
        ("refusal", "refusal"),
        ("length", "generation_truncated"),
        ("empty", "empty_response"),
        ("malformed", "json_error"),
        ("model", "model_profile_mismatch"),
        ("model_object", "model_profile_mismatch"),
        ("model_list", "model_profile_mismatch"),
        ("provider", "model_profile_mismatch"),
    ],
)
def test_hosted_cli_processing_failures_are_replayable(
    series, tmp_path, monkeypatch, change, expected
):
    monkeypatch.setenv("LOGICMUS_FAKE_KEY", "FAKE_ONLY_KEY")
    content = {"reasoning": "benign fixture", "is_sat": True, "conflict_core": []}
    response = {
        "id": "gen-fixture",
        "model": "test/model-20261201",
        "provider": "Fixture",
        "choices": [
            {"finish_reason": "stop", "message": {"content": json.dumps(content)}}
        ],
    }
    choice = response["choices"][0]
    if change == "extra":
        content["extra"] = "must reject"
        choice["message"]["content"] = json.dumps(content)
    elif change == "missing":
        del content["conflict_core"]
        choice["message"]["content"] = json.dumps(content)
    elif change == "schema":
        content["is_sat"] = "true"
        choice["message"]["content"] = json.dumps(content)
    elif change == "refusal":
        choice["message"]["refusal"] = "benign refusal fixture"
    elif change == "length":
        choice["finish_reason"] = "length"
    elif change == "empty":
        choice["message"]["content"] = ""
    elif change == "malformed":
        choice["message"]["content"] = "{"
    elif change in {"model", "model_object", "model_list"}:
        response["model"] = {
            "model": "test/other",
            "model_object": {},
            "model_list": [],
        }[change]
        if change != "model":
            response["system_fingerprint"] = []
            response["model_info"] = {"revision": {}, "context_tokens": True}
    else:
        response["provider"] = "Other Fixture"
    root = tmp_path / "failure"
    with fake_http(payload=response) as (url, received):
        path = tmp_path / "config.json"
        path.write_text(hosted_config_for(series, url).model_dump_json())
        result = CliRunner().invoke(
            app, ["experiment-start", "--config", str(path), "--run-dir", str(root)]
        )
        assert result.exit_code == (
            1 if change in {"model", "model_object", "model_list", "provider"} else 0
        ), result.output
        report = json.loads((root / "report.json").read_text())
        assert report["details"]
        assert all(
            d["error_type"] == (None if change == "refusal" else expected)
            for d in report["details"]
        )
        if change == "refusal":
            assert all(d["refusal"] is True for d in report["details"])
        assert all(
            d["metadata"]["hosted"]["usage"]["cost"] is None for d in report["details"]
        )
        count = len(received)
        result = CliRunner().invoke(app, ["experiment-resume", "--run-dir", str(root)])
        assert result.exit_code == (
            1 if change in {"model", "model_object", "model_list", "provider"} else 0
        ), result.output
        assert len(received) == count
        if change in {"model_object", "model_list"}:
            assert_saved_unknown_model(root, report, response)


def assert_saved_unknown_model(root, report, response):
    assert read_snapshot(root, [root / "report.json"]).states
    with RunJournal(root, report["runner_provenance"]["manifest_sha256"]) as journal:
        saved = next(event for event in journal.events if event["kind"] == "response")
        assert saved["response"]["model"] == response["model"]
    trace = report["details"][0]["inference"]["model_profile"]["observed"]
    assert trace["model_id"] is None
    assert trace["system_fingerprint"] is None
    assert trace["revision"] is None
    assert trace["context_tokens"] is None


def test_hosted_resume_identity_drift_denied_before_http(series, tmp_path, monkeypatch):
    monkeypatch.setenv("LOGICMUS_FAKE_KEY", "FAKE_ONLY_KEY")
    with fake_http() as (url, received):
        config = hosted_config_for(series, url)
        root = tmp_path / "drift"
        initialize_run(config, root)
        config.hosted.limits.chunk_bytes = 4096
        with pytest.raises(ValueError, match="Incompatible resume"):
            resume_run(root, config=config)
        assert not received


def test_local_bytes_golden(series):
    config = config_for(series)
    ready = preflight(config)
    body = json.dumps(ready.jobs[0].request["body"], ensure_ascii=False).encode()
    assert (
        hashlib.sha256(body).hexdigest()
        == "a9274a2c46a35615ff26ab0d8c34eb08a1d214ee1c51b34933621244266de342"
    )
    assert "hosted" not in config.model_dump()
    assert "hosted_profile" not in config.models[0].model_dump()


def test_hosted_saved_response_recovers_without_additional_post(
    series, tmp_path, monkeypatch
):
    monkeypatch.setenv("LOGICMUS_FAKE_KEY", "FAKE_ONLY_KEY")
    original = JournalExtractor._hosted_request  # pylint: disable=protected-access

    def interrupted(extractor):
        original(extractor)
        raise KeyboardInterrupt("synthetic interruption after durable response")

    with fake_http() as (url, received):
        root = tmp_path / "recover"
        with monkeypatch.context() as patch:
            patch.setattr(JournalExtractor, "_hosted_request", interrupted)
            with pytest.raises(KeyboardInterrupt):
                new_run(hosted_config_for(series, url), root)
        assert len(received) == 1
        report = json.loads((root / "report.json").read_text())
        assert report["runner_provenance"]["responses_awaiting_processing"] == 1
        resume_run(root)
        assert len(received) == 8  # seven pending jobs; saved job never re-POSTed
        resume_run(root)
        assert len(received) == 8


def test_hosted_cli_deadline_and_rss_bound(series, tmp_path, monkeypatch):

    monkeypatch.setenv("LOGICMUS_FAKE_KEY", "FAKE_ONLY_KEY")
    with fake_http(chunked=True, delay=0.2, raw=b"x" * 1024) as (url, received):
        root = tmp_path / "bounded-cli"
        config = hosted_config_for(series, url)
        config.hosted.limits.http_total_deadline_seconds = 0.5
        config.hosted.limits.cleanup_deadline_seconds = 0.5
        path = tmp_path / "config.json"
        path.write_text(config.model_dump_json())
        stdout = tmp_path / "cli-output.txt"
        exit_code, peak_rss = invoke_cli_measured(
            [
                sys.executable,
                "-m",
                "logicmus_eval.cli",
                "experiment-start",
                "--config",
                str(path),
                "--run-dir",
                str(root),
            ],
            stdout,
        )
        assert exit_code == 1, stdout.read_text()
        assert len(received) == 1
        assert peak_rss < 512 * 1024  # KiB on Linux, includes CLI process peak.
        manifest, _ready = resume_preflight(root)
        with RunJournal(root, manifest["manifest_sha256"]) as journal:
            unknown = next(
                e["hosted_result"]
                for e in journal.events
                if e["kind"] == "hosted_unknown"
            )
        assert unknown["reason"] == "deadline_exceeded"
        assert unknown["observed_bytes"] <= 1024
        assert unknown["elapsed_seconds"] < 1.5
        assert unknown["cleanup"] == "reaped"


def test_hosted_credential_in_config_rejected_before_persistence(
    series, tmp_path, monkeypatch
):
    key = "FAKE_ONLY_KEY"
    monkeypatch.setenv("LOGICMUS_FAKE_KEY", key)
    with fake_http() as (url, received):
        payload = hosted_payload()
        payload["endpoint"] = url.removesuffix("/chat/completions")
        payload["series_manifest"] = str(series[0] / "series.manifest.json")
        profile = payload["models"][0]["hosted_profile"]
        profile["capabilities"]["source"] = key
        profile["capabilities_sha256"] = sha(profile["capabilities"])
        config = RunConfig.model_validate(payload)
        root = tmp_path / "must-not-exist"
        with pytest.raises(ValueError, match="Credential"):
            initialize_run(config, root)
        assert not root.exists()
        assert not received


def invoke_cli_measured(arguments, output):
    with (
        output.open("w") as stream,
        subprocess.Popen(arguments, stdout=stream, stderr=stream) as child,
    ):
        started = time.monotonic()
        while True:
            pid, status, usage = os.wait4(child.pid, os.WNOHANG)
            if pid:
                child.returncode = os.waitstatus_to_exitcode(status)
                return child.returncode, usage.ru_maxrss
            if time.monotonic() - started > 15:
                child.kill()
                pytest.fail("CLI did not terminate within bounded offline setup + I/O")
            time.sleep(0.02)


def test_hosted_content_json_limits_survive_replay(series, tmp_path, monkeypatch):
    monkeypatch.setenv("LOGICMUS_FAKE_KEY", "FAKE_ONLY_KEY")
    # A valid flat response with a large benign list tests the nested JSON node cap.
    content = json.dumps(
        {"reasoning": "fixture", "is_sat": True, "conflict_core": ["fixture"] * 100}
    )
    payload = {
        "model": "test/model-20261201",
        "choices": [{"finish_reason": "stop", "message": {"content": content}}],
    }
    with fake_http(payload=payload) as (url, received):
        config = hosted_config_for(series, url)
        config.hosted.limits.json_nodes = 64
        root = tmp_path / "content-limits"
        report = new_run(config, root)
        assert all(d.error_type.value == "schema_error" for d in report.details)
        assert all("structure limit" in d.error for d in report.details)
        before = len(received)
        assert resume_run(root).details == report.details
        assert len(received) == before


def test_hosted_cli_concrete_temperature_without_reasoning(
    series, tmp_path, monkeypatch
):
    monkeypatch.setenv("LOGICMUS_FAKE_KEY", "FAKE_ONLY_KEY")
    with fake_http() as (url, received):
        payload = hosted_payload()
        payload["series_manifest"] = str(series[0] / "series.manifest.json")
        payload["endpoint"] = url.removesuffix("/chat/completions")
        profile = payload["models"][0]["hosted_profile"]
        profile["capabilities"]["supported_parameters"].append("temperature")
        profile["capabilities_sha256"] = sha(profile["capabilities"])
        generation = payload["models"][0]["generation"]
        generation["temperature"] = 0.0
        del generation["reasoning"]
        path = tmp_path / "concrete.json"
        path.write_text(json.dumps(payload))
        result = CliRunner().invoke(
            app,
            [
                "experiment-start",
                "--config",
                str(path),
                "--run-dir",
                str(tmp_path / "concrete"),
            ],
        )
        assert result.exit_code == 0, result.output
        assert len(received) == 8
        assert all(
            json.loads(body)["temperature"] == 0.0
            and "reasoning" not in json.loads(body)
            for body in received
        )


def test_escaped_fake_credential_in_configuration_is_rejected(
    series, tmp_path, monkeypatch
):
    key = 'FAKE"ONLY_KEY'
    monkeypatch.setenv("LOGICMUS_FAKE_KEY", key)
    with fake_http() as (url, received):
        payload = hosted_payload()
        payload["series_manifest"] = str(series[0] / "series.manifest.json")
        payload["endpoint"] = url.removesuffix("/chat/completions")
        profile = payload["models"][0]["hosted_profile"]
        profile["capabilities"]["source"] = key
        profile["capabilities_sha256"] = sha(profile["capabilities"])
        root = tmp_path / "escaped-key"
        with pytest.raises(ValueError, match="Credential"):
            initialize_run(RunConfig.model_validate(payload), root)
        assert not root.exists()
        assert not received


@pytest.mark.parametrize(
    "mutation",
    [
        "provenance",
        "charging",
        "status",
        "incomplete",
        "response_digest",
        "intent_policy",
        "extra_attempt",
    ],
)
def test_hosted_replay_rejects_inconsistent_typed_evidence(
    series, tmp_path, monkeypatch, mutation
):
    monkeypatch.setenv("LOGICMUS_FAKE_KEY", "FAKE_ONLY_KEY")
    with fake_http(
        status=429 if mutation == "extra_attempt" else 200,
        payload={"model": "test/model-20261201", "choices": [], "usage": {"cost": 0}},
    ) as (url, _received):
        config = hosted_config_for(series, url)
        root = tmp_path / "evidence"
        new_run(config, root)
    manifest, ready = resume_preflight(root)
    with RunJournal(root, manifest["manifest_sha256"]) as journal:
        events = copy.deepcopy(journal.events[:2])
    corrupt_hosted_evidence(events, mutation)
    with pytest.raises(ValueError, match="corrupt"):
        replay(events, ready.jobs)


@pytest.mark.parametrize(
    "status,expected",
    [(302, "api_error"), (429, "api_rate_limit"), (503, "api_unavailable")],
)
def test_hosted_cli_rejections_and_real_redirect_target_never_retry(
    series, tmp_path, monkeypatch, status, expected
):
    monkeypatch.setenv("LOGICMUS_FAKE_KEY", "FAKE_ONLY_KEY")
    with fake_http(
        status=status, location=status == 302, raw=b'{"error":{"code":"fixture"}}'
    ) as (url, received):
        config = hosted_config_for(series, url)
        path = tmp_path / "config.json"
        path.write_text(config.model_dump_json())
        root = tmp_path / "rejections"
        result = CliRunner().invoke(
            app, ["experiment-start", "--config", str(path), "--run-dir", str(root)]
        )
        assert result.exit_code == 0, result.output
        report = json.loads((root / "report.json").read_text())
        assert all(item["error_type"] == expected for item in report["details"])
        assert len(received) == 8
        assert received.methods == [("POST", "/api/v1/chat/completions")] * 8
        result = CliRunner().invoke(app, ["experiment-resume", "--run-dir", str(root)])
        assert result.exit_code == 0, result.output
        assert len(received.methods) == 8


def corrupt_hosted_evidence(events, mutation):
    result = events[1]["hosted_result"]
    if mutation == "provenance":
        result["observation"]["requested_model"] = "test/other"
    elif mutation == "charging":
        result["charging"] = "unknown"
    elif mutation == "status":
        result["http_status"] = 503
    elif mutation == "incomplete":
        result["incomplete"] = True
    elif mutation == "response_digest":
        result["response_sha256"] = "0" * 64
    elif mutation == "intent_policy":
        events[0]["cycle_attempt"] = 2
        events[0]["invocation_origin"] = "injected-completion"
    else:
        extra = copy.deepcopy(events[0])
        extra["attempt"] = 2
        extra["cycle_attempt"] = 2
        events.append(extra)


def test_hosted_crash_after_intent_halts_without_resend_or_retry_hint(
    series, tmp_path, monkeypatch
):
    monkeypatch.setenv("LOGICMUS_FAKE_KEY", "FAKE_ONLY_KEY")

    def interrupted(**_kwargs):
        raise KeyboardInterrupt("controlled fixture after durable intent, before I/O")

    with fake_http() as (url, received):
        root = tmp_path / "intent-crash"
        with monkeypatch.context() as patch:
            patch.setattr(inference, "request_hosted", interrupted)
            with pytest.raises(KeyboardInterrupt):
                new_run(hosted_config_for(series, url), root)
        for policy in ("halt", "retry"):
            result = CliRunner().invoke(
                app,
                [
                    "experiment-resume",
                    "--run-dir",
                    str(root),
                    "--indeterminate-policy",
                    policy,
                ],
            )
            assert result.exit_code == 1
            assert "choose retry" not in result.output
            assert "forbidden" in result.output or "halted" in result.output
            assert not received
        report = json.loads((root / "report.json").read_text())
        assert report["runner_provenance"]["indeterminate"] == 1
        assert report["runner_provenance"]["http_attempts"] == 1


def test_resume_help_explains_local_only_retry():
    result = CliRunner().invoke(app, ["experiment-resume", "--help"])
    assert result.exit_code == 0
    assert "local-only" in result.output


def test_structured_content_masking_preserves_schema_rejection(
    series, tmp_path, monkeypatch
):
    monkeypatch.setenv("LOGICMUS_FAKE_KEY", "FAKE_ONLY_KEY")
    content = json.dumps(
        {
            "reasoning": "fixture",
            "is_sat": True,
            "conflict_core": [],
            "authorization": "STRUCTURED_PLACEHOLDER",
        }
    )
    payload = {
        "model": "test/model-20261201",
        "choices": [{"finish_reason": "stop", "message": {"content": content}}],
    }
    with fake_http(payload=payload) as (url, _received):
        root = tmp_path / "masked-content"
        report = new_run(hosted_config_for(series, url), root)
    assert all(detail.error_type.value == "schema_error" for detail in report.details)
    assert all(
        b"STRUCTURED_PLACEHOLDER" not in path.read_bytes()
        for path in root.rglob("*")
        if path.is_file()
    )
