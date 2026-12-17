"""Optional, isolated Copilot SDK classification of deterministic findings."""

import asyncio
from collections import Counter
from dataclasses import dataclass, replace
from functools import partial
from importlib.metadata import PackageNotFoundError, version
import math
import os
from pathlib import Path
import platform
import tempfile
import threading
from time import perf_counter
import uuid

from . import slm_filter


SDK_VERSION = "1.0.28"
RUNTIME_VERSION = "1.0.105"
MIN_SESSION_AI_CREDITS = 30.0
TOKEN_FIELDS = (
    "input_tokens", "output_tokens", "cache_read_tokens", "cache_write_tokens",
    "reasoning_tokens",
)
USAGE_FIELDS = TOKEN_FIELDS + ("reported_nano_aiu", "api_calls")
_ENVIRONMENT_KEYS = {
    "PATH", "SYSTEMROOT", "WINDIR", "COMSPEC", "PATHEXT", "TEMP", "TMP",
    "LOCALAPPDATA", "APPDATA", "USERPROFILE", "HOME", "HTTP_PROXY", "HTTPS_PROXY",
    "NO_PROXY", "SSL_CERT_FILE", "SSL_CERT_DIR", "NODE_EXTRA_CA_CERTS",
    "NODE_USE_SYSTEM_CA",
}


class CopilotSetupError(ValueError):
    """A configuration error whose message contains no supplied credentials."""


@dataclass(frozen=True)
class CopilotOptions:
    model: str = ""
    prompt_version: str = "compact-v1"
    max_cases: int = 5
    timeout: float = 30.0
    run_timeout: float = 180.0
    max_ai_credits: float = 1.0
    max_input_chars: int = 24000

    def __post_init__(self):
        if self.model.lower() == "auto":
            raise ValueError("Choose an explicit Copilot model, not auto")
        if self.prompt_version not in ("legacy", "compact-v1"):
            raise ValueError("Unknown prompt version")
        if type(self.max_cases) is not int or not 1 <= self.max_cases <= 200:
            raise ValueError("Copilot max-cases must be between 1 and 200")
        for value in (self.timeout, self.run_timeout, self.max_ai_credits):
            if isinstance(value, bool) or not math.isfinite(value) or value <= 0:
                raise ValueError("Timeouts and credit allowance must be finite and positive")
        if self.max_input_chars < 1:
            raise ValueError("Input limit must be positive")


@dataclass(frozen=True)
class ReviewConfiguration:
    enabled: bool = False
    model: str = ""
    max_ai_credits: float | None = None
    max_findings: int = 10
    policy_approved: bool = False
    token_rotation_confirmed: bool = False
    env_file: Path | None = None
    runtime_directory: Path | None = None
    primary_only: bool = False

    def __post_init__(self):
        if type(self.max_findings) is not int or not 1 <= self.max_findings <= 10:
            raise ValueError("Local Copilot reviews support between 1 and 10 findings")
        if self.max_ai_credits is not None:
            if (type(self.max_ai_credits) not in (int, float)
                    or not math.isfinite(self.max_ai_credits) or self.max_ai_credits <= 0):
                raise ValueError("The approved credit allowance must be finite and positive")
            minimum_credits = MIN_SESSION_AI_CREDITS * self.max_findings
            if self.enabled and self.max_ai_credits < minimum_credits:
                raise ValueError(
                    f"Copilot requires at least {minimum_credits:g} AI credits for a "
                    f"{self.max_findings}-finding limit (30 per session); limits are not increased automatically"
                )
        if self.model.lower() == "auto":
            raise ValueError("An exact Copilot model is required")


_review_configuration = ReviewConfiguration()
_review_lock = threading.Lock()
_review_cleanup_failed = False


def configure_review(configuration):
    global _review_configuration, _review_cleanup_failed
    _review_configuration = configuration
    _review_cleanup_failed = False


def get_review_configuration():
    return _review_configuration


def review_status(*, primary=False):
    configuration = _review_configuration
    result = {
        "provider": "copilot", "available": False, "authentication": "unverified",
        "model": configuration.model or None, "max_findings": configuration.max_findings,
        "max_ai_credits": configuration.max_ai_credits, "run_timeout_seconds": 60,
        "reason": "server_disabled",
    }
    if not configuration.enabled:
        return result
    if configuration.primary_only and not primary:
        result["reason"] = "primary_review_only"
    elif _review_cleanup_failed:
        result["reason"] = "cleanup_error"
    elif not configuration.policy_approved:
        result["reason"] = "policy_confirmation_required"
    elif not configuration.token_rotation_confirmed:
        result["reason"] = "fresh_credential_required"
    elif not configuration.model:
        result["reason"] = "model_required"
    elif configuration.max_ai_credits is None:
        result["reason"] = "credit_approval_required"
    elif configuration.runtime_directory is None:
        result["reason"] = "configuration_error"
    else:
        try:
            check_configuration(configuration.env_file)
        except Exception:
            result["reason"] = "configuration_error"
        else:
            result.update(available=True, reason="configured_unverified")
    return result


def summarize_usage(requests):
    sent = [outcome for outcome in requests if outcome.request_sent]
    usage = {}
    for name in USAGE_FIELDS:
        known = [outcome.usage[name] for outcome in sent if name in outcome.usage]
        usage[name] = {"observed_total": sum(known) if known else None,
                       "known_requests": len(known), "unknown_requests": len(sent) - len(known)}
    return usage


async def classify_review(findings):
    global _review_cleanup_failed
    for finding in findings:
        finding.ai_classification = None
    configuration = _review_configuration
    readiness = review_status()
    eligible_indices = [
        index for index, finding in enumerate(findings)
        if finding.category.value in {"text_mismatch", "precision_mismatch", "header_mismatch"}
        and finding.target_value_original and finding.source_value_original
    ]
    metadata = {"provider": "copilot", "model": readiness["model"], "reason": readiness["reason"],
                "max_ai_credits": configuration.max_ai_credits, "max_findings": configuration.max_findings,
                "eligible_findings": len(eligible_indices), "skipped_findings": len(findings) - len(eligible_indices),
                "cost_usd": None, "usage": {}, "elapsed_seconds": 0.0}
    if not readiness["available"]:
        return slm_filter.ClassificationReport("unavailable", metadata=metadata)
    if not findings:
        metadata["reason"] = "no_findings"
        return slm_filter.ClassificationReport("skipped", metadata=metadata)
    if not eligible_indices:
        metadata["reason"] = "no_eligible_findings"
        return slm_filter.ClassificationReport("skipped", metadata=metadata)
    if not _review_lock.acquire(blocking=False):
        metadata["reason"] = "busy"
        return slm_filter.ClassificationReport("unavailable", metadata=metadata)
    started = perf_counter()
    try:
        options = CopilotOptions(model=configuration.model, max_cases=configuration.max_findings,
                                 max_ai_credits=configuration.max_ai_credits, run_timeout=60.0)
        selected_indices = eligible_indices[:configuration.max_findings]
        selected = [findings[index] for index in selected_indices]
        report, runtime_metadata = await run_findings(
            selected, options, configuration.runtime_directory,
            client_factory=partial(create_client, env_file=configuration.env_file),
        )
        eligible_set = set(eligible_indices)
        outcomes = [slm_filter.ClassificationOutcome(None, "finding_limit" if index in eligible_set else "not_eligible")
                    for index in range(len(findings))]
        for index, outcome in zip(selected_indices, report.outcomes):
            outcomes[index] = outcome
        report.outcomes = outcomes
        for finding, outcome in zip(findings, report.outcomes):
            finding.ai_classification = outcome.label
        if len(eligible_indices) > len(selected) and report.active:
            report.status = "partial"
        reasons = [outcome.status for outcome in report.outcomes if outcome.status not in {"model", "not_eligible"}]
        if "cleanup_error" in reasons:
            _review_cleanup_failed = True
        metadata.update(reason=reasons[0] if reasons else "completed",
                        outcome_counts=dict(Counter(outcome.status for outcome in report.outcomes)),
                        usage=summarize_usage(report.requests),
                        reported_models=runtime_metadata["reported_models"])
    except Exception as error:
        metadata["reason"] = "configuration_error" if isinstance(error, CopilotSetupError) else failure_status(error)
        report = slm_filter.ClassificationReport("failed")
    finally:
        _review_lock.release()
    metadata["elapsed_seconds"] = perf_counter() - started
    report.metadata = metadata
    return report


def load_credential(env_file=None):
    if env_file is None:
        value = os.environ.get("COPILOT_GITHUB_TOKEN")
    else:
        if not Path(env_file).is_file():
            raise CopilotSetupError("Create the local credential file from the empty .env.example template")
        try:
            from dotenv import dotenv_values
        except ImportError:
            raise CopilotSetupError("Install requirements-copilot.txt for optional .env support") from None
        value = dotenv_values(env_file, interpolate=False).get("COPILOT_GITHUB_TOKEN")
    token = value.strip() if isinstance(value, str) else ""
    if not token:
        raise CopilotSetupError("Set a fresh COPILOT_GITHUB_TOKEN outside chat before using Copilot")
    if any(character.isspace() for character in token):
        raise CopilotSetupError("The configured Copilot credential contains invalid whitespace")
    return token


def runtime_path():
    configured_path = os.environ.get("COPILOT_CLI_PATH")
    if configured_path:
        path = Path(configured_path)
    elif os.name == "nt" and os.environ.get("LOCALAPPDATA"):
        architecture = "win32-arm64" if platform.machine().upper() == "ARM64" else "win32-x64"
        path = (Path(os.environ["LOCALAPPDATA"]) / "github-copilot-sdk" / "cli"
                / RUNTIME_VERSION / "prebuilds" / architecture / "copilot-runtime.exe")
    else:
        raise CopilotSetupError("Set COPILOT_CLI_PATH to the approved pinned runtime executable")
    if not path.is_absolute() or not path.is_file():
        raise CopilotSetupError("Provision the pinned Copilot runtime; automatic downloads are disabled")
    return path


def check_configuration(env_file=None):
    load_credential(env_file)
    try:
        installed_version = version("github-copilot-sdk")
    except PackageNotFoundError:
        raise CopilotSetupError("Install optional requirements-copilot.txt before using Copilot") from None
    if installed_version != SDK_VERSION:
        raise CopilotSetupError("Install the pinned SDK from requirements-copilot.txt")
    runtime_path()
    return {"configured": True, "authentication": "unverified", "sdk_version": SDK_VERSION,
            "runtime_version": RUNTIME_VERSION, "generation_requests": 0}


def create_client(working_directory, base_directory, *, env_file=None):
    check_configuration(env_file)
    from copilot import CopilotClient, RuntimeConnection

    environment = {key: value for key, value in os.environ.items() if key.upper() in _ENVIRONMENT_KEYS}
    environment.update({
        "COPILOT_SKIP_CLI_DOWNLOAD": "1",
        "COPILOT_GITHUB_TELEMETRY_DISABLED": "true",
        "OTEL_SDK_DISABLED": "true",
    })
    return CopilotClient(
        connection=RuntimeConnection.for_stdio(path=str(runtime_path())),
        working_directory=str(working_directory), base_directory=str(base_directory),
        mode="empty", env=environment, github_token=load_credential(env_file), use_logged_in_user=False,
        builtin_plugin_directories=[], log_level="error",
    )


def failure_status(error):
    if (getattr(error, "code", None) == -32603 and getattr(error, "message", None) ==
            "Request models.list failed with message: Not authenticated. Please authenticate first."):
        return "authentication_error"
    status_code = getattr(error, "status_code", None)
    response = getattr(error, "response", None)
    if status_code is None and response is not None:
        status_code = getattr(response, "status_code", None)
    if status_code == 401:
        return "authentication_error"
    if status_code == 403:
        return "policy_denied"
    if status_code == 429:
        return "rate_limited"
    code = getattr(error, "error_code", None) or getattr(error, "error_type", "")
    if status_code == 402 or code in ("quota_exceeded", "budget_exceeded", "session_limit_exceeded"):
        return "budget_exceeded"
    if isinstance(error, TimeoutError):
        return "timeout"
    return "request_error"


class _Events:
    def __init__(self, model):
        self.model = model
        self.calls = {}
        self.unattributed_usage = False
        self.reported_models = set()
        self.failure = None
        self.blocked = asyncio.Event()

    def fail(self, status):
        if self.failure is None:
            self.failure = status
        self.blocked.set()

    def on_event(self, event):
        event_type = getattr(event.type, "value", event.type)
        data = event.data
        if getattr(event, "agent_id", None):
            self.fail("tool_blocked")
        if event_type in ("tool.execution_start", "external_tool.requested", "permission.requested"):
            self.fail("tool_blocked")
        elif event_type == "session.error":
            self.fail(failure_status(data))
        elif event_type == "session.model_change" and data.new_model != self.model:
            self.fail("model_mismatch")
        elif event_type == "assistant.usage":
            reported_model = getattr(data, "model", None)
            if reported_model:
                self.reported_models.add(reported_model)
                if reported_model != self.model:
                    self.fail("model_mismatch")
            if getattr(data, "finish_reason", None) in ("length", "max_tokens", "max_output_tokens"):
                self.fail("truncated")
            if getattr(data, "content_filter_triggered", False):
                self.fail("policy_denied")
            if getattr(data, "_num_tool_calls", 0):
                self.fail("tool_blocked")
            call_id = getattr(data, "api_call_id", None) or getattr(data, "provider_call_id", None)
            if not call_id:
                self.unattributed_usage = True
            else:
                usage = {name: getattr(data, name) for name in TOKEN_FIELDS
                         if type(getattr(data, name, None)) is int and getattr(data, name) >= 0}
                reported_units = getattr(getattr(data, "copilot_usage", None), "total_nano_aiu", None)
                if (type(reported_units) in (int, float) and math.isfinite(reported_units)
                        and reported_units >= 0):
                    usage["reported_nano_aiu"] = reported_units
                self.calls.setdefault(str(call_id), {}).update(usage)

    def usage(self):
        if self.unattributed_usage:
            return {}
        usage = {name: sum(call[name] for call in self.calls.values()) for name in TOKEN_FIELDS + ("reported_nano_aiu",)
                 if self.calls and all(name in call for call in self.calls.values())}
        if self.calls:
            usage["api_calls"] = len(self.calls)
        return usage

    def deny_permission(self, request, invocation):
        from copilot.rpc import PermissionDecisionReject

        self.fail("tool_blocked")
        return PermissionDecisionReject(feedback="Tools are disabled for finding classification")


async def _stop_client(client):
    try:
        await asyncio.wait_for(client.stop(), timeout=15)
    except (Exception, asyncio.CancelledError):
        await asyncio.wait_for(client.force_stop(), timeout=5)


def isolated_session_options(session_id, model, working_directory, credits, events):
    return dict(
        session_id=session_id, model=model, working_directory=str(working_directory),
        available_tools=[], excluded_tools=["builtin:*", "mcp:*", "custom:*"], tools=[],
        on_permission_request=events.deny_permission, on_event=events.on_event,
        tool_search={"enabled": False}, mcp_servers={}, custom_agents=[],
        enable_skills=False, enable_session_store=False, enable_config_discovery=False,
        enable_on_demand_instruction_discovery=False, skip_custom_instructions=True,
        enable_file_hooks=False, enable_host_git_operations=False,
        enable_session_telemetry=False, enable_file_change_tracking=False,
        enable_experimental_mode=False, skip_embedding_retrieval=True,
        skill_directories=[], agent_directories=[], hook_directories=[],
        plugin_directories=[], instruction_directories=[], additional_directories=[],
        memory={"enabled": False}, infinite_sessions={"enabled": False},
        autopilot={"continuation_enabled": False, "max_continues": 0},
        manage_schedule_enabled=False, enable_managed_settings=True,
        enforce_managed_model_defaults=True, streaming=False,
        session_limits={"max_ai_credits": credits},
    )


async def _classify(client, finding, options, working_directory, timeout):
    prompt_options = slm_filter.ClassifierOptions(
        url="http://unused.invalid", model=options.model, prompt_version=options.prompt_version,
    )
    prompt = slm_filter.build_request(finding, prompt_options)["prompt"]
    if len(prompt) > options.max_input_chars:
        return slm_filter.ClassificationOutcome("ERROR", "input_limit"), set(), False
    events = _Events(options.model)
    session_id = str(uuid.uuid4())
    session = None
    pending = []
    request_sent = False
    cleanup_failed = False
    label, status = "ERROR", "request_error"
    started = perf_counter()
    try:
        async with asyncio.timeout(timeout):
            session = await client.create_session(**isolated_session_options(
                session_id, options.model, working_directory, options.max_ai_credits / options.max_cases, events,
            ))
            if events.failure:
                status = events.failure
            else:
                request_sent = True
                reply = asyncio.create_task(session.send_and_wait(prompt, timeout=timeout, agent_mode="interactive"))
                blocked = asyncio.create_task(events.blocked.wait())
                pending = [reply, blocked]
                await asyncio.wait(pending, return_when=asyncio.FIRST_COMPLETED)
                if events.failure:
                    status = events.failure
                else:
                    response = await reply
                    data = getattr(response, "data", None)
                    raw = getattr(data, "content", None)
                    candidate = raw.strip().upper() if isinstance(raw, str) else ""
                    event_type = getattr(getattr(response, "type", None), "value", getattr(response, "type", None))
                    if getattr(data, "tool_requests", None) or getattr(response, "agent_id", None):
                        status = "tool_blocked"
                    elif getattr(data, "model", None) not in (None, options.model):
                        status = "model_mismatch"
                    elif event_type != "assistant.message" or candidate not in ("ERROR", "FORMATTING"):
                        status = "invalid_response"
                    else:
                        label, status = candidate, "model"
    except TimeoutError:
        status = "timeout"
    except Exception as error:
        status = events.failure or failure_status(error)
    finally:
        if session is not None:
            try:
                if status != "model":
                    await asyncio.wait_for(session.abort(), timeout=5)
                await asyncio.wait_for(session.disconnect(), timeout=5)
            except Exception:
                cleanup_failed = True
        for task in pending:
            if not task.done():
                task.cancel()
        if pending:
            try:
                await asyncio.wait_for(asyncio.gather(*pending, return_exceptions=True), timeout=5)
            except TimeoutError:
                cleanup_failed = True
        try:
            await asyncio.wait_for(client.delete_session(session_id), timeout=5)
        except Exception:
            cleanup_failed = True
    if cleanup_failed:
        label, status = "ERROR", "cleanup_error"
    elif events.failure is not None and status == "model":
        label, status = "ERROR", events.failure
    outcome = slm_filter.ClassificationOutcome(
        label if status == "model" else "ERROR", status, perf_counter() - started, events.usage(), request_sent,
    )
    return outcome, events.reported_models, cleanup_failed


async def run_findings(findings, options, directory, *, list_models=False, client_factory=None):
    if len(findings) > options.max_cases:
        raise ValueError("Selected cases exceed the explicit Copilot case limit")
    if not list_models and not options.model:
        raise ValueError("Choose a model from --list-models before generation")
    minimum_credits = MIN_SESSION_AI_CREDITS * options.max_cases
    if findings and not list_models and options.max_ai_credits < minimum_credits:
        raise CopilotSetupError(
            f"Copilot requires at least {minimum_credits:g} AI credits for a "
            f"{options.max_cases}-case limit (30 per session); limits are not increased automatically"
        )
    Path(directory).mkdir(parents=True, exist_ok=True)
    outcomes, requests, reported_models = [], [], set()
    metadata = {"sdk_version": SDK_VERSION, "runtime_version": None, "model": options.model or None,
                "reported_models": [], "model_revision": None, "ai_credits": None, "cost_usd": None,
                "billing_note": "Raw nano-AIU usage is reported separately; no dollar conversion is assumed.",
                "limit_note": "SDK session credit limits are not an account-level hard spending cap.",
                "isolation": "fresh sessions, no tools, managed settings enabled, temporary runtime state"}
    if not findings and not list_models:
        return slm_filter.ClassificationReport("skipped"), metadata
    deadline = perf_counter() + options.run_timeout
    shutdown_failed = False
    pending_error = None
    client = None
    temporary = tempfile.TemporaryDirectory(prefix="copilot-", dir=directory)
    try:
        working_directory = Path(temporary.name) / "work"
        base_directory = Path(temporary.name) / "state"
        working_directory.mkdir()
        base_directory.mkdir()
        client = (client_factory or create_client)(working_directory, base_directory)
        async with asyncio.timeout(min(options.timeout, options.run_timeout)):
            await client.start()
            runtime_status = await client.get_status()
            if runtime_status.version != RUNTIME_VERSION:
                raise CopilotSetupError("Copilot runtime version does not match the pinned SDK")
            metadata["runtime_version"] = runtime_status.version
            models = await client.list_models()
        allowed_models = [model for model in models if getattr(model, "policy", None) is None
                          or model.policy.state == "enabled"]
        metadata["available_models"] = [{"id": model.id, "name": model.name} for model in allowed_models]
        if not list_models:
            if options.model not in {model.id for model in allowed_models}:
                raise CopilotSetupError("Selected model is unavailable or prohibited by Copilot policy")
            stopped = False
            for finding in findings:
                remaining = deadline - perf_counter()
                if stopped or remaining <= 0:
                    outcomes.append(slm_filter.ClassificationOutcome("ERROR", "not_attempted"))
                    continue
                outcome, observed_models, cleanup_failed = await _classify(
                    client, finding, options, working_directory, min(options.timeout, remaining),
                )
                outcomes.append(outcome)
                requests.append(outcome)
                reported_models.update(observed_models)
                stopped = outcome.status not in ("model", "invalid_response", "input_limit", "truncated")
                if cleanup_failed:
                    stopped = True
    except Exception as error:
        pending_error = error
    finally:
        if client is not None:
            try:
                await _stop_client(client)
            except Exception:
                shutdown_failed = True
        try:
            temporary.cleanup()
        except Exception:
            shutdown_failed = True
    if shutdown_failed:
        if list_models:
            raise CopilotSetupError("Copilot runtime cleanup failed; restart the local host before retrying")
        if not outcomes:
            outcomes = [slm_filter.ClassificationOutcome(None, "cleanup_error") for finding in findings]
        outcomes = [replace(outcome, label="ERROR", status="cleanup_error") for outcome in outcomes]
        requests = [replace(outcome, label="ERROR", status="cleanup_error") for outcome in requests]
    elif pending_error is not None:
        raise pending_error
    if list_models:
        return slm_filter.ClassificationReport("not_run"), metadata
    metadata["reported_models"] = sorted(reported_models)
    successful = sum(outcome.status == "model" for outcome in outcomes)
    status = "completed" if successful == len(outcomes) else "partial" if successful else "failed"
    return slm_filter.ClassificationReport(status, outcomes, requests), metadata