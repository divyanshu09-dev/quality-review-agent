"""Local pilot endpoints for persistent, evidence-grounded Word review."""

from functools import wraps
import hashlib
import json
import logging
from pathlib import Path
import uuid

from django.conf import settings
from django.core.exceptions import ObjectDoesNotExist, ValidationError as DjangoValidationError
from django.db import DatabaseError
from django.http import FileResponse, HttpResponse, JsonResponse
from django.middleware.csrf import get_token
from django.utils import timezone
from django.views.decorators.csrf import csrf_protect
from pydantic import Field, StrictBool

from . import views
from .review_protocol import REVIEW_API_VERSION, REVIEW_BUILD
from .engine.pipeline.copilot_classifier import get_review_configuration, review_status
from .engine.pipeline.review_jobs import ReviewConflict, ReviewStore
from .engine.pipeline.schemas import EvidenceModel, WordCapture
from .engine.pipeline.word_snapshot import prepare_word_snapshot


class CreateReviewRequest(EvidenceModel):
    capture: WordCapture
    source_names: list[str] = Field(min_length=1, max_length=400)
    idempotency_key: str = Field(min_length=1, max_length=100)
    scope: str = Field(default="all", max_length=100)


class ReviewActionRequest(EvidenceModel):
    action: str = Field(max_length=20)
    version: int = Field(ge=0, strict=True)
    ai_requested: StrictBool = False
    allow_partial: StrictBool = False


class DecisionRequest(EvidenceModel):
    finding_id: str = Field(min_length=1, max_length=64)
    decision: str = Field(max_length=24)
    rationale: str = Field(default="", max_length=4000)
    version: int = Field(default=0, ge=0, strict=True)


def local_endpoint(methods):
    def decorate(function):
        @wraps(function)
        def guarded(request, *args, **kwargs):
            try:
                request_id = str(uuid.UUID(request.META.get("HTTP_X_QR_REQUEST_ID", "")))
            except (ValueError, AttributeError):
                request_id = str(uuid.uuid4())
            try:
                operation_id = str(uuid.UUID(request.META.get("HTTP_X_QR_OPERATION_ID", "")))
            except (ValueError, AttributeError):
                operation_id = "none"

            def finish(response):
                if response.status_code >= 400 and isinstance(response, JsonResponse):
                    payload = json.loads(response.content)
                    payload.setdefault("code", payload.get("reason") or "review_request_rejected")
                    payload["request_id"] = request_id
                    response.content = json.dumps(payload)
                response["X-QR-Request-ID"] = request_id
                response["Cache-Control"] = "no-store"
                response["X-Content-Type-Options"] = "nosniff"
                logging.getLogger(__name__).info("review request=%s operation=%s handler=%s method=%s status=%s",
                                                request_id, operation_id, function.__name__, request.method, response.status_code)
                return response

            if not getattr(settings, "QR_LOCAL_ONLY", False) or not getattr(settings, "QR_REVIEW_ROOT", None):
                return finish(JsonResponse({"error": "The persistent review pilot is local-only.", "code": "wrong_server_profile"}, status=404))
            if request.method not in methods:
                return finish(JsonResponse({"error": "Method not allowed."}, status=405))
            if request.method not in {"GET", "HEAD"} and request.META.get("HTTP_X_QR_CLIENT_BUILD") != REVIEW_BUILD:
                return finish(JsonResponse({"error": "The task pane is out of date. Reopen the updated LOCAL add-in before submitting changes.",
                                            "code": "incompatible_client"}, status=409))
            identity = views._get_session_identity(request)
            username = (identity.get("user_id") or identity.get("username")) if identity else views._read_qr_cookie_username(request)
            if not username:
                return finish(JsonResponse({"error": "Authentication required.", "code": "authentication_required"}, status=401))
            owner = hashlib.sha256(str(username).casefold().encode("utf-8")).hexdigest()
            try:
                response = function(request, ReviewStore(), owner, *args, **kwargs)
            except ReviewConflict as error:
                response = JsonResponse({"error": str(error)}, status=409)
            except (ObjectDoesNotExist, FileNotFoundError):
                response = JsonResponse({"error": "Owned review evidence was not found."}, status=404)
            except (ValueError, TypeError, KeyError, DjangoValidationError) as error:
                origin = error.__traceback__
                while origin.tb_next is not None:
                    origin = origin.tb_next
                logging.getLogger(__name__).warning(
                    "review validation request=%s type=%s location=%s:%s",
                    request_id, type(error).__name__, Path(origin.tb_frame.f_code.co_filename).name, origin.tb_lineno,
                )
                response = JsonResponse({"error": "Invalid or unsupported review evidence or request.", "code": "invalid_review_evidence"}, status=400)
            except DatabaseError:
                response = JsonResponse({"error": "The local review store is unavailable. Check its migration and worker.", "code": "review_store_unavailable"}, status=503)
            return finish(response)

        return csrf_protect(guarded)
    return decorate


def _body(request):
    if len(request.body) > 40 * 1024 * 1024:
        raise ValueError("Review request is too large.")
    return json.loads(request.body)


def _ready(store):
    enabled = getattr(settings, "QR_AI_PRIMARY", False)
    configuration = get_review_configuration()
    provider = review_status(primary=True) if enabled else {"available": False, "reason": "server_disabled", "authentication": "unverified"}
    budget = store.budget_status()
    worker = store.query(store.models.ReviewWorkerLease).filter(name="local", expires_at__gt=timezone.now(), stop_requested=False).exists()
    process = getattr(settings, "QR_REVIEW_WORKER_PROCESS", None)
    if process is not None and process.poll() is not None:
        worker = False
    sufficient = (budget.get("remaining_credits", 0) >= (configuration.max_ai_credits or float("inf")))
    reason = provider["reason"] if not provider["available"] else (
        budget.get("reason") or "allowance_exhausted" if not budget["available"] or not sufficient else
        "worker_unavailable" if not worker else "configured_unverified"
    )
    return {"available": provider["available"] and budget["available"] and worker and sufficient,
            "reason": reason, "model": configuration.model, "authentication": "unverified",
            "budget": budget, "session_allowance_credits": configuration.max_ai_credits,
            "worker_available": worker, "pilot": True}


@local_endpoint({"GET"})
def review_readiness(request, store, owner):
    last_success = store.query(store.models.ReviewUsageLedger).filter(
        state="completed", job__owner=owner, job__model_id=get_review_configuration().model,
        work_item__status="completed", work_item__result__provenance__request_sent=True,
    ).order_by("-updated_at").values_list("updated_at", flat=True).first()
    return JsonResponse({**_ready(store), "csrf_token": get_token(request), "api_version": REVIEW_API_VERSION,
                         "build": REVIEW_BUILD, "origin": request.build_absolute_uri("/").rstrip("/"),
                         "last_successful_request_at": last_success.isoformat() if last_success else None})


@local_endpoint({"POST"})
def review_snapshot(request, store, owner):
    snapshot = prepare_word_snapshot(WordCapture.model_validate(_body(request)))
    return JsonResponse(snapshot.model_dump(mode="json"))


@local_endpoint({"GET", "POST"})
def review_jobs(request, store, owner):
    if request.method == "GET":
        offset = max(0, int(request.GET.get("offset", 0)))
        query = store.query(store.models.ReviewJob).filter(owner=owner).order_by("-created_at")
        return JsonResponse({"total": query.count(), "reviews": [
            {"id": str(job["id"]), "status": job["status"], "scope": job["scope"], "created_at": job["created_at"].isoformat(),
             "snapshot_id": job["snapshot__snapshot_id"], "version": job["version"],
             "title": (job["snapshot__units__0__text"] or "Word review")[:120]}
            for job in query.values("id", "status", "scope", "created_at", "version", "snapshot__snapshot_id", "snapshot__units__0__text")[offset:offset + 50]
        ]})
    payload = CreateReviewRequest.model_validate(_body(request))
    folder = views._resolve_user_folder_session_or_cookie(request)
    if folder is None:
        return JsonResponse({"error": "Authentication required."}, status=401)
    paths = []
    for name in payload.source_names:
        if name != Path(name).name or "/" in name or "\\" in name:
            raise ValueError("Source names cannot contain paths.")
        source = views._resolve_target_file(folder, name)
        if source is None or source.suffix.lower() != ".pdf":
            raise ValueError("Select available PDF sources from this reviewer's library.")
        paths.append(source)
    job, created = store.create_job(owner, payload.capture, paths, payload.idempotency_key,
                                     model_id=get_review_configuration().model, scope=payload.scope, defer_extraction=True)
    return JsonResponse(store.summary(job), status=201 if created else 200)


def _coverage(job, summary):
    units = {unit["unit_id"]: unit for unit in job.snapshot["units"]}
    if job.scope != "all":
        units = {key: unit for key, unit in units.items() if key == job.scope or unit.get("parent_id") == job.scope}
    dispositions = {}
    reasons = {}
    for item in summary["work"]:
        if item["stage"] == "compare" and item["status"] == "completed":
            for assessment in item["assessments"]:
                dispositions.setdefault(assessment["unit_id"], []).append(assessment["status"])
                if assessment.get("reason"):
                    reasons.setdefault(assessment["unit_id"], []).append(assessment["reason"])
        elif item["stage"] == "compare" or item["status"] != "completed":
            state = "unverified" if item["status"] in {"unverified", "interrupted"} else "pending"
            for unit_id in item["unit_ids"]:
                dispositions.setdefault(unit_id, []).append(state)
                if item["reason"]:
                    reasons.setdefault(unit_id, []).append(item["reason"])
    states = []
    priority = ["unverified", "pending", "finding", "assessed", "not_applicable"]
    for unit_id, unit in units.items():
        observed = dispositions.get(unit_id, [])
        if unit["status"] == "unverified":
            state = "unverified"
        elif unit["kind"] == "paragraph" and not unit["text"].strip():
            state = "not_applicable"
        elif not observed:
            state = "pending" if job.status in {"prepared", "queued", "running", "paused", "budget_paused"} else "unverified"
        else:
            state = next(status for status in priority if status in observed)
        reason = unit.get("reason") or "; ".join(dict.fromkeys(reasons.get(unit_id, [])))
        if not reason and state in {"pending", "unverified"}:
            reason = "not_yet_assessed" if state == "pending" else "no_completed_assessment"
        states.append({"unit_id": unit_id, "kind": unit["kind"], "status": state, "reason": reason})
    return {"total": len(states), "counts": {state: sum(item["status"] == state for item in states) for state in priority},
            "units": states}


@local_endpoint({"GET", "DELETE"})
def review_detail(request, store, owner, job_id):
    if request.method == "DELETE":
        store.delete_job(owner, job_id)
        return JsonResponse({"deleted": True})
    job = store.get_job(owner, job_id)
    summary = store.summary(job)
    summary["coverage"] = _coverage(job, summary)
    offset = max(0, int(request.GET.get("offset", 0)))
    decision = request.GET.get("decision", "all")
    if decision not in {"all", "pending", "confirmed", "acceptable"}:
        raise ValueError("Invalid decision filter.")
    summary["findings_all"] = len(summary["findings"])
    if decision != "all":
        summary["findings"] = [finding for finding in summary["findings"]
                               if summary["decisions"].get(finding["finding_id"], {}).get("decision", "pending") == decision]
    summary["findings_total"] = len(summary["findings"])
    summary["findings"] = summary["findings"][offset:offset + 50]
    summary["sources"] = [{"asset_id": asset_id, "file_name": file_name}
                          for asset_id, file_name in job.sources.using(store.database).values_list("content_hash", "file_name")]
    summary["usage"] = [{"state": row.state, "reserved_credits": float(row.reserved_credits), "reported": row.usage}
                        for row in store.query(store.models.ReviewUsageLedger).filter(job=job).order_by("created_at")]
    summary["retention"] = "until_explicit_deletion"
    return JsonResponse(summary)


@local_endpoint({"POST"})
def review_control(request, store, owner, job_id):
    payload = ReviewActionRequest.model_validate(_body(request))
    if payload.action in {"start", "resume"}:
        store.get_job(owner, job_id)
        if not payload.ai_requested:
            return JsonResponse({"error": "AI review requires explicit authorization."}, status=400)
        readiness = _ready(store)
        if not readiness["available"]:
            return JsonResponse({"error": "AI review is not ready.", "reason": readiness["reason"]}, status=409)
    job = store.control(owner, job_id, payload.action, payload.version, allow_partial=payload.allow_partial)
    return JsonResponse(store.summary(job), status=202)


@local_endpoint({"POST"})
def review_decision(request, store, owner, job_id):
    payload = DecisionRequest.model_validate(_body(request))
    event = store.decide(owner, job_id, payload.finding_id, payload.decision, payload.rationale, payload.version)
    return JsonResponse({"decision": event.decision, "rationale": event.rationale, "version": event.version})


@local_endpoint({"GET"})
def review_evidence(request, store, owner, job_id):
    job = store.get_job(owner, job_id)
    source = job.sources.using(store.database).get(content_hash=request.GET.get("asset_id", ""), owner=owner)
    path = store.asset_path(source)
    if not views._path_is_under_root(path, store.root) or hashlib.sha256(path.read_bytes()).hexdigest() != source.content_hash:
        raise ReviewConflict("Retained source evidence failed its integrity check.")
    if request.GET.get("format") == "pdf":
        return FileResponse(path.open("rb"), content_type="application/pdf")
    import fitz

    page_index = int(request.GET.get("page", -1))
    pages = source.evidence["pages"]
    if not 0 <= page_index < len(pages):
        raise ValueError("Invalid source page.")
    span_id = request.GET.get("span_id")
    span = next((span for span in pages[page_index]["spans"] if span["span_id"] == span_id), None)
    if span_id and span is None:
        raise ValueError("Source span is not on this page.")
    with fitz.open(path) as document:
        page = document[page_index]
        if span:
            page.draw_rect(fitz.Rect(span["bbox"]), color=(0.8, 0.1, 0.1), width=1.2, overlay=True)
        scale = min(1.5, 1400 / max(page.rect.width, page.rect.height))
        image = page.get_pixmap(matrix=fitz.Matrix(scale, scale), alpha=False).tobytes("png")
    return HttpResponse(image, content_type="image/png")