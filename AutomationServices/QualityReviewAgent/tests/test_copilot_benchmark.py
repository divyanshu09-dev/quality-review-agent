"""Copilot benchmark tests with no credentials, runtime, or network access."""

import asyncio
from copy import deepcopy
import json
import inspect
from types import SimpleNamespace

import pytest

import benchmark_slm
import copilot_benchmark
from QualityReviewAgent.engine.pipeline import copilot_classifier


def test_copilot_accepts_builtin_corpus_with_reviewer_labels():
    dataset = benchmark_slm.synthetic_cases()
    dataset["cases"][0].update(reviewer_label="ERROR", reviewer_id="synthetic-reviewer")
    before = deepcopy(dataset)
    cases = benchmark_slm.validate_copilot_cases(dataset)
    assert len(cases) == 200
    assert cases[0]["reviewer_label"] == "ERROR"
    assert dataset == before


@pytest.mark.parametrize("change", ["value", "extra", "family", "case_id", "split"])
def test_copilot_rejects_modified_content_despite_synthetic_flag(change):
    dataset = benchmark_slm.synthetic_cases()
    dataset["cases"] = dataset["cases"][:1]
    case = dataset["cases"][0]
    if change == "value":
        case["finding"]["target_value_original"] = "Unapproved document content"
    elif change == "extra":
        case["finding"]["unexpected_context"] = "Unapproved document content"
    else:
        case[change] = "holdout" if change == "split" else "custom"
    with pytest.raises(ValueError, match="unchanged built-in synthetic"):
        benchmark_slm.validate_copilot_cases(dataset)


def test_copilot_accepts_canonical_subset_without_reordering():
    dataset = benchmark_slm.synthetic_cases()
    dataset["cases"] = [dataset["cases"][110], dataset["cases"][0]]
    assert [case["case_id"] for case in benchmark_slm.validate_copilot_cases(dataset)] == [
        "heading_case-01", "count-01",
    ]


def event(kind, **fields):
    return SimpleNamespace(type=kind, data=SimpleNamespace(**fields), id="event-1", agent_id=None)


class FakeSession:
    def __init__(self, configuration, reply="ERROR", events=(), wait=False):
        self.configuration = configuration
        self.reply = reply
        self.events = events
        self.wait = wait
        self.sent = []
        self.aborted = False
        self.disconnected = False

    async def send_and_wait(self, prompt, **kwargs):
        self.sent.append((prompt, kwargs))
        for recorded_event in self.events:
            self.configuration["on_event"](recorded_event)
        if self.wait:
            await asyncio.Event().wait()
        if isinstance(self.reply, Exception):
            raise self.reply
        return event("assistant.message", content=self.reply, model="synthetic-model")

    async def abort(self):
        self.aborted = True

    async def disconnect(self):
        self.disconnected = True


class FakeClient:
    def __init__(self, replies=("ERROR",), events=(), wait=False):
        self.replies = replies
        self.events = events
        self.wait = wait
        self.sessions = []
        self.deleted = []
        self.started = self.stopped = False
        self.model_policy = None
        self.runtime_version = copilot_benchmark.RUNTIME_VERSION

    async def start(self):
        self.started = True

    async def stop(self):
        self.stopped = True

    async def force_stop(self):
        self.stopped = True

    async def get_status(self):
        return SimpleNamespace(version=self.runtime_version)

    async def list_models(self):
        return [SimpleNamespace(id="synthetic-model", name="Synthetic Model", policy=self.model_policy)]

    async def create_session(self, **configuration):
        session = FakeSession(configuration, self.replies[len(self.sessions) % len(self.replies)], self.events, self.wait)
        self.sessions.append(session)
        return session

    async def delete_session(self, session_id):
        self.deleted.append(session_id)


def run_fake(tmp_path, client, count=1, **options):
    cases = benchmark_slm.synthetic_cases()["cases"][:count]
    options.setdefault("max_ai_credits", 30 * options.get("max_cases", 5))
    configuration = copilot_benchmark.CopilotOptions(model="synthetic-model", **options)
    return asyncio.run(copilot_benchmark.run_copilot(
        cases, configuration, tmp_path, client_factory=lambda work, state: client,
    ))


def test_structured_request_uses_existing_isolation_and_preserves_json(tmp_path):
    from QualityReviewAgent.engine.pipeline.copilot_client import run_structured

    client = FakeClient(replies=('{"findings":[]}',), events=(
        event("assistant.usage", model="synthetic-model", api_call_id="structured-1", input_tokens=100),
    ))
    result = asyncio.run(run_structured(
        "Synthetic contextual evidence", model="synthetic-model", directory=tmp_path,
        max_ai_credits=30, client_factory=lambda *_args: client,
    ))
    assert result.status == "model"
    assert result.content == '{"findings":[]}'
    assert result.request_sent and result.usage["input_tokens"] == 100
    assert client.sessions[0].configuration["available_tools"] == []
    assert client.sessions[0].configuration["enable_managed_settings"] is True
    assert client.stopped and list(tmp_path.iterdir()) == []


def test_structured_vision_uses_one_blob_and_the_response_schema(tmp_path, source_pdf):
    import fitz
    from QualityReviewAgent.engine.pipeline.copilot_client import run_structured

    class VisionClient(FakeClient):
        async def list_models(self):
            return [SimpleNamespace(id="synthetic-model", policy=None, capabilities=SimpleNamespace(
                supports=SimpleNamespace(vision=True), limits=SimpleNamespace(vision=SimpleNamespace(
                    max_prompt_images=1, max_prompt_image_size=3 * 1024 * 1024, supported_media_types=["image/png"]))
            ))]

    with fitz.open(source_pdf) as document:
        image = document[0].get_pixmap(alpha=False).tobytes("png")
    client = VisionClient(replies=('{}',))
    schema = {"type": "object"}
    result = asyncio.run(run_structured("Synthetic visual evidence", model="synthetic-model", directory=tmp_path / "runtime",
                                       max_ai_credits=30, image=image, response_schema=schema, client_factory=lambda *_args: client))
    assert result.status == "model"
    options = client.sessions[0].sent[0][1]
    assert options["response_schema"] == schema
    assert len(options["attachments"]) == 1
    assert options["attachments"][0]["type"] == "blob" and options["attachments"][0]["mimeType"] == "image/png"
    assert client.sessions[0].configuration["available_tools"] == []
    assert client.stopped and list((tmp_path / "runtime").iterdir()) == []


def test_structured_vision_rejects_unsupported_model_without_spending(tmp_path):
    from QualityReviewAgent.engine.pipeline.copilot_client import run_structured

    client = FakeClient()
    result = asyncio.run(run_structured("Synthetic image", model="synthetic-model", directory=tmp_path,
                                       max_ai_credits=30, image=b"\x89PNG\r\n\x1a\nsynthetic", client_factory=lambda *_args: client))
    assert result.status == "vision_unavailable" and not result.request_sent
    assert not client.sessions and client.stopped


def test_structured_request_backend_cancellation_aborts_inference(tmp_path):
    from QualityReviewAgent.engine.pipeline.copilot_client import run_structured

    client = FakeClient(wait=True)

    async def execute():
        cancelled = asyncio.Event()

        async def cancel_request():
            await asyncio.sleep(0.01)
            cancelled.set()

        task = asyncio.create_task(cancel_request())
        result = await run_structured("Synthetic evidence", model="synthetic-model", directory=tmp_path,
                                      max_ai_credits=30, cancel=cancelled, client_factory=lambda *_args: client)
        await task
        return result

    result = asyncio.run(execute())
    assert result.status == "cancelled" and result.content is None
    assert result.request_sent and result.usage == {}
    assert client.sessions[0].aborted and client.sessions[0].disconnected and client.stopped


def test_structured_runtime_is_stopped_even_when_session_cleanup_fails(tmp_path):
    from QualityReviewAgent.engine.pipeline.copilot_client import run_structured

    class CleanupFailureClient(FakeClient):
        async def delete_session(self, session_id):
            raise RuntimeError("Synthetic deletion failure")

    client = CleanupFailureClient(replies=('{"findings":[]}',))
    result = asyncio.run(run_structured("Synthetic evidence", model="synthetic-model", directory=tmp_path,
                                         max_ai_credits=30, client_factory=lambda *_args: client))
    assert result.status == "cleanup_error" and result.content is None
    assert client.stopped


@pytest.mark.parametrize("mode", ["tool", "model", "timeout", "minimum", "size"])
def test_structured_request_failures_never_become_findings(tmp_path, mode):
    from QualityReviewAgent.engine.pipeline.copilot_client import MAX_PROMPT_CHARS, run_structured

    events = (event("tool.execution_start"),) if mode == "tool" else (
        (event("session.model_change", new_model="other"),) if mode == "model" else ()
    )
    client = FakeClient(wait=mode == "timeout", events=events)
    request = run_structured(
        "x" * (MAX_PROMPT_CHARS + 1 if mode == "size" else 20), model="synthetic-model", directory=tmp_path,
        max_ai_credits=29 if mode == "minimum" else 30, timeout=0.02 if mode == "timeout" else 90,
        client_factory=lambda *_args: client,
    )
    if mode == "minimum":
        with pytest.raises(ValueError, match="at least 30"):
            asyncio.run(request)
        assert not client.started
    else:
        result = asyncio.run(request)
        assert result.status == {"tool": "tool_blocked", "model": "model_mismatch", "timeout": "timeout", "size": "input_limit"}[mode]
        assert result.content is None


def test_fresh_tool_disabled_sessions_and_original_findings(tmp_path):
    client = FakeClient(("ERROR", "FORMATTING"))
    cases = benchmark_slm.synthetic_cases()["cases"][:2]
    before = deepcopy(cases)
    report, metadata = asyncio.run(copilot_benchmark.run_copilot(
        cases, copilot_benchmark.CopilotOptions(model="synthetic-model", max_ai_credits=150), tmp_path,
        client_factory=lambda work, state: client,
    ))
    assert report.status == "completed"
    assert [outcome.label for outcome in report.outcomes] == ["ERROR", "FORMATTING"]
    assert cases == before
    assert client.started and client.stopped
    assert len(set(client.deleted)) == 2
    assert list(tmp_path.iterdir()) == []
    for session in client.sessions:
        settings = session.configuration
        assert settings["available_tools"] == []
        assert settings["excluded_tools"] == ["builtin:*", "mcp:*", "custom:*"]
        assert settings["enable_managed_settings"] is True
        assert settings["enable_config_discovery"] is False
        assert settings["enable_skills"] is False
        assert settings["enable_session_store"] is False
        assert settings["memory"] == {"enabled": False}
        assert settings["infinite_sessions"] == {"enabled": False}
        assert settings["autopilot"]["max_continues"] == 0
        assert settings["session_limits"]["max_ai_credits"] == 30
        assert session.disconnected and len(session.sent) == 1
        assert "synthetic-reviewer" not in session.sent[0][0]
    assert metadata["cost_usd"] is None


@pytest.mark.parametrize("reply", ["COMMENT", "FORMATTING because", "FORMATTING\nERROR", "", None])
def test_copilot_requires_whole_response_label(tmp_path, reply):
    report, _ = run_fake(tmp_path, FakeClient((reply,)))
    assert report.outcomes[0].status == "invalid_response"
    assert report.outcomes[0].label == "ERROR"
    assert not report.active


def test_usage_counts_once_per_api_call_and_leaves_missing_unknown(tmp_path):
    usage = event("assistant.usage", model="synthetic-model", api_call_id="call-1",
                  input_tokens=123, output_tokens=2, reasoning_tokens=-1, cache_read_tokens=True)
    client = FakeClient(events=(usage, usage))
    report, metadata = run_fake(tmp_path, client)
    assert report.requests[0].usage == {"input_tokens": 123, "output_tokens": 2, "api_calls": 1}
    assert metadata["reported_models"] == ["synthetic-model"]


def test_timeout_aborts_and_stops_remaining_cases(tmp_path):
    client = FakeClient(wait=True)
    report, _ = run_fake(tmp_path, client, count=2, timeout=0.02)
    assert [outcome.status for outcome in report.outcomes] == ["timeout", "not_attempted"]
    assert len(client.sessions) == 1
    assert client.sessions[0].aborted and client.sessions[0].disconnected
    assert client.stopped


def test_model_discovery_authentication_failure_never_sends_a_prompt(tmp_path, monkeypatch):
    from QualityReviewAgent.engine.pipeline.copilot_client import run_structured

    client = FakeClient()
    message = "Request models.list failed with message: Not authenticated. Please authenticate first."
    error = RuntimeError(message)
    error.code = -32603
    error.message = message

    async def list_models():
        raise error

    monkeypatch.setattr(client, "list_models", list_models)
    response = asyncio.run(run_structured(
        "Synthetic test", model="synthetic-model", directory=tmp_path, max_ai_credits=30,
        client_factory=lambda *_args: client,
    ))
    assert response.status == "authentication_error"
    assert not response.request_sent and response.content is None
    assert not client.sessions and client.stopped
    assert copilot_classifier.failure_status(SimpleNamespace(code=-32603, message="Unknown internal error")) == "request_error"
    assert copilot_classifier.failure_status(SimpleNamespace(code=-1, message=message)) == "request_error"


@pytest.mark.parametrize(("recorded_event", "status"), [
    (event("permission.requested"), "tool_blocked"),
    (event("tool.execution_start"), "tool_blocked"),
    (event("session.model_change", new_model="different-model"), "model_mismatch"),
    (event("session.error", status_code=401), "authentication_error"),
    (event("session.error", status_code=403), "policy_denied"),
    (event("session.error", status_code=429), "rate_limited"),
    (event("session.error", status_code=402), "budget_exceeded"),
])
def test_unsafe_events_abort_inflight_work_and_stop_run(tmp_path, recorded_event, status):
    client = FakeClient(events=(recorded_event,), wait=True)
    report, _ = run_fake(tmp_path, client, count=2)
    assert [outcome.status for outcome in report.outcomes] == [status, "not_attempted"]
    assert client.sessions[0].aborted and client.stopped


def test_unapproved_input_never_constructs_client(tmp_path):
    cases = benchmark_slm.synthetic_cases()["cases"][:1]
    cases[0]["finding"]["message"] = "Unapproved document text"
    with pytest.raises(ValueError, match="unchanged built-in"):
        asyncio.run(copilot_benchmark.run_copilot(
            cases, copilot_benchmark.CopilotOptions(model="synthetic-model"), tmp_path,
            client_factory=lambda work, state: pytest.fail("Must not start a client"),
        ))


def test_policy_disabled_model_never_starts_generation(tmp_path):
    client = FakeClient()
    client.model_policy = SimpleNamespace(state="disabled")
    with pytest.raises(ValueError, match="unavailable or prohibited"):
        run_fake(tmp_path, client)
    assert client.sessions == [] and client.stopped


def test_runtime_mismatch_never_starts_generation(tmp_path):
    client = FakeClient()
    client.runtime_version = "different-version"
    with pytest.raises(ValueError, match="runtime version"):
        run_fake(tmp_path, client)
    assert client.sessions == [] and client.stopped


def test_model_listing_uses_no_generation_sessions(tmp_path):
    client = FakeClient()
    report, metadata = asyncio.run(copilot_benchmark.run_copilot(
        benchmark_slm.synthetic_cases()["cases"][:1], copilot_benchmark.CopilotOptions(), tmp_path,
        list_models=True, client_factory=lambda work, state: client,
    ))
    assert report.status == "not_run" and not client.sessions
    assert metadata["available_models"] == [{"id": "synthetic-model", "name": "Synthetic Model"}]
    assert client.stopped


def copilot_args(*extra):
    return ["--backend", "copilot", "--allow-network", "--confirm-copilot-policy",
            "--model", "synthetic-model", "--max-ai-credits", "150", *extra]


@pytest.mark.parametrize(("max_cases", "max_ai_credits"), [(1, 1), (1, 29), (2, 59), (5, 149)])
def test_credit_minimum_rejected_before_client_creation(tmp_path, max_cases, max_ai_credits):
    options = copilot_benchmark.CopilotOptions(
        model="synthetic-model", max_cases=max_cases, max_ai_credits=max_ai_credits,
    )
    with pytest.raises(copilot_benchmark.CopilotSetupError, match="at least .* AI credits"):
        asyncio.run(copilot_benchmark.run_copilot(
            benchmark_slm.synthetic_cases()["cases"][:1], options, tmp_path,
            client_factory=lambda work, state: pytest.fail("Unexpected client"),
        ))
    assert list(tmp_path.iterdir()) == []


def test_review_credit_minimum_is_not_silently_increased():
    with pytest.raises(ValueError, match="at least 90 AI credits"):
        copilot_classifier.ReviewConfiguration(enabled=True, max_findings=3, max_ai_credits=89)
    configuration = copilot_classifier.ReviewConfiguration(enabled=True, max_findings=3, max_ai_credits=90)
    assert configuration.max_ai_credits == 90


def test_cli_records_copilot_usage_without_ollama_settings(monkeypatch, tmp_path):
    client = FakeClient(events=(event("assistant.usage", model="synthetic-model", api_call_id="call-1",
                                     input_tokens=200, output_tokens=2),))
    monkeypatch.setattr(benchmark_slm, "APP_DIR", tmp_path)
    monkeypatch.setattr(copilot_benchmark, "create_client", lambda work, state: client)
    assert benchmark_slm.main(copilot_args("--output", "copilot.json")) == 0
    result = json.loads((tmp_path / ".local/evaluation/copilot.json").read_text())
    assert result["metrics"]["cases"] == 5
    assert result["metrics"]["usage"]["input_tokens"]["observed_total"] == 1000
    assert result["metrics"]["usage"]["cache_read_tokens"]["unknown_requests"] == 5
    assert "prompt_eval_count" not in result["metrics"]["usage"]
    assert "num_predict" not in result["configuration"]
    assert result["configuration"]["max_output_tokens"] is None
    assert result["metrics"]["model_only_accuracy"] is None
    assert "Target value:" not in json.dumps(result)


@pytest.mark.parametrize("arguments", [
    ["--backend", "copilot"],
    ["--backend", "copilot", "--allow-network"],
    ["--backend", "copilot", "--allow-network", "--confirm-copilot-policy", "--model", "synthetic-model"],
    copilot_args("--model", "auto"),
    copilot_args("--concurrency", "2"),
    copilot_args("--deduplicate"),
    copilot_args("--num-predict", "5"),
    copilot_args("--url", "https://unused.invalid"),
    copilot_args("--split", "holdout"),
    copilot_args("--max-ai-credits", "nan"),
    copilot_args("--max-ai-credits", "0"),
])
def test_cli_gates_before_starting_client(monkeypatch, tmp_path, arguments):
    monkeypatch.setattr(benchmark_slm, "APP_DIR", tmp_path)
    monkeypatch.setattr(copilot_benchmark, "create_client", lambda work, state: pytest.fail("Unexpected client"))
    with pytest.raises((SystemExit, ValueError)):
        benchmark_slm.main(arguments)


def test_cli_existing_output_stops_before_network(monkeypatch, tmp_path):
    monkeypatch.setattr(benchmark_slm, "APP_DIR", tmp_path)
    benchmark_slm.write_artifact("existing.json", {"unchanged": True})
    monkeypatch.setattr(copilot_benchmark, "create_client", lambda work, state: pytest.fail("Unexpected client"))
    with pytest.raises(FileExistsError):
        benchmark_slm.main(copilot_args("--output", "existing.json"))


def test_failed_cli_writes_honest_report_and_returns_failure(monkeypatch, tmp_path):
    client = FakeClient((RuntimeError("SYNTHETIC_PRIVATE_ERROR"),))
    monkeypatch.setattr(benchmark_slm, "APP_DIR", tmp_path)
    monkeypatch.setattr(copilot_benchmark, "create_client", lambda work, state: client)
    assert benchmark_slm.main(copilot_args("--output", "failed.json")) == 2
    content = (tmp_path / ".local/evaluation/failed.json").read_text()
    result = json.loads(content)
    assert result["status"] == "failed"
    assert result["metrics"]["outcome_counts"] == {"request_error": 1, "not_attempted": 4}
    assert "SYNTHETIC_PRIVATE_ERROR" not in content


def test_missing_credential_does_not_import_sdk(monkeypatch, tmp_path):
    monkeypatch.delenv("COPILOT_GITHUB_TOKEN", raising=False)
    with pytest.raises(ValueError, match="fresh COPILOT_GITHUB_TOKEN"):
        copilot_benchmark.create_client(tmp_path, tmp_path)


def test_local_env_file_is_explicit_and_does_not_export_other_keys(monkeypatch, tmp_path):
    pytest.importorskip("dotenv")
    credential_file = tmp_path / "copilot.env"
    credential_file.write_text("COPILOT_GITHUB_TOKEN=synthetic-test-credential\nUNRELATED_SECRET=not-exported\n")
    monkeypatch.setenv("COPILOT_GITHUB_TOKEN", "different-ambient-credential")
    monkeypatch.delenv("UNRELATED_SECRET", raising=False)
    assert copilot_benchmark.load_credential(credential_file) == "synthetic-test-credential"
    assert copilot_classifier.os.environ["COPILOT_GITHUB_TOKEN"] == "different-ambient-credential"
    assert "UNRELATED_SECRET" not in copilot_classifier.os.environ


def test_env_file_does_not_interpolate_ambient_secrets(monkeypatch, tmp_path):
    pytest.importorskip("dotenv")
    credential_file = tmp_path / "copilot.env"
    credential_file.write_text("COPILOT_GITHUB_TOKEN=${UNRELATED_SECRET}\n")
    monkeypatch.setenv("UNRELATED_SECRET", "not-for-copilot")
    assert copilot_benchmark.load_credential(credential_file) == "${UNRELATED_SECRET}"


def test_installed_sdk_accepts_session_settings_without_startup(tmp_path):
    sdk = pytest.importorskip("copilot")
    client = FakeClient()
    run_fake(tmp_path, client)
    settings = client.sessions[0].configuration
    inspect.signature(sdk.CopilotClient.create_session).bind(None, **settings)
    denial = settings["on_permission_request"](SimpleNamespace(managed_approval_required=True), {})
    assert type(denial).__name__ == "PermissionDecisionReject"


def test_runtime_constructor_excludes_ambient_credentials_and_uses_pinned_path(monkeypatch, tmp_path):
    sdk = pytest.importorskip("copilot")
    runtime = tmp_path / "copilot-runtime.exe"
    runtime.touch()
    monkeypatch.setenv("COPILOT_CLI_PATH", str(runtime))
    monkeypatch.setenv("COPILOT_GITHUB_TOKEN", "synthetic-test-credential")
    monkeypatch.setenv("GH_TOKEN", "wrong-ambient-account")
    monkeypatch.setenv("GITHUB_TOKEN", "wrong-ambient-account")
    monkeypatch.setenv("COPILOT_API_URL", "https://unapproved.invalid")
    monkeypatch.setattr(copilot_classifier, "version", lambda name: copilot_benchmark.SDK_VERSION)
    captured = {}

    def capture(**kwargs):
        captured.update(kwargs)
        return FakeClient()

    original_constructor = sdk.CopilotClient
    monkeypatch.setattr(sdk, "CopilotClient", capture)
    copilot_benchmark.create_client(tmp_path / "work", tmp_path / "state")
    inspect.signature(original_constructor).bind(**captured)
    assert captured["github_token"] == "synthetic-test-credential"
    assert captured["use_logged_in_user"] is False
    assert captured["mode"] == "empty"
    assert captured["connection"].path == str(runtime)
    assert captured["env"]["COPILOT_SKIP_CLI_DOWNLOAD"] == "1"
    assert captured["env"]["COPILOT_GITHUB_TELEMETRY_DISABLED"] == "true"
    assert not {"GH_TOKEN", "GITHUB_TOKEN", "COPILOT_API_URL"} & captured["env"].keys()


def test_missing_runtime_is_not_downloaded(monkeypatch, tmp_path):
    pytest.importorskip("copilot")
    monkeypatch.setenv("COPILOT_CLI_PATH", str(tmp_path / "absent-runtime.exe"))
    monkeypatch.setenv("COPILOT_GITHUB_TOKEN", "synthetic-test-credential")
    monkeypatch.setattr(copilot_classifier, "version", lambda name: copilot_benchmark.SDK_VERSION)
    with pytest.raises(copilot_benchmark.CopilotSetupError, match="automatic downloads are disabled"):
        copilot_benchmark.create_client(tmp_path, tmp_path)


def test_partial_usage_does_not_claim_complete_token_totals(tmp_path):
    first = event("assistant.usage", model="synthetic-model", api_call_id="call-1", input_tokens=123, output_tokens=2)
    second = event("assistant.usage", model="synthetic-model", api_call_id="call-2", output_tokens=3)
    report, _ = run_fake(tmp_path, FakeClient(events=(first, second)))
    assert report.requests[0].usage == {"output_tokens": 5, "api_calls": 2}


def test_truncated_model_output_is_not_a_formatting_prediction(tmp_path):
    usage = event("assistant.usage", model="synthetic-model", api_call_id="call-1", finish_reason="length")
    report, _ = run_fake(tmp_path, FakeClient(("FORMATTING",), events=(usage,)))
    assert report.outcomes[0].label == "ERROR"
    assert report.outcomes[0].status == "truncated"


def test_cleanup_failure_prevents_success_and_further_requests(tmp_path):
    class BrokenCleanupClient(FakeClient):
        async def delete_session(self, session_id):
            raise RuntimeError("SYNTHETIC_PRIVATE_ERROR")

    client = BrokenCleanupClient()
    report, _ = run_fake(tmp_path, client, count=2)
    assert [outcome.status for outcome in report.outcomes] == ["cleanup_error", "not_attempted"]
    assert not report.active and client.stopped


def test_holdout_requires_confirmation_at_adapter_boundary(tmp_path):
    cases = benchmark_slm.synthetic_cases()["cases"][-1:]
    with pytest.raises(copilot_benchmark.CopilotSetupError, match="holdout"):
        asyncio.run(copilot_benchmark.run_copilot(
            cases, copilot_benchmark.CopilotOptions(model="synthetic-model"), tmp_path,
            client_factory=lambda work, state: pytest.fail("Unexpected client"),
        ))


def test_usage_without_stable_call_identity_remains_unknown(tmp_path):
    identified = event("assistant.usage", model="synthetic-model", api_call_id="call-1", input_tokens=123)
    unidentified = event("assistant.usage", model="synthetic-model", input_tokens=123)
    report, _ = run_fake(tmp_path, FakeClient(events=(identified, unidentified)))
    assert report.requests[0].usage == {}
    assert report.active


def test_late_policy_error_during_disconnect_invalidates_reply(monkeypatch, tmp_path):
    async def disconnect_with_error(session):
        session.configuration["on_event"](event("session.error", status_code=403))
        session.disconnected = True

    monkeypatch.setattr(FakeSession, "disconnect", disconnect_with_error)
    client = FakeClient(("FORMATTING",))
    report, _ = run_fake(tmp_path, client, count=2)
    assert [outcome.status for outcome in report.outcomes] == ["policy_denied", "not_attempted"]
    assert not report.active
    assert report.outcomes[0].label == "ERROR"


def prepare_review(monkeypatch, tmp_path, **changes):
    values = dict(enabled=True, model="synthetic-model", max_ai_credits=60,
                  policy_approved=True, token_rotation_confirmed=True,
                  runtime_directory=tmp_path, max_findings=2)
    values.update(changes)
    monkeypatch.setattr(copilot_classifier, "_review_configuration", copilot_classifier.ReviewConfiguration(**values))
    monkeypatch.setattr(copilot_classifier, "_review_cleanup_failed", False)
    monkeypatch.setattr(copilot_classifier, "check_configuration", lambda path: {"configured": True})


@pytest.mark.parametrize(("changes", "reason"), [
    ({"enabled": False}, "server_disabled"),
    ({"policy_approved": False}, "policy_confirmation_required"),
    ({"token_rotation_confirmed": False}, "fresh_credential_required"),
    ({"model": ""}, "model_required"),
    ({"max_ai_credits": None}, "credit_approval_required"),
])
def test_review_gates_never_construct_client(monkeypatch, tmp_path, changes, reason):
    prepare_review(monkeypatch, tmp_path, **changes)
    monkeypatch.setattr(copilot_classifier, "create_client", lambda *args, **kwargs: pytest.fail("Unexpected client"))
    report = asyncio.run(copilot_classifier.classify_review([
        benchmark_slm.Finding.model_validate(benchmark_slm.synthetic_cases()["cases"][0]["finding"]),
    ]))
    assert report.status == "unavailable"
    assert report.metadata["reason"] == reason
    assert not report.active


def test_review_limit_keeps_all_findings_and_reports_usage(monkeypatch, tmp_path):
    prepare_review(monkeypatch, tmp_path)
    client = FakeClient(events=(event("assistant.usage", model="synthetic-model", api_call_id="call-1",
                                     input_tokens=100, output_tokens=2),))
    monkeypatch.setattr(copilot_classifier, "create_client", lambda *args, **kwargs: client)
    findings = [benchmark_slm.Finding.model_validate(case["finding"]) for case in benchmark_slm.synthetic_cases()["cases"][110:113]]
    before = [finding.model_dump(exclude={"ai_classification"}) for finding in findings]
    report = asyncio.run(copilot_classifier.classify_review(findings))
    assert report.status == "partial"
    assert report.metadata["reason"] == "finding_limit"
    assert len(findings) == 3 and findings[-1].ai_classification is None
    assert before == [finding.model_dump(exclude={"ai_classification"}) for finding in findings]
    assert len(client.sessions) == 2
    assert report.metadata["usage"]["input_tokens"]["observed_total"] == 200


def test_copilot_requires_request_opt_in_even_when_server_enabled(monkeypatch):
    from QualityReviewAgent.engine.pipeline import slm_filter

    monkeypatch.setenv("AI_LAYER_ENABLED", "true")
    monkeypatch.setenv("AI_LAYER_PROVIDER", "copilot")
    monkeypatch.setattr(copilot_classifier, "classify_review", lambda *args: pytest.fail("Unrequested AI"))
    assert asyncio.run(slm_filter.classify_findings_with_report([])).status == "disabled"


def test_primary_review_mode_cannot_bypass_job_allowance_through_legacy_classifier(monkeypatch, tmp_path):
    from dataclasses import replace

    prepare_review(monkeypatch, tmp_path)
    monkeypatch.setattr(copilot_classifier, "_review_configuration",
                        replace(copilot_classifier.get_review_configuration(), primary_only=True))
    monkeypatch.setattr(copilot_classifier, "create_client", lambda *_args, **_kwargs: pytest.fail("Legacy budget bypass"))
    finding = benchmark_slm.Finding.model_validate(benchmark_slm.synthetic_cases()["cases"][110]["finding"])
    report = asyncio.run(copilot_classifier.classify_review([finding]))
    assert report.metadata["reason"] == "primary_review_only"
    assert not report.requests
    assert copilot_classifier.review_status(primary=True)["available"] is True


def test_review_concurrent_work_is_not_started(monkeypatch, tmp_path):
    prepare_review(monkeypatch, tmp_path)
    findings = [benchmark_slm.Finding.model_validate(benchmark_slm.synthetic_cases()["cases"][110]["finding"])]
    with copilot_classifier._review_lock:
        report = asyncio.run(copilot_classifier.classify_review(findings))
    assert report.metadata["reason"] == "busy" and not report.requests


def test_review_auth_failure_retains_findings_without_raw_error(monkeypatch, tmp_path):
    prepare_review(monkeypatch, tmp_path)

    class UnauthorizedClient(FakeClient):
        async def list_models(self):
            error = RuntimeError("PRIVATE_CREDENTIAL_RESPONSE")
            error.status_code = 401
            raise error

    monkeypatch.setattr(copilot_classifier, "create_client", lambda *args, **kwargs: UnauthorizedClient())
    finding = benchmark_slm.Finding.model_validate(benchmark_slm.synthetic_cases()["cases"][110]["finding"])
    report = asyncio.run(copilot_classifier.classify_review([finding]))
    assert report.status == "failed" and report.metadata["reason"] == "authentication_error"
    assert finding.ai_classification is None
    assert "PRIVATE_CREDENTIAL_RESPONSE" not in json.dumps(report.metadata)


def test_shutdown_failure_retains_observed_usage_and_invalidates_labels(monkeypatch, tmp_path):
    prepare_review(monkeypatch, tmp_path)

    class ShutdownFailureClient(FakeClient):
        async def stop(self):
            raise RuntimeError("PRIVATE_SHUTDOWN_ERROR")

        async def force_stop(self):
            raise RuntimeError("PRIVATE_SHUTDOWN_ERROR")

    client = ShutdownFailureClient(events=(event("assistant.usage", model="synthetic-model",
                                                 api_call_id="call-1", input_tokens=37),))
    monkeypatch.setattr(copilot_classifier, "create_client", lambda *args, **kwargs: client)
    finding = benchmark_slm.Finding.model_validate(benchmark_slm.synthetic_cases()["cases"][110]["finding"])
    report = asyncio.run(copilot_classifier.classify_review([finding]))
    assert report.status == "failed" and not report.active
    assert report.metadata["reason"] == "cleanup_error"
    assert report.metadata["usage"]["input_tokens"]["observed_total"] == 37
    assert report.counts["requests"] == 1
    assert finding.ai_classification == "ERROR"
    assert "PRIVATE_SHUTDOWN_ERROR" not in json.dumps(report.metadata)
    assert copilot_classifier.review_status()["available"] is False
    assert copilot_classifier.review_status()["reason"] == "cleanup_error"


def test_temporary_cleanup_failure_keeps_usage_and_blocks_next_review(monkeypatch, tmp_path):
    prepare_review(monkeypatch, tmp_path)
    original_cleanup = copilot_classifier.tempfile.TemporaryDirectory.cleanup

    def failed_cleanup(directory):
        original_cleanup(directory)
        raise PermissionError("PRIVATE_DIRECTORY_PATH")

    monkeypatch.setattr(copilot_classifier.tempfile.TemporaryDirectory, "cleanup", failed_cleanup)
    client = FakeClient(events=(event("assistant.usage", model="synthetic-model", api_call_id="call-1", output_tokens=2),))
    monkeypatch.setattr(copilot_classifier, "create_client", lambda *args, **kwargs: client)
    finding = benchmark_slm.Finding.model_validate(benchmark_slm.synthetic_cases()["cases"][110]["finding"])
    report = asyncio.run(copilot_classifier.classify_review([finding]))
    assert report.status == "failed"
    assert report.metadata["usage"]["output_tokens"]["observed_total"] == 2
    assert "PRIVATE_DIRECTORY_PATH" not in json.dumps(report.metadata)
    blocked = asyncio.run(copilot_classifier.classify_review([finding]))
    assert blocked.status == "unavailable" and blocked.metadata["reason"] == "cleanup_error"
    assert len(client.sessions) == 1


def test_review_only_sends_evidenced_interpretive_findings(monkeypatch, tmp_path):
    prepare_review(monkeypatch, tmp_path)
    client = FakeClient(("FORMATTING",))
    monkeypatch.setattr(copilot_classifier, "create_client", lambda *args, **kwargs: client)
    cases = benchmark_slm.synthetic_cases()["cases"]
    findings = [benchmark_slm.Finding.model_validate(cases[index]["finding"]) for index in (0, 110)]
    findings.append(benchmark_slm.Finding.model_validate({
        "finding_id": "unresolved", "severity": "warning", "category": "source_resolution", "message": "Not verified",
    }))
    report = asyncio.run(copilot_classifier.classify_review(findings))
    assert len(client.sessions) == 1
    assert report.status == "completed"
    assert [finding.ai_classification for finding in findings] == [None, "FORMATTING", None]
    assert report.metadata["eligible_findings"] == 1
    assert report.metadata["skipped_findings"] == 2
    assert report.counts["requests"] == 1


def test_numeric_only_review_does_not_start_runtime(monkeypatch, tmp_path):
    prepare_review(monkeypatch, tmp_path)
    monkeypatch.setattr(copilot_classifier, "create_client", lambda *args, **kwargs: pytest.fail("Unnecessary model call"))
    finding = benchmark_slm.Finding.model_validate(benchmark_slm.synthetic_cases()["cases"][0]["finding"])
    report = asyncio.run(copilot_classifier.classify_review([finding]))
    assert report.status == "skipped"
    assert report.metadata["reason"] == "no_eligible_findings"
    assert finding.ai_classification is None


def test_model_catalog_requires_successful_cleanup(tmp_path):
    class ShutdownFailureClient(FakeClient):
        async def stop(self):
            raise RuntimeError("PRIVATE_SHUTDOWN_ERROR")

        async def force_stop(self):
            raise RuntimeError("PRIVATE_SHUTDOWN_ERROR")

    with pytest.raises(copilot_benchmark.CopilotSetupError, match="cleanup failed"):
        asyncio.run(copilot_benchmark.run_copilot(
            benchmark_slm.synthetic_cases()["cases"][:1], copilot_benchmark.CopilotOptions(), tmp_path,
            list_models=True, client_factory=lambda *args: ShutdownFailureClient(),
        ))