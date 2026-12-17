"""Owner-bound local persistence for evidence-based review jobs."""

import asyncio
from datetime import timedelta
from decimal import Decimal, InvalidOperation
import hashlib
import json
import math
from pathlib import Path
import sqlite3
import uuid

from django.conf import settings
from django.core.cache import cache
from django.db import IntegrityError, OperationalError, transaction
from django.db.models import F
from django.utils import timezone

from .pdf_extractor import extract_pdf_evidence
from .schemas import WordCapture
from .word_snapshot import prepare_word_snapshot


ACTIVE_STATES = {"queued", "running", "pausing", "cancelling"}


def content_hash(value) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=True,
                                     separators=(",", ":")).encode("utf-8")).hexdigest()


class ReviewConflict(ValueError):
    pass


class ReviewStore:
    def __init__(self, root=None, database="default"):
        from QualityReviewAgent import models

        self.models = models
        self.database = database
        self.root = Path(root if root is not None else settings.QR_REVIEW_ROOT).resolve()

    def query(self, model):
        return model.objects.using(self.database)

    def get_job(self, owner, job_id):
        return self.query(self.models.ReviewJob).defer("capture").get(owner=owner, pk=job_id)

    def asset_path(self, source):
        owner_hash = hashlib.sha256(source.owner.encode("utf-8")).hexdigest()
        return self.root / "sources" / owner_hash / f"{source.id}.pdf"

    def visual_path(self, job, item_id):
        return self.root / "visual" / str(job.id) / f"{uuid.UUID(str(item_id))}.png"

    def import_source(self, owner, path, created_paths=None, defer_extraction=False):
        content = Path(path).read_bytes()
        digest = hashlib.sha256(content).hexdigest()
        existing = self.query(self.models.ReviewSource).filter(owner=owner, content_hash=digest, file_name=Path(path).name).first()
        evidence = existing.evidence if existing is not None else {}
        if not evidence and not defer_extraction:
            extracted = extract_pdf_evidence(path)
            if digest != extracted.content_hash:
                raise ReviewConflict("Source changed during evidence capture.")
            evidence = extracted.model_dump(mode="json")
        with transaction.atomic(using=self.database):
            source, created = self.query(self.models.ReviewSource).get_or_create(
                owner=owner, content_hash=digest, file_name=Path(path).name,
                defaults={"evidence": evidence},
            )
            if not source.evidence and evidence:
                source.evidence = evidence
                source.save(using=self.database, update_fields=["evidence"])
            destination = self.asset_path(source)
            if created or not destination.exists():
                destination.parent.mkdir(parents=True, exist_ok=True)
                try:
                    with destination.open("xb") as stream:
                        if created and created_paths is not None:
                            created_paths.append(destination)
                        stream.write(content)
                except FileExistsError:
                    if hashlib.sha256(destination.read_bytes()).hexdigest() != digest:
                        raise ReviewConflict("Stored source evidence failed its integrity check.") from None
            elif hashlib.sha256(destination.read_bytes()).hexdigest() != digest:
                raise ReviewConflict("Stored source evidence failed its integrity check.")
        return source

    def create_job(self, owner, capture: WordCapture, source_paths, idempotency_key, model_id="", scope="all", defer_extraction=False):
        if not owner or len(owner) > 128 or not idempotency_key or len(idempotency_key) > 100:
            raise ValueError("Invalid review owner or request identity.")
        snapshot = prepare_word_snapshot(capture)
        if scope != "all" and not any(unit.unit_id == scope and unit.kind in {"table", "figure"} for unit in snapshot.units):
            raise ValueError("The selected table or figure does not exist in this snapshot.")
        if defer_extraction:
            from .ai_review_service import review_groups

            if not review_groups(snapshot, scope):
                raise ReviewConflict("No supported evidence was captured for this review scope. Check the extraction issues before submitting.")
        created_paths = []
        try:
            with transaction.atomic(using=self.database):
                sources = [self.import_source(owner, path, created_paths, defer_extraction=defer_extraction) for path in source_paths]
                if len({source.content_hash for source in sources}) != len(sources):
                    raise ValueError("Duplicate source versions in the review set.")
                request_hash = content_hash({
                    "snapshot": snapshot.content_hash, "scope": scope, "model": model_id,
                    "sources": sorted((source.content_hash, source.file_name) for source in sources),
                })
                job, created = self.query(self.models.ReviewJob).get_or_create(
                    owner=owner, idempotency_key=idempotency_key,
                    defaults={"request_hash": request_hash, "capture": capture.model_dump(mode="json"),
                              "snapshot": snapshot.model_dump(mode="json"), "scope": scope, "model_id": model_id},
                )
                if job.request_hash != request_hash:
                    raise ReviewConflict("This request identity was already used with different evidence.")
                if created:
                    job.sources.set(sources)
                    for source in sources:
                        if not source.evidence:
                            self.query(self.models.ReviewWorkItem).create(
                                job=job, item_key=content_hash(["prepare", source.content_hash]), stage="prepare",
                                payload={"asset_id": source.content_hash},
                            )
                    if defer_extraction:
                        self.query(self.models.ReviewWorkItem).create(
                            job=job, item_key=content_hash(["plan", job.request_hash]), stage="plan",
                            payload={"allow_partial": False},
                        )
        except Exception:
            for path in created_paths:
                path.unlink(missing_ok=True)
            raise
        return job, created

    def control(self, owner, job_id, action, version, allow_partial=False):
        job = self.get_job(owner, job_id)
        if job.version != version:
            raise ReviewConflict("The review changed. Refresh its current state.")
        if action in {"start", "resume"} and job.status in {"prepared", "paused", "budget_paused"}:
            status = "queued"
        elif action == "pause" and job.status in {"queued", "running"}:
            status = "pausing" if job.status == "running" else "paused"
        elif action == "cancel" and job.status not in {"completed", "partial", "cancelled"}:
            status = "cancelling" if job.status in {"running", "pausing"} else "cancelled"
        else:
            raise ReviewConflict("This action is not available in the current review state.")
        with transaction.atomic(using=self.database):
            changed = self.query(self.models.ReviewJob).filter(pk=job.pk, owner=owner, version=version).update(
                status=status, reason="", version=F("version") + 1, updated_at=timezone.now(),
            )
            if changed != 1:
                raise ReviewConflict("The review changed. Refresh its current state.")
            if action == "resume":
                retryable = self.query(self.models.ReviewWorkItem).filter(
                    job=job, stage__in=["mapping", "compare"], status="unverified",
                    reason__in=["authentication_error", "configuration_error", "policy_denied",
                                "rate_limited", "budget_exceeded", "request_error", "timeout"],
                    result__provenance__request_sent=False,
                )
                for item in retryable:
                    attempts = self.query(self.models.ReviewUsageLedger).filter(work_item=item)
                    if (attempts.filter(state="not_sent", reserved_credits=0).exists()
                            and not attempts.exclude(state="not_sent", reserved_credits=0).exists()):
                        item.status, item.reason = "pending", ""
                        item.save(using=self.database, update_fields=["status", "reason", "updated_at"])
            if action in {"start", "resume"}:
                plan = self.query(self.models.ReviewWorkItem).filter(job=job, stage="plan").first()
                if plan is not None:
                    plan.payload = {**plan.payload, "allow_partial": allow_partial is True}
                    plan.save(using=self.database, update_fields=["payload", "updated_at"])
        return self.get_job(owner, job_id)

    def findings(self, job):
        findings = {}
        for item in self.query(self.models.ReviewWorkItem).filter(job=job, status="completed").order_by("created_at"):
            for finding in item.result.get("findings", []):
                findings[finding["finding_id"]] = finding
        return list(findings.values())

    def decide(self, owner, job_id, finding_id, decision, rationale="", version=0):
        if decision not in {"pending", "confirmed", "acceptable"} or len(rationale) > 4000:
            raise ValueError("Invalid decision or rationale.")
        job = self.get_job(owner, job_id)
        if finding_id not in {finding["finding_id"] for finding in self.findings(job)}:
            raise ValueError("The finding does not belong to this review's completed evidence.")
        try:
            with transaction.atomic(using=self.database):
                previous = self.query(self.models.ReviewDecisionEvent).filter(
                    job=job, finding_id=finding_id,
                ).order_by("-version").first()
                if (previous.version if previous else 0) != version:
                    raise ReviewConflict("This finding's decision changed. Refresh before updating it.")
                return self.query(self.models.ReviewDecisionEvent).create(
                    job=job, finding_id=finding_id, actor=owner, decision=decision,
                    rationale=rationale, version=version + 1,
                )
        except IntegrityError:
            raise ReviewConflict("This finding's decision changed. Refresh before updating it.") from None

    def delete_job(self, owner, job_id):
        with transaction.atomic(using=self.database):
            job = self.get_job(owner, job_id)
            if job.status in ACTIVE_STATES:
                raise ReviewConflict("Cancel the active review and wait for its worker before deleting it.")
            sources = list(job.sources.using(self.database).all())
            visual_paths = [self.visual_path(job, item_id) for item_id in
                            self.query(self.models.ReviewWorkItem).filter(job=job).values_list("id", flat=True)]
            job.delete(using=self.database)
            for destination in visual_paths:
                transaction.on_commit(lambda path=destination: path.unlink(missing_ok=True), using=self.database)
            for source in sources:
                if self.query(self.models.ReviewSource).filter(pk=source.pk, jobs__isnull=False).exists():
                    continue
                destination = self.asset_path(source)
                source.delete(using=self.database)
                transaction.on_commit(lambda path=destination: path.unlink(missing_ok=True), using=self.database)

    def summary(self, job):
        work_items = list(self.query(self.models.ReviewWorkItem).filter(job=job).order_by("created_at"))
        decisions = {}
        for event in self.query(self.models.ReviewDecisionEvent).filter(job=job).order_by("version"):
            decisions[event.finding_id] = {"decision": event.decision, "rationale": event.rationale,
                                            "version": event.version, "time": event.created_at.isoformat()}
        pending = next((item for item in work_items if item.status == "running"), None)
        pending = pending or next((item for item in work_items if item.status == "pending"), None)
        source_count = job.sources.using(self.database).count()
        pending_sources = job.sources.using(self.database).filter(evidence={}).count()
        plan = next((item for item in work_items if item.stage == "plan"), None)
        stage = {"prepare": "preparing_references", "plan": "planning_review", "mapping": "matching_sources", "compare": "comparing_evidence"}.get(
            pending.stage if pending else "", job.status)
        if job.status not in ACTIVE_STATES:
            stage = "ready_to_start" if job.status == "prepared" else job.status
        annotation_hash = job.snapshot.get("annotation_hash", "")
        if annotation_hash and job.snapshot.get("annotation_version", 1) == 1:
            cache_key = f"qr-annotation-v2:{job.pk}:{job.request_hash}:{annotation_hash}"
            current_hash = cache.get(cache_key)
            if current_hash is None:
                current_hash = prepare_word_snapshot(WordCapture.model_validate(job.capture)).annotation_hash
                cache.set(cache_key, current_hash, timeout=3600)
            annotation_hash = current_hash
        return {
            "id": str(job.id), "status": job.status, "reason": job.reason, "version": job.version,
            "scope": job.scope, "model": job.model_id, "created_at": job.created_at.isoformat(),
            "snapshot_id": job.snapshot["snapshot_id"], "issues": job.snapshot["issues"],
            "annotation_hash": annotation_hash,
            "updated_at": job.updated_at.isoformat(),
            "stage": stage,
            "plan": {**plan.result, "allow_partial": plan.payload.get("allow_partial", False)} if plan is not None else None,
            "preparation": {"total": source_count, "completed": source_count - pending_sources,
                            "failed": sum(item.stage == "prepare" and item.status == "unverified" for item in work_items)},
            "capture_inventory": {kind: sum(unit["kind"] == kind for unit in job.snapshot["units"])
                                  for kind in ["table", "paragraph", "footnote", "endnote", "figure"]},
            "work_total": len(work_items), "work_completed": sum(item.status == "completed" for item in work_items),
            "findings": self.findings(job), "decisions": decisions,
            "work": [{"id": str(item.id), "stage": item.stage, "status": item.status,
                      "reason": item.reason, "unit_ids": item.unit_ids,
                      "mapping": item.result.get("mapping"), "provenance": item.result.get("provenance", {}),
                      "visual_evidence": item.result.get("visual_evidence"),
                      "validation_error": item.result.get("validation_error", ""),
                      "assessments": item.result.get("assessments", [])} for item in work_items],
            "pilot": True,
        }

    def initialize_budget(self, allowance):
        value = Decimal(str(allowance))
        if not value.is_finite() or not 0 < value <= 1000:
            raise ValueError("The local pilot allowance must be positive and cannot exceed the approved 1000-credit ceiling.")
        budget, _created = self.query(self.models.ReviewBudget).get_or_create(
            name="pilot", defaults={"allowance_credits": value},
        )
        if budget.allowance_credits != value:
            raise ReviewConflict("An existing allowance cannot be reset or increased by restarting the app.")
        return budget

    def increase_budget(self, allowance, *, expected_allowance):
        try:
            value = Decimal(str(allowance))
            expected = Decimal(str(expected_allowance))
        except (InvalidOperation, ValueError, TypeError):
            raise ValueError("Allowance values must be finite positive credits.") from None
        if not value.is_finite() or not expected.is_finite() or not 0 < expected <= value <= 10000:
            raise ValueError("An explicit increase must preserve the previous allowance and cannot exceed 10000 credits.")
        with transaction.atomic(using=self.database):
            budget = self.query(self.models.ReviewBudget).filter(name="pilot").first()
            if budget is None:
                raise ReviewConflict("Initialize the approved testing allowance before increasing it.")
            if budget.allowance_credits == value:
                return budget
            if budget.allowance_credits != expected:
                raise ReviewConflict("The allowance changed. Check its current value before increasing it.")
            if self.query(self.models.ReviewJob).filter(status__in=ACTIVE_STATES).exists():
                raise ReviewConflict("Pause active reviews before increasing the testing allowance.")
            changed = self.query(self.models.ReviewBudget).filter(
                pk=budget.pk, allowance_credits=expected,
            ).update(allowance_credits=value)
            if changed != 1:
                raise ReviewConflict("The allowance changed. Check its current value before increasing it.")
            budget.refresh_from_db(using=self.database)
            return budget

    def budget_status(self):
        budget = self.query(self.models.ReviewBudget).filter(name="pilot").first()
        if budget is None:
            return {"available": False, "reason": "budget_not_initialized"}
        return {"available": not budget.blocked_reason and budget.reserved_credits < budget.allowance_credits,
                "reason": budget.blocked_reason or "", "allowance_credits": float(budget.allowance_credits),
                "reserved_credits": float(budget.reserved_credits),
                "remaining_credits": float(budget.allowance_credits - budget.reserved_credits), "actual_cost_usd": None}


class ReviewWorker:
    def __init__(self, store, configuration, send=None, token=None):
        self.store = store
        self.configuration = configuration
        self.send = send
        self.token = token or uuid.uuid4().hex
        self._context_key = None
        self._context = None
        self.current_job_id = None

    def claim(self):
        store = self.store
        now = timezone.now()
        with transaction.atomic(using=store.database):
            lease, _created = store.query(store.models.ReviewWorkerLease).get_or_create(
                name="local", defaults={"token": "", "expires_at": now},
            )
            if lease.token != self.token and lease.expires_at > now:
                return False
            previous = lease.token
            if previous == self.token and lease.stop_requested:
                return False
            updated = store.query(store.models.ReviewWorkerLease).filter(
                name="local", token=previous, expires_at=lease.expires_at,
            ).update(token=self.token, expires_at=now + timedelta(seconds=180), stop_requested=False)
            if not updated:
                return False
            if previous and previous != self.token:
                preparation = store.query(store.models.ReviewWorkItem).filter(stage="prepare", status="running")
                preparation.update(status="pending", reason="")
                interrupted = store.query(store.models.ReviewWorkItem).filter(status="running").exclude(stage="prepare")
                job_ids = list(interrupted.values_list("job_id", flat=True))
                interrupted.update(status="interrupted", reason="request_outcome_unknown")
                store.query(store.models.ReviewJob).filter(pk__in=job_ids).update(
                    status="interrupted", reason="request_outcome_unknown", version=F("version") + 1,
                )
                if job_ids:
                    store.query(store.models.ReviewUsageLedger).filter(job_id__in=job_ids, state="reserved").update(state="unknown")
                    store.query(store.models.ReviewBudget).filter(name="pilot").update(blocked_reason="usage_unknown")
        return True

    def release(self):
        self.store.query(self.store.models.ReviewWorkerLease).filter(name="local", token=self.token).update(
            expires_at=timezone.now(),
        )

    def record_failure(self):
        store = self.store
        with transaction.atomic(using=store.database):
            if not self.current_job_id or not store.query(store.models.ReviewWorkerLease).filter(name="local", token=self.token).exists():
                return
            job = store.query(store.models.ReviewJob).get(pk=self.current_job_id)
            inflight = store.query(store.models.ReviewWorkItem).filter(job=job, status="running", stage__in=["mapping", "compare"])
            if inflight.exists():
                store.query(store.models.ReviewUsageLedger).filter(job=job, state="reserved").update(state="unknown")
                inflight.update(status="interrupted", reason="request_outcome_unknown")
                store.query(store.models.ReviewBudget).filter(name="pilot").update(blocked_reason="usage_unknown")
                self._set_job(job, "cancelled" if job.status == "cancelling" else "interrupted", "usage_unknown")
            elif job.status in ACTIVE_STATES:
                store.query(store.models.ReviewWorkItem).filter(job=job, stage="prepare", status="running").update(status="pending")
                self._set_job(job, "cancelled" if job.status == "cancelling" else "paused", "worker_failed")

    def _set_job(self, job, status, reason=""):
        self.store.query(self.store.models.ReviewJob).filter(pk=job.pk, version=job.version).update(
            status=status, reason=reason, version=F("version") + 1, updated_at=timezone.now(),
        )

    def _reserve(self, job, item):
        store = self.store
        amount = Decimal(str(self.configuration.max_ai_credits))
        with transaction.atomic(using=store.database):
            active = store.query(store.models.ReviewJob).filter(pk=job.pk, status__in=["queued", "running"]).update(
                status="running", version=F("version") + 1, updated_at=timezone.now(),
            )
            if not active:
                return None
            budget = store.query(store.models.ReviewBudget).filter(name="pilot").first()
            if budget is None or budget.blocked_reason:
                return None
            changed = store.query(store.models.ReviewBudget).filter(
                name="pilot", blocked_reason="", reserved_credits__lte=budget.allowance_credits - amount,
            ).update(reserved_credits=F("reserved_credits") + amount)
            if not changed:
                return None
            ledger = store.query(store.models.ReviewUsageLedger).create(
                job=job, work_item=item, owner=job.owner, reserved_credits=amount,
            )
            store.query(store.models.ReviewWorkItem).filter(pk=item.pk, status="pending").update(status="running")
        return ledger

    async def _request(self, prompt, job, image=None, response_schema=None):
        from .copilot_client import StructuredResponse, run_structured

        cancelled = asyncio.Event()

        def watch_state():
            store = self.store
            current = store.query(store.models.ReviewJob).filter(pk=job.pk).values_list("status", flat=True).first()
            retained = store.query(store.models.ReviewWorkerLease).filter(name="local", token=self.token, stop_requested=False).update(
                expires_at=timezone.now() + timedelta(seconds=180),
            )
            return current, retained

        async def watch():
            while True:
                status, retained = await asyncio.to_thread(watch_state)
                if not retained or status in {None, "cancelling", "cancelled"}:
                    cancelled.set()
                    return
                await asyncio.sleep(0.5)

        status, retained = await asyncio.to_thread(watch_state)
        if not retained or status in {None, "cancelling", "cancelled"}:
            return StructuredResponse("cancelled")
        monitor = asyncio.create_task(watch())
        try:
            if self.send is not None:
                return await self.send(prompt, cancel=cancelled, **({"image": image} if image is not None else {}))
            return await run_structured(
                prompt, model=job.model_id, directory=self.configuration.runtime_directory,
                max_ai_credits=self.configuration.max_ai_credits, env_file=self.configuration.env_file, cancel=cancelled,
                image=image, response_schema=response_schema,
            )
        finally:
            monitor.cancel()
            await asyncio.gather(monitor, return_exceptions=True)

    def run_next(self):
        from .ai_review_service import (
            MAX_PROMPT_CHARS, PROMPT_VERSION, AIComparison, SourceMapping, comparison_prompt, mapping_prompt,
            mapping_catalogs, merge_mappings, review_groups, validate_comparison, validate_mapping, _source_catalog,
        )
        from .copilot_classifier import RUNTIME_VERSION, SDK_VERSION, review_status
        from .schemas import ReviewSnapshot, SourceEvidence

        store = self.store
        try:
            claimed = self.claim()
        except OperationalError as error:
            cause = error.__cause__
            if (isinstance(cause, sqlite3.OperationalError)
                    and getattr(cause, "sqlite_errorcode", -1) & 0xFF == sqlite3.SQLITE_BUSY):
                return False
            raise
        if not claimed:
            return False
        job = store.query(store.models.ReviewJob).defer("capture", "snapshot").filter(status__in=["queued", "running", "pausing", "cancelling"]).order_by("created_at").first()
        self.current_job_id = job.pk if job is not None else None
        if job is None:
            self._context_key, self._context = None, None
            return False
        if job.status in {"pausing", "cancelling"}:
            self._set_job(job, "paused" if job.status == "pausing" else "cancelled")
            return True
        if job.prompt_version != PROMPT_VERSION:
            self._set_job(job, "paused", "review_version_changed")
            return True
        preparation = store.query(store.models.ReviewWorkItem).filter(job=job, stage="prepare", status="pending").order_by("created_at").first()
        if preparation is not None:
            preparation.status = "running"
            preparation.save(using=store.database)
            self._set_job(job, "running")
            try:
                source = job.sources.using(store.database).get(content_hash=preparation.payload["asset_id"], owner=job.owner)
                retained = store.asset_path(source)
                if hashlib.sha256(retained.read_bytes()).hexdigest() != source.content_hash:
                    raise ReviewConflict("Retained source changed.")
                if not source.evidence:
                    evidence = extract_pdf_evidence(retained)
                    if evidence.content_hash != source.content_hash:
                        raise ReviewConflict("Retained source changed during extraction.")
                    source.evidence = evidence.model_copy(update={"file_name": source.file_name}).model_dump(mode="json")
                    source.save(using=store.database, update_fields=["evidence"])
                preparation.status, preparation.reason = "completed", ""
                preparation.result = {"asset_id": source.content_hash, "pages": len(source.evidence["pages"])}
            except Exception:
                preparation.status, preparation.reason = "unverified", "source_preparation_failed"
                preparation.result = {"validation_error": "The retained reference could not be read or its integrity check failed. No AI request was made for this preparation."}
            preparation.save(using=store.database)
            return True
        if store.query(store.models.ReviewWorkItem).filter(job=job, stage="prepare").exclude(status="completed").exists():
            self._set_job(job, "partial", "source_preparation_failed")
            return True
        ready = (self.configuration.enabled and self.configuration.policy_approved
                 and self.configuration.token_rotation_confirmed and self.configuration.max_ai_credits is not None
                 and self.configuration.model == job.model_id)
        if not ready or (self.send is None and not review_status(primary=True)["available"]):
            self._set_job(job, "paused", "ai_unavailable")
            return True
        context_key = (job.pk, job.scope, job.prompt_version)
        if self._context_key != context_key:
            snapshot = ReviewSnapshot.model_validate(job.snapshot)
            sources = [SourceEvidence.model_validate(source.evidence) for source in job.sources.using(store.database).all()]
            groups = {group["key"]: group for group in review_groups(snapshot, job.scope)}
            catalog = _source_catalog(sources)
            catalogs = {key: mapping_catalogs(group, sources, catalog=catalog) for key, group in groups.items()}
            self._context = snapshot, sources, groups, catalogs
            self._context_key = context_key
        snapshot, sources, groups, catalogs = self._context
        plan = store.query(store.models.ReviewWorkItem).filter(job=job, stage="plan").first()
        if plan is not None:
            mapping_calls = sum(len(batches) for batches in catalogs.values())
            calls_upper = mapping_calls + len(groups)
            sent_calls = store.query(store.models.ReviewUsageLedger).filter(job=job).exclude(state="not_sent").count()
            remaining_calls = max(0, calls_upper - sent_calls)
            required = remaining_calls * self.configuration.max_ai_credits
            plan.result = {"groups": len(groups), "mapping_calls": mapping_calls, "comparison_calls_max": len(groups),
                           "calls_upper_bound": calls_upper, "remaining_calls_upper_bound": remaining_calls,
                           "remaining_reservation_upper_bound": required,
                           "session_reservation": self.configuration.max_ai_credits}
            plan.status, plan.reason = "completed", ""
            plan.save(using=store.database)
            if not plan.payload.get("allow_partial", False) and required > store.budget_status().get("remaining_credits", 0):
                self._set_job(job, "budget_paused", "review_exceeds_allowance")
                return True
        for key, group in groups.items():
            unit_ids = [unit.unit_id for unit in group["units"]]
            for index in range(len(catalogs[key])):
                store.query(store.models.ReviewWorkItem).get_or_create(
                    job=job, item_key=content_hash([PROMPT_VERSION, key, "mapping", index]),
                    defaults={"stage": "mapping", "unit_ids": unit_ids,
                              "payload": {"group_key": key, "catalog_index": index, "prompt_version": PROMPT_VERSION}},
                )
            mapping_items = list(store.query(store.models.ReviewWorkItem).filter(job=job, stage="mapping", payload__group_key=key).order_by("created_at"))
            if any(item.status in {"pending", "running"} for item in mapping_items):
                continue
            complete = all(item.status == "completed" for item in mapping_items)
            mapping = merge_mappings([SourceMapping.model_validate(item.result["mapping"])
                                      for item in mapping_items if item.status == "completed"])
            store.query(store.models.ReviewWorkItem).get_or_create(
                job=job, item_key=content_hash([PROMPT_VERSION, key, "compare"]),
                defaults={"stage": "compare", "unit_ids": unit_ids,
                          "status": "pending" if complete and mapping.status == "matched" else "unverified",
                          "reason": "source_mapping_incomplete" if not complete else "" if mapping.status == "matched" else mapping.status,
                          "payload": {"group_key": key, "prompt_version": PROMPT_VERSION, "mapping": mapping.model_dump(mode="json")}},
            )
        item = store.query(store.models.ReviewWorkItem).filter(job=job, status="pending", stage__in=["mapping", "compare"]).order_by("stage", "created_at").first()
        if item is None:
            incomplete = (not groups or bool(snapshot.issues)
                          or any(unit.status == "unverified" for unit in snapshot.units
                                 if job.scope == "all" or unit.unit_id == job.scope or unit.parent_id == job.scope)
                          or store.query(store.models.ReviewWorkItem).filter(job=job).exclude(status="completed").exists()
                          or any(assessment.get("status") == "unverified"
                                 for result in store.query(store.models.ReviewWorkItem).filter(job=job, stage="compare").values_list("result", flat=True)
                                 for assessment in result.get("assessments", [])))
            self._set_job(job, "partial" if incomplete else "completed")
            return True
        group = groups[item.payload["group_key"]]
        mapping = None
        if item.stage == "mapping":
            prompt, evidence = mapping_prompt(group, sources, catalogs[item.payload["group_key"]][item.payload["catalog_index"]])
        else:
            mapping = SourceMapping.model_validate(item.payload["mapping"])
            prompt, evidence = comparison_prompt(group, mapping, sources)
        if not evidence or len(prompt) > MAX_PROMPT_CHARS:
            item.status, item.reason = "unverified", "source_or_context_limit"
            item.save(using=store.database)
            return True
        image = None
        visual_metadata = None
        figures = [unit for unit in group["units"] if unit.kind == "figure"]
        if figures:
            from .visual_evidence import compose_visual_evidence

            try:
                pictures = job.capture["pictures"]
                target_images = [(f"WORD {unit.unit_id}", pictures[unit.structure["picture_index"]]["image_base64"]) for unit in figures]
                reference_pages = []
                if mapping is not None:
                    source_records = {source.content_hash: source for source in job.sources.using(store.database).all()}
                    for selection in mapping.selections:
                        source_record = source_records[selection.asset_id]
                        pdf_bytes = store.asset_path(source_record).read_bytes()
                        if hashlib.sha256(pdf_bytes).hexdigest() != source_record.content_hash:
                            raise ValueError("Retained visual source changed.")
                        reference_pages.extend((f"REFERENCE {selection.asset_id} page {page_index + 1}", pdf_bytes, page_index)
                                               for page_index in selection.page_indices)
                visual = compose_visual_evidence(target_images, reference_pages)
                image = visual.image
                digest = hashlib.sha256(image).hexdigest()
                destination = store.visual_path(job, item.id)
                destination.parent.mkdir(parents=True, exist_ok=True)
                if destination.exists():
                    if hashlib.sha256(destination.read_bytes()).hexdigest() != digest:
                        raise ValueError("Retained visual evidence changed.")
                else:
                    with destination.open("xb") as stream:
                        stream.write(image)
                visual_metadata = {"work_id": str(item.id), "sha256": digest, "width": visual.width,
                                   "height": visual.height, "labels": list(visual.labels)}
            except Exception:
                item.status, item.reason = "unverified", "visual_evidence_unreadable_or_over_limit"
                item.save(using=store.database)
                return True
        ledger = self._reserve(job, item)
        if ledger is None:
            store.query(store.models.ReviewJob).filter(pk=job.pk, status__in=["queued", "running"]).update(
                status="budget_paused", reason=store.budget_status().get("reason") or "allowance_exhausted",
                version=F("version") + 1, updated_at=timezone.now(),
            )
            return True
        try:
            schema = SourceMapping if item.stage == "mapping" else AIComparison
            response = asyncio.run(self._request(prompt, job, image=image, response_schema=schema.model_json_schema()))
        except Exception:
            from .copilot_client import StructuredResponse

            response = StructuredResponse("request_error", request_sent=True)
        with transaction.atomic(using=store.database):
            ledger.usage = {name: value for name, value in response.usage.items()
                            if type(value) in (int, float) and math.isfinite(value) and value >= 0}
            reported = response.usage.get("reported_nano_aiu")
            accounted = type(reported) in (int, float) and math.isfinite(reported) and reported >= 0
            ledger.state = "completed" if accounted else "unknown" if response.request_sent else "not_sent"
            if not response.request_sent and response.status != "cleanup_error":
                store.query(store.models.ReviewBudget).filter(name="pilot").update(
                    reserved_credits=F("reserved_credits") - ledger.reserved_credits,
                )
                ledger.reserved_credits = 0
            ledger.save(using=store.database)
            item.reason = response.status
            item.status = "unverified"
            if response.status == "model":
                try:
                    if item.stage == "mapping":
                        mapping = validate_mapping(response.content, sources, evidence)
                        item.result = {"mapping": mapping.model_dump(mode="json")}
                        item.status, item.reason = "completed", ""
                    else:
                        item.result = validate_comparison(response.content, group, evidence, snapshot.content_hash)
                        item.status, item.reason = "completed", ""
                except (ValueError, TypeError) as error:
                    item.reason = "invalid_evidence_response"
                    item.result = {"validation_error": str(error)[:2000],
                                   "rejected_response": response.content[:500000] if isinstance(response.content, str) else None}
            if visual_metadata:
                item.result["visual_evidence"] = visual_metadata
                for finding in item.result.get("findings", []):
                    finding["visual_evidence"] = visual_metadata
            item.result["provenance"] = {"requested_model": job.model_id, "reported_models": response.reported_models,
                                         "prompt_hash": hashlib.sha256(prompt.encode("utf-8")).hexdigest(),
                                         "prompt_version": PROMPT_VERSION, "sdk_version": SDK_VERSION,
                                         "runtime_version": RUNTIME_VERSION, "request_sent": response.request_sent}
            item.save(using=store.database)
            current = store.get_job(job.owner, job.id)
            if ledger.state == "unknown" or response.status == "cleanup_error":
                reason = "usage_unknown" if ledger.state == "unknown" else "cleanup_error"
                store.query(store.models.ReviewBudget).filter(name="pilot").update(blocked_reason=reason)
                self._set_job(current, "cancelled" if current.status == "cancelling" else "interrupted", reason)
            elif current.status == "cancelling" or response.status == "cancelled":
                self._set_job(current, "cancelled")
            elif current.status == "pausing":
                self._set_job(current, "paused")
            elif response.status not in {"model", "invalid_response", "input_limit", "truncated"}:
                self._set_job(current, "paused", response.status)
        return True