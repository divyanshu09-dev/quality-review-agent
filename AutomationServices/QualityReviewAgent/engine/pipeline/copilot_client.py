"""Bounded, cancellable structured requests over the existing isolated SDK client."""

import asyncio
import base64
from dataclasses import dataclass, field
import math
from pathlib import Path
import tempfile
import uuid

from .copilot_classifier import (
    MIN_SESSION_AI_CREDITS, RUNTIME_VERSION, CopilotSetupError, _Events, _stop_client,
    create_client, failure_status, isolated_session_options,
)


MAX_PROMPT_CHARS = 750000


@dataclass
class StructuredResponse:
    status: str
    content: str | None = None
    usage: dict = field(default_factory=dict)
    request_sent: bool = False
    reported_models: list[str] = field(default_factory=list)


async def run_structured(prompt, *, model, directory, max_ai_credits, env_file=None,
                         cancel=None, timeout=90.0, client_factory=None, image=None, response_schema=None):
    if not model or model.lower() == "auto":
        raise CopilotSetupError("An exact approved model is required.")
    if (type(max_ai_credits) not in (int, float) or not math.isfinite(max_ai_credits)
            or max_ai_credits < MIN_SESSION_AI_CREDITS):
        raise CopilotSetupError("The session allowance must be at least 30 AI credits; it is not increased automatically.")
    if not isinstance(prompt, str) or not prompt.strip() or len(prompt) > MAX_PROMPT_CHARS:
        return StructuredResponse("input_limit")
    if image is not None and (not isinstance(image, bytes) or not image.startswith(b"\x89PNG\r\n\x1a\n") or len(image) > 3 * 1024 * 1024):
        return StructuredResponse("image_input_limit")
    if not math.isfinite(timeout) or not 0 < timeout <= 120:
        raise ValueError("Structured review timeout must be between zero and 120 seconds.")
    if cancel is not None and cancel.is_set():
        return StructuredResponse("cancelled")
    Path(directory).mkdir(parents=True, exist_ok=True)
    temporary = tempfile.TemporaryDirectory(prefix="review-", dir=directory)
    work = Path(temporary.name) / "work"
    state = Path(temporary.name) / "state"
    work.mkdir()
    state.mkdir()
    events = _Events(model)
    response = StructuredResponse("request_error")
    session_id = str(uuid.uuid4())
    client = session = None
    session_attempted = False
    pending = []
    cleanup_failed = False
    try:
        async with asyncio.timeout(timeout):
            client = client_factory(work, state) if client_factory else create_client(work, state, env_file=env_file)
            await client.start()
            runtime = await client.get_status()
            if runtime.version != RUNTIME_VERSION:
                raise CopilotSetupError("Pinned runtime version does not match.")
            available = await client.list_models()
            selected = next((item for item in available if item.id == model and
                             (getattr(item, "policy", None) is None or item.policy.state == "enabled")), None)
            if selected is None:
                response.status = "policy_denied"
                return response
            if image is not None:
                capabilities = getattr(selected, "capabilities", None)
                limits = getattr(getattr(capabilities, "limits", None), "vision", None)
                if (not getattr(getattr(capabilities, "supports", None), "vision", False)
                        or not limits or getattr(limits, "max_prompt_images", 0) < 1
                        or len(image) > getattr(limits, "max_prompt_image_size", 0)
                        or "image/png" not in getattr(limits, "supported_media_types", [])):
                    response.status = "vision_unavailable"
                    return response
            if cancel is not None and cancel.is_set():
                response.status = "cancelled"
                return response
            session_attempted = True
            session = await client.create_session(**isolated_session_options(
                session_id, model, work, max_ai_credits, events,
            ))
            if events.failure:
                response.status = events.failure
            else:
                response.request_sent = True
                options = {"timeout": timeout, "agent_mode": "interactive"}
                if response_schema is not None:
                    options["response_schema"] = response_schema
                if image is not None:
                    options["attachments"] = [{"type": "blob", "data": base64.b64encode(image).decode("ascii"),
                                               "mimeType": "image/png", "displayName": "review-evidence.png"}]
                reply = asyncio.create_task(session.send_and_wait(prompt, **options))
                pending = [reply, asyncio.create_task(events.blocked.wait())]
                if cancel is not None:
                    pending.append(asyncio.create_task(cancel.wait()))
                await asyncio.wait(pending, return_when=asyncio.FIRST_COMPLETED)
                if cancel is not None and cancel.is_set():
                    response.status = "cancelled"
                elif events.failure:
                    response.status = events.failure
                else:
                    message = await reply
                    data = getattr(message, "data", None)
                    kind = getattr(getattr(message, "type", None), "value", getattr(message, "type", None))
                    content = getattr(data, "content", None)
                    if getattr(data, "tool_requests", None) or getattr(message, "agent_id", None):
                        response.status = "tool_blocked"
                    elif getattr(data, "model", None) not in (None, model):
                        response.status = "model_mismatch"
                    elif kind != "assistant.message" or not isinstance(content, str) or not content.strip() or len(content) > 500000:
                        response.status = "invalid_response"
                    else:
                        response.status, response.content = "model", content
    except asyncio.CancelledError:
        response.status = "cancelled"
    except Exception as error:
        response.status = "configuration_error" if isinstance(error, CopilotSetupError) else events.failure or failure_status(error)
    finally:
        if session is not None:
            try:
                if response.status != "model":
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
        if client is not None:
            try:
                if session_attempted:
                    await asyncio.wait_for(client.delete_session(session_id), timeout=5)
            except Exception:
                cleanup_failed = True
            try:
                await _stop_client(client)
            except Exception:
                cleanup_failed = True
        try:
            temporary.cleanup()
        except Exception:
            cleanup_failed = True
        response.usage = events.usage()
        response.reported_models = sorted(events.reported_models)
        if cleanup_failed:
            response.status = "cleanup_error"
        elif events.failure and response.status == "model":
            response.status = events.failure
        if response.status != "model":
            response.content = None
    return response