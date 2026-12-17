import django
import pytest
from django.conf import settings
from django.db import connections

from QualityReviewAgent.engine.pipeline.review_jobs import ReviewConflict, ReviewStore
from test_word_snapshot import capture, paragraph


@pytest.fixture
def review_store(tmp_path):
    if not settings.configured:
        settings.configure(SECRET_KEY="isolated-review-tests", INSTALLED_APPS=["QualityReviewAgent"], USE_TZ=True)
    django.setup()
    alias = "review_tests"
    configured = connections.configure_settings({
        **connections.databases, alias: {"ENGINE": "django.db.backends.sqlite3", "NAME": str(tmp_path / "reviews.sqlite3")},
    })
    connections.databases[alias] = configured[alias]
    store = ReviewStore(tmp_path / "evidence", database=alias)
    models = store.models
    with connections[alias].schema_editor() as editor:
        for model in [models.ReviewSource, models.ReviewJob, models.ReviewWorkItem,
                      models.ReviewDecisionEvent, models.ReviewUsageLedger, models.ReviewWorkerLease, models.ReviewBudget]:
            editor.create_model(model)
    try:
        yield store
    finally:
        connections[alias].close()
        del connections[alias]
        del connections.databases[alias]


def create_review(store, paths=(), key="request-1"):
    return store.create_job("reviewer", capture(paragraph("Table context"), ["Table context"]), paths, key)[0]


def test_job_creation_is_idempotent_and_rejects_reused_key_with_other_evidence(review_store):
    first = create_review(review_store)
    second = create_review(review_store)
    assert first.id == second.id
    with pytest.raises(ReviewConflict, match="different evidence"):
        review_store.create_job("reviewer", capture(paragraph("Different"), ["Different"]), [], "request-1")


def test_review_ownership_is_not_derived_from_job_identifier(review_store):
    job = create_review(review_store)
    with pytest.raises(review_store.models.ReviewJob.DoesNotExist):
        review_store.get_job("other-reviewer", job.id)


def test_legacy_review_identity_is_derived_without_rewriting_evidence(review_store, monkeypatch):
    import copy
    from QualityReviewAgent.engine.pipeline import review_jobs
    from test_word_snapshot import packaged_figure_capture

    job = review_store.create_job("reviewer", packaged_figure_capture(), [], "legacy-image-identity")[0]
    expected = job.snapshot["annotation_hash"]
    job.snapshot.pop("annotation_version")
    job.snapshot["annotation_hash"] = "legacy-export-identity"
    job.save(using=review_store.database)
    original = copy.deepcopy(job.snapshot)
    assert review_store.summary(job)["annotation_hash"] == expected
    monkeypatch.setattr(review_jobs, "prepare_word_snapshot", lambda *_args: pytest.fail("Identity was not cached"))
    assert review_store.summary(job)["annotation_hash"] == expected
    job.refresh_from_db(using=review_store.database)
    assert job.snapshot == original
    assert not review_store.query(review_store.models.ReviewUsageLedger).exists()


def test_idle_worker_survives_sqlite_lease_contention(review_store, monkeypatch):
    import sqlite3
    from QualityReviewAgent.engine.pipeline.copilot_classifier import ReviewConfiguration
    from QualityReviewAgent.engine.pipeline.review_jobs import ReviewWorker

    connection = connections[review_store.database]
    connection.close()
    monkeypatch.setitem(connection.settings_dict["OPTIONS"], "timeout", 0.02)
    worker = ReviewWorker(review_store, ReviewConfiguration())
    assert worker.claim()
    with sqlite3.connect(connection.settings_dict["NAME"]) as writer:
        writer.execute("BEGIN IMMEDIATE")
        try:
            assert worker.run_next() is False
        finally:
            writer.rollback()
    assert worker.claim()
    assert not review_store.query(review_store.models.ReviewUsageLedger).exists()


def test_worker_does_not_hide_other_lease_database_errors(review_store, monkeypatch):
    import sqlite3
    from django.db import OperationalError
    from QualityReviewAgent.engine.pipeline.copilot_classifier import ReviewConfiguration
    from QualityReviewAgent.engine.pipeline.review_jobs import ReviewWorker

    worker = ReviewWorker(review_store, ReviewConfiguration())

    def fail_claim():
        cause = sqlite3.OperationalError("unavailable database")
        cause.sqlite_errorcode = sqlite3.SQLITE_CANTOPEN
        raise OperationalError("unavailable database") from cause

    monkeypatch.setattr(worker, "claim", fail_claim)
    with pytest.raises(OperationalError):
        worker.run_next()


@pytest.mark.parametrize("allowance", [5000, 10000])
def test_explicit_budget_increase_preserves_usage_blocks_and_review_state(review_store, allowance):
    budget = review_store.initialize_budget(1000)
    budget.reserved_credits = 30
    budget.blocked_reason = "usage_unknown"
    budget.save(using=review_store.database)
    job = create_review(review_store)
    job.status = "budget_paused"
    job.save(using=review_store.database)
    ledger = review_store.query(review_store.models.ReviewUsageLedger).create(
        job=job, owner=job.owner, state="unknown", reserved_credits=30,
    )
    before = list(review_store.query(review_store.models.ReviewUsageLedger).values())
    for _attempt in range(2):
        updated = review_store.increase_budget(allowance, expected_allowance=1000)
        assert updated.allowance_credits == allowance
        assert updated.reserved_credits == 30
        assert updated.blocked_reason == "usage_unknown"
    assert review_store.budget_status()["remaining_credits"] == allowance - 30
    assert review_store.budget_status()["available"] is False
    assert list(review_store.query(review_store.models.ReviewUsageLedger).values()) == before
    assert review_store.query(review_store.models.ReviewUsageLedger).get(pk=ledger.pk).state == "unknown"
    assert review_store.get_job(job.owner, job.id).status == "budget_paused"


@pytest.mark.parametrize("allowance", [0, -1, 999, 10001, "NaN", "Infinity", "invalid", None])
def test_budget_increase_rejects_invalid_or_unapproved_totals(review_store, allowance):
    review_store.initialize_budget(1000)
    with pytest.raises(ValueError):
        review_store.increase_budget(allowance, expected_allowance=1000)
    assert review_store.budget_status()["allowance_credits"] == 1000


def test_budget_increase_requires_existing_expected_allowance_and_idle_reviews(review_store):
    with pytest.raises(ReviewConflict, match="Initialize"):
        review_store.increase_budget(5000, expected_allowance=1000)
    review_store.initialize_budget(1000)
    with pytest.raises(ReviewConflict, match="changed"):
        review_store.increase_budget(5000, expected_allowance=900)
    job = create_review(review_store)
    review_store.control(job.owner, job.id, "start", job.version)
    with pytest.raises(ReviewConflict, match="Pause"):
        review_store.increase_budget(5000, expected_allowance=1000)
    assert review_store.budget_status()["allowance_credits"] == 1000


@pytest.mark.parametrize("allowance", [5000, 10000])
def test_budget_increase_command_updates_only_the_existing_allowance(review_store, monkeypatch, capsys, allowance):
    import json
    from QualityReviewAgent import local_dev
    from QualityReviewAgent.engine.pipeline import review_jobs

    budget = review_store.initialize_budget(1000)
    budget.reserved_credits = 990
    budget.save(using=review_store.database)
    monkeypatch.setattr(local_dev.sys, "argv", ["local_dev.py", "--review-increase-budget-to", str(allowance),
                                              "--expected-review-budget", "1000"])
    monkeypatch.setattr(local_dev, "PORT", local_dev.PORT)
    monkeypatch.setattr(local_dev, "ORIGIN", local_dev.ORIGIN)
    monkeypatch.setattr(local_dev, "create_application", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(review_jobs, "ReviewStore", lambda: review_store)
    local_dev.main()
    status = json.loads(capsys.readouterr().out)
    assert status["allowance_credits"] == allowance
    assert status["reserved_credits"] == 990
    assert status["remaining_credits"] == allowance - 990
    assert not review_store.query(review_store.models.ReviewWorkerLease).exists()
    assert not review_store.query(review_store.models.ReviewJob).exists()


@pytest.mark.parametrize("arguments", [
    ["--review-increase-budget-to", "5000"],
    ["--expected-review-budget", "1000"],
    ["--review-increase-budget-to", "5000", "--expected-review-budget", "1000", "--review-budget-credits", "1000"],
])
def test_budget_increase_command_rejects_ambiguous_approval(monkeypatch, arguments):
    from QualityReviewAgent import local_dev

    monkeypatch.setattr(local_dev.sys, "argv", ["local_dev.py", *arguments])
    monkeypatch.setattr(local_dev, "create_application", lambda *_args, **_kwargs: pytest.fail("Unexpected database access"))
    with pytest.raises(SystemExit) as error:
        local_dev.main()
    assert error.value.code == 2


def test_review_control_uses_version_checks_and_real_worker_states(review_store):
    job = create_review(review_store)
    job = review_store.control("reviewer", job.id, "start", job.version)
    assert job.status == "queued"
    with pytest.raises(ReviewConflict):
        review_store.control("reviewer", job.id, "pause", 0)
    with pytest.raises(ReviewConflict, match="Cancel"):
        review_store.delete_job("reviewer", job.id)
    job = review_store.control("reviewer", job.id, "pause", job.version)
    assert job.status == "paused"
    job.status = "running"
    job.save(using=review_store.database)
    assert review_store.control("reviewer", job.id, "cancel", job.version).status == "cancelling"


@pytest.mark.parametrize(("state", "sent", "reserved", "reason", "retry"), [
    ("not_sent", False, 0, "authentication_error", True),
    ("not_sent", False, 0, "request_error", True),
    ("unknown", True, 30, "request_error", False),
    ("completed", True, 30, "request_error", False),
    ("not_sent", False, 30, "cleanup_error", False),
    ("not_sent", False, 0, "invalid_evidence_response", False),
    ("not_sent", True, 0, "request_error", False),
    (None, False, 0, "request_error", False),
])
def test_explicit_resume_requeues_only_confirmed_unsent_work(review_store, state, sent, reserved, reason, retry):
    job = create_review(review_store)
    job.status = "paused"
    job.save(using=review_store.database)
    item = review_store.query(review_store.models.ReviewWorkItem).create(
        job=job, item_key="failed-mapping", stage="mapping", status="unverified", reason=reason,
        result={"provenance": {"request_sent": sent}},
    )
    if state is not None:
        review_store.query(review_store.models.ReviewUsageLedger).create(
            job=job, work_item=item, owner=job.owner, state=state, reserved_credits=reserved,
        )
    resumed = review_store.control(job.owner, job.id, "resume", job.version)
    item.refresh_from_db(using=review_store.database)
    assert resumed.status == "queued"
    assert item.status == ("pending" if retry else "unverified")
    assert item.reason == ("" if retry else reason)
    assert review_store.query(review_store.models.ReviewUsageLedger).count() == (state is not None)


def test_source_versions_are_immutable_owned_copies_and_deletion_keeps_original(review_store, source_pdf):
    original = source_pdf.read_bytes()
    job = create_review(review_store, [source_pdf])
    source = job.sources.using(review_store.database).get()
    retained = review_store.asset_path(source)
    assert retained.read_bytes() == original
    source_pdf.write_bytes(b"new library version")
    assert retained.read_bytes() == original
    review_store.delete_job("reviewer", job.id)
    assert not retained.exists()
    assert source_pdf.read_bytes() == b"new library version"


def test_shared_source_version_survives_until_its_last_review_is_deleted(review_store, source_pdf):
    first = create_review(review_store, [source_pdf])
    second = create_review(review_store, [source_pdf], key="request-2")
    source = second.sources.using(review_store.database).get()
    review_store.delete_job("reviewer", first.id)
    assert review_store.asset_path(source).exists()
    review_store.delete_job("reviewer", second.id)
    assert not review_store.asset_path(source).exists()


def test_deferred_preparation_freezes_sources_without_extracting_or_spending(review_store, source_pdf, monkeypatch):
    from QualityReviewAgent.engine.pipeline import review_jobs

    extractor = review_jobs.extract_pdf_evidence
    monkeypatch.setattr(review_jobs, "extract_pdf_evidence", lambda *_args: pytest.fail("Extracted inside submission"))
    original = source_pdf.read_bytes()
    job = review_store.create_job("reviewer", capture(paragraph("Table context"), ["Table context"]), [source_pdf],
                                  "deferred-1", model_id="synthetic-model", defer_extraction=True)[0]
    source_pdf.write_bytes(b"library changed after submission")
    source = job.sources.using(review_store.database).get()
    assert review_store.asset_path(source).read_bytes() == original
    assert source.evidence == {}
    assert review_store.summary(job)["preparation"] == {"total": 1, "completed": 0, "failed": 0}
    review_store.control("reviewer", job.id, "start", job.version)
    monkeypatch.setattr(review_jobs, "extract_pdf_evidence", extractor)

    async def send(*_args, **_kwargs):
        pytest.fail("Preparation must not call AI")

    worker = review_jobs.ReviewWorker(review_store, worker_configuration(review_store), send=send)
    assert worker.run_next()
    source.refresh_from_db(using=review_store.database)
    assert source.evidence["file_name"] == source_pdf.name
    assert source.evidence["pages"]
    assert review_store.summary(job)["preparation"]["completed"] == 1
    assert not review_store.query(review_store.models.ReviewUsageLedger).exists()


def test_source_extraction_reuses_only_exact_retained_versions(review_store, source_pdf, monkeypatch):
    from QualityReviewAgent.engine.pipeline import review_jobs

    create_review(review_store, [source_pdf])
    monkeypatch.setattr(review_jobs, "extract_pdf_evidence", lambda *_args: pytest.fail("Cached PDF was re-extracted"))
    second = create_review(review_store, [source_pdf], key="cached-2")
    assert second.sources.using(review_store.database).get().evidence["pages"]


def test_full_review_preflight_blocks_insufficient_allowance_before_any_model_call(review_store, source_pdf):
    import json
    from QualityReviewAgent.engine.pipeline.copilot_client import StructuredResponse
    from QualityReviewAgent.engine.pipeline.review_jobs import ReviewWorker

    review_store.initialize_budget(30)
    job = review_store.create_job("reviewer", capture(paragraph("Table context"), ["Table context"]), [source_pdf],
                                  "preflight", model_id="synthetic-model", defer_extraction=True)[0]
    review_store.control("reviewer", job.id, "start", job.version)
    calls = []

    async def send(prompt, **_kwargs):
        calls.append(prompt)
        return StructuredResponse("model", json.dumps({"schema_version": 1, "status": "unresolved", "selections": [],
                                                       "explanation": "No relevant evidence in this batch."}),
                                  {"reported_nano_aiu": 1000}, True)

    worker = ReviewWorker(review_store, worker_configuration(review_store), send=send)
    assert worker.run_next() and worker.run_next()
    current = review_store.get_job("reviewer", job.id)
    assert current.status == "budget_paused" and current.reason == "review_exceeds_allowance"
    assert review_store.summary(current)["stage"] == "budget_paused"
    assert calls == [] and review_store.budget_status()["reserved_credits"] == 0
    plan = review_store.summary(current)["plan"]
    assert plan["calls_upper_bound"] == 2 and plan["remaining_reservation_upper_bound"] == 60
    review_store.control("reviewer", job.id, "resume", current.version, allow_partial=True)
    assert worker.run_next()
    assert len(calls) == 1 and review_store.budget_status()["reserved_credits"] == 30


def test_preparation_interruption_is_recoverable_without_unknown_ai_usage(review_store, source_pdf):
    from datetime import timedelta
    from django.utils import timezone
    from QualityReviewAgent.engine.pipeline.review_jobs import ReviewWorker

    review_store.initialize_budget(60)
    job = review_store.create_job("reviewer", capture(paragraph("Table context"), ["Table context"]), [source_pdf],
                                  "recover-prepare", model_id="synthetic-model", defer_extraction=True)[0]
    review_store.query(review_store.models.ReviewWorkItem).filter(job=job, stage="prepare").update(status="running")
    review_store.query(review_store.models.ReviewWorkerLease).create(name="local", token="old",
                                                                   expires_at=timezone.now() - timedelta(seconds=1))
    assert ReviewWorker(review_store, worker_configuration(review_store)).claim()
    assert review_store.query(review_store.models.ReviewWorkItem).get(job=job, stage="prepare").status == "pending"
    assert review_store.budget_status()["reason"] == ""


def test_unreadable_deferred_reference_finishes_partial_without_ai(review_store, source_pdf):
    from QualityReviewAgent.engine.pipeline.review_jobs import ReviewWorker

    source_pdf.write_bytes(b"not a readable PDF")
    job = review_store.create_job("reviewer", capture(paragraph("Table context"), ["Table context"]), [source_pdf],
                                  "unreadable", model_id="synthetic-model", defer_extraction=True)[0]
    review_store.control("reviewer", job.id, "start", job.version)

    async def send(*_args, **_kwargs):
        pytest.fail("Unreadable references must not reach AI")

    worker = ReviewWorker(review_store, worker_configuration(review_store), send=send)
    assert worker.run_next() and worker.run_next()
    current = review_store.get_job("reviewer", job.id)
    assert current.status == "partial" and current.reason == "source_preparation_failed"
    assert not review_store.query(review_store.models.ReviewUsageLedger).exists()


def test_decisions_are_versioned_events_not_overwritten_ai_results(review_store):
    job = create_review(review_store)
    item = review_store.query(review_store.models.ReviewWorkItem).create(
        job=job, item_key="item", stage="compare", status="completed",
        result={"findings": [{"finding_id": "finding-1", "message": "Synthetic finding"}]},
    )
    first = review_store.decide("reviewer", job.id, "finding-1", "confirmed")
    review_store.decide("reviewer", job.id, "finding-1", "acceptable", "Documented summary", version=first.version)
    with pytest.raises(ReviewConflict):
        review_store.decide("reviewer", job.id, "finding-1", "pending", version=first.version)
    assert review_store.query(review_store.models.ReviewDecisionEvent).filter(job=job).count() == 2
    assert review_store.summary(job)["decisions"]["finding-1"]["decision"] == "acceptable"
    item.refresh_from_db(using=review_store.database)
    assert item.result["findings"][0]["message"] == "Synthetic finding"


def test_deleting_review_keeps_nonclinical_usage_accounting(review_store):
    job = create_review(review_store)
    ledger = review_store.query(review_store.models.ReviewUsageLedger).create(
        job=job, owner="reviewer", reserved_credits=30, state="unknown",
    )
    review_store.delete_job("reviewer", job.id)
    ledger.refresh_from_db(using=review_store.database)
    assert ledger.job_id is None
    assert ledger.reserved_credits == 30
    assert ledger.state == "unknown"


def worker_configuration(store):
    from QualityReviewAgent.engine.pipeline.copilot_classifier import ReviewConfiguration

    return ReviewConfiguration(enabled=True, model="synthetic-model", max_findings=1, max_ai_credits=30,
                               policy_approved=True, token_rotation_confirmed=True, runtime_directory=store.root)


def queue_review(store):
    job = store.create_job("reviewer", capture(paragraph("Table context"), ["Table context"]), [],
                           "request-1", model_id="synthetic-model")[0]
    return store.control("reviewer", job.id, "start", job.version)


def test_worker_lease_prevents_second_worker(review_store):
    from QualityReviewAgent.engine.pipeline.review_jobs import ReviewWorker

    first = ReviewWorker(review_store, worker_configuration(review_store))
    second = ReviewWorker(review_store, worker_configuration(review_store))
    assert first.claim()
    assert not second.claim()
    first.release()
    assert second.claim()


def test_stopped_worker_lease_cannot_be_renewed(review_store):
    from QualityReviewAgent.engine.pipeline.review_jobs import ReviewWorker

    worker = ReviewWorker(review_store, worker_configuration(review_store))
    assert worker.claim()
    review_store.query(review_store.models.ReviewWorkerLease).filter(token=worker.token).update(stop_requested=True)
    assert not worker.claim()


@pytest.mark.parametrize("sent", [False, True])
def test_worker_failure_never_replays_unknown_paid_work(review_store, sent):
    from QualityReviewAgent.engine.pipeline.review_jobs import ReviewWorker

    review_store.initialize_budget(60)
    job = queue_review(review_store)
    worker = ReviewWorker(review_store, worker_configuration(review_store))
    assert worker.claim()
    worker.current_job_id = job.id
    if sent:
        item = review_store.query(review_store.models.ReviewWorkItem).create(job=job, item_key="inflight", stage="compare", status="running")
        review_store.query(review_store.models.ReviewUsageLedger).create(job=job, work_item=item, owner=job.owner,
                                                                         reserved_credits=30, state="reserved")
    worker.record_failure()
    current = review_store.get_job(job.owner, job.id)
    assert current.status == ("interrupted" if sent else "paused")
    assert current.reason == ("usage_unknown" if sent else "worker_failed")
    assert review_store.budget_status()["reason"] == ("usage_unknown" if sent else "")
    if sent:
        assert review_store.query(review_store.models.ReviewUsageLedger).get(job=job).state == "unknown"


def test_readiness_does_not_report_a_dead_supervised_worker_as_available(review_store, monkeypatch):
    from types import SimpleNamespace
    from django.test import override_settings
    from QualityReviewAgent.engine.pipeline.review_jobs import ReviewWorker

    configuration = worker_configuration(review_store)
    review_store.initialize_budget(60)
    assert ReviewWorker(review_store, configuration).claim()
    with override_settings(QR_AI_PRIMARY=True, QR_REVIEW_WORKER_PROCESS=SimpleNamespace(poll=lambda: 1),
                           BASE_DIR=review_store.root, EXTERNAL_STORAGE=str(review_store.root)):
        from QualityReviewAgent import review_views

        monkeypatch.setattr(review_views, "get_review_configuration", lambda: configuration)
        monkeypatch.setattr(review_views, "review_status", lambda **_kwargs: {"available": True, "reason": "configured_unverified"})
        ready = review_views._ready(review_store)
    assert not ready["available"] and not ready["worker_available"]
    assert ready["reason"] == "worker_unavailable"


def test_late_worker_checkpoint_cannot_overwrite_cancellation(review_store):
    from QualityReviewAgent.engine.pipeline.review_jobs import ReviewWorker

    job = queue_review(review_store)
    review_store.control("reviewer", job.id, "cancel", job.version)
    ReviewWorker(review_store, worker_configuration(review_store))._set_job(job, "completed")
    assert review_store.get_job("reviewer", job.id).status == "cancelled"


def test_failed_job_creation_removes_only_new_owned_artifacts(review_store, source_pdf):
    existing = create_review(review_store, [source_pdf])
    retained = review_store.asset_path(existing.sources.using(review_store.database).get())
    duplicate = source_pdf.with_name("other-version-name.pdf")
    duplicate.write_bytes(source_pdf.read_bytes())
    with pytest.raises(ValueError, match="Duplicate source"):
        create_review(review_store, [source_pdf, duplicate], key="failed-request")
    assert retained.exists() and source_pdf.exists() and duplicate.exists()
    assert review_store.query(review_store.models.ReviewSource).count() == 1
    assert list(review_store.root.glob("sources/*/*.pdf")) == [retained]


@pytest.mark.parametrize("reported", [None, -1, float("inf"), {}, 1000])
def test_incomplete_usage_blocks_further_spending(review_store, source_pdf, reported):
    from QualityReviewAgent.engine.pipeline.copilot_client import StructuredResponse
    from QualityReviewAgent.engine.pipeline.review_jobs import ReviewWorker

    review_store.initialize_budget(60)
    job = review_store.create_job("reviewer", capture(paragraph("Table context"), ["Table context"]), [source_pdf],
                                  "request-1", model_id="synthetic-model")[0]
    review_store.control("reviewer", job.id, "start", job.version)

    async def send(*_args, **_kwargs):
        return StructuredResponse("invalid_response", usage={"reported_nano_aiu": reported}, request_sent=True)

    assert ReviewWorker(review_store, worker_configuration(review_store), send=send).run_next()
    assert review_store.budget_status()["reserved_credits"] == 30
    assert review_store.budget_status()["reason"] == ("" if reported == 1000 else "usage_unknown")


def test_budget_initialization_is_not_a_reset_operation(review_store):
    budget = review_store.initialize_budget(60)
    budget.reserved_credits = 30
    budget.save(using=review_store.database)
    assert review_store.initialize_budget(60).reserved_credits == 30
    with pytest.raises(ReviewConflict):
        review_store.initialize_budget(500)
    with pytest.raises(ValueError):
        review_store.initialize_budget(float("nan"))


def test_connection_check_is_synthetic_budgeted_and_never_requeued(review_store):
    from check_review_connection import submit_check

    readiness = {"available": True, "worker_available": True, "model": "gpt-6-luna", "session_allowance_credits": 30}
    review_store.initialize_budget(60)
    job = submit_check(review_store, readiness)
    assert job.status == "queued"
    assert "20 items" in job.capture["current_text"]
    assert job.sources.using(review_store.database).get().file_name == "Synthetic connection reference.pdf"
    assert review_store.budget_status()["reserved_credits"] == 0
    review_store.query(review_store.models.ReviewJob).filter(pk=job.pk).update(status="interrupted", reason="usage_unknown")
    repeated = submit_check(review_store, {})
    assert repeated.id == job.id and repeated.status == "interrupted"
    assert review_store.query(review_store.models.ReviewJob).count() == 1


def test_connection_check_refuses_unapproved_spend_or_concurrent_review(review_store):
    from check_review_connection import submit_check

    readiness = {"available": True, "worker_available": True, "model": "gpt-6-luna", "session_allowance_credits": 30}
    with pytest.raises(ReviewConflict, match="allowance"):
        submit_check(review_store, readiness)
    review_store.initialize_budget(60)
    queue_review(review_store)
    with pytest.raises(ReviewConflict, match="active review"):
        submit_check(review_store, readiness)
    assert review_store.query(review_store.models.ReviewJob).count() == 1


def test_connection_check_refuses_a_different_model_or_session_limit(review_store):
    from check_review_connection import submit_check

    review_store.initialize_budget(60)
    for model, allowance in [("another-model", 30), ("gpt-6-luna", 60)]:
        with pytest.raises(ReviewConflict, match="live worker"):
            submit_check(review_store, {"available": True, "worker_available": True, "model": model,
                                        "session_allowance_credits": allowance})
    assert not review_store.query(review_store.models.ReviewJob).exists()


def test_explicitly_approved_thousand_credit_budget_still_has_a_ceiling(review_store):
    budget = review_store.initialize_budget(1000)
    assert budget.allowance_credits == 1000
    assert budget.reserved_credits == 0
    with pytest.raises(ValueError, match="1000-credit"):
        review_store.initialize_budget(1001)


def test_worker_without_source_evidence_marks_partial_without_a_paid_call(review_store):
    from QualityReviewAgent.engine.pipeline.review_jobs import ReviewWorker

    job = queue_review(review_store)

    async def send(*_args, **_kwargs):
        pytest.fail("No usable source evidence")

    worker = ReviewWorker(review_store, worker_configuration(review_store), send=send)
    assert worker.run_next()
    assert worker.run_next()
    assert review_store.get_job("reviewer", job.id).status == "partial"


def test_worker_pauses_before_spending_without_initialized_budget(review_store, source_pdf):
    from QualityReviewAgent.engine.pipeline.review_jobs import ReviewWorker

    job = review_store.create_job("reviewer", capture(paragraph("Table context"), ["Table context"]), [source_pdf],
                                  "request-1", model_id="synthetic-model")[0]
    review_store.control("reviewer", job.id, "start", job.version)

    async def send(*_args, **_kwargs):
        pytest.fail("Unapproved spend")

    worker = ReviewWorker(review_store, worker_configuration(review_store), send=send)
    assert worker.run_next()
    assert review_store.get_job("reviewer", job.id).status == "budget_paused"
    assert review_store.query(review_store.models.ReviewUsageLedger).count() == 0


def test_expired_worker_inflight_requests_are_not_automatically_replayed(review_store):
    from datetime import timedelta
    from django.utils import timezone
    from QualityReviewAgent.engine.pipeline.review_jobs import ReviewWorker

    review_store.initialize_budget(60)
    job = queue_review(review_store)
    review_store.query(review_store.models.ReviewWorkItem).create(job=job, item_key="in-flight", stage="compare", status="running")
    review_store.query(review_store.models.ReviewWorkerLease).create(
        name="local", token="previous-worker", expires_at=timezone.now() - timedelta(seconds=1),
    )
    assert ReviewWorker(review_store, worker_configuration(review_store)).claim()
    assert review_store.get_job("reviewer", job.id).status == "interrupted"
    assert review_store.budget_status()["reason"] == "usage_unknown"


@pytest.mark.parametrize("defer_extraction", [False, True])
def test_worker_persists_mapping_and_comparison_without_repeating_paid_work(review_store, source_pdf, defer_extraction):
    import json
    from QualityReviewAgent.engine.pipeline.copilot_client import StructuredResponse
    from QualityReviewAgent.engine.pipeline.review_jobs import ReviewWorker

    review_store.initialize_budget(60)
    job = review_store.create_job("reviewer", capture(paragraph("27.5 (2.4)"), ["27.5 (2.4)"]), [source_pdf],
                                  "request-1", model_id="synthetic-model", defer_extraction=defer_extraction)[0]
    review_store.control("reviewer", job.id, "start", job.version)
    calls = []

    async def send(prompt, **_kwargs):
        payload = json.loads(prompt.split("\nEVIDENCE:\n")[1])
        calls.append(payload)
        if "source_catalog" in payload:
            result = {"schema_version": 1, "status": "matched", "explanation": "Synthetic source mapping",
                      "selections": [{"asset_id": payload["source_catalog"][0]["asset_id"], "page_indices": [0]}]}
        else:
            span = next(span for span in payload["source_spans"] if "27.0 (2.4)" in span["text"])
            quote = {"span_id": span["span_id"], "quote": "27.0 (2.4)"}
            target_id = payload["targets"][0]["unit_id"]
            result = {"schema_version": 1, "assessments": [
                {"unit_id": target_id, "status": "finding", "reason": "Different mean", "source_evidence": [quote]}],
                "findings": [{"target_id": target_id, "target_quote": "27.5 (2.4)", "source_evidence": [quote],
                              "category": "numeric_mismatch", "severity": "error", "message": "Mean differs",
                              "explanation": "The target and source means differ."}]}
        return StructuredResponse("model", json.dumps(result), {"reported_nano_aiu": 1000, "api_calls": 1}, True)

    worker = ReviewWorker(review_store, worker_configuration(review_store), send=send)
    if defer_extraction:
        assert worker.run_next()
        assert calls == []
    assert worker.run_next()
    worker.release()
    worker = ReviewWorker(review_store, worker_configuration(review_store), send=send)
    assert worker.run_next()
    assert worker.run_next()
    assert not worker.run_next()
    current = review_store.get_job("reviewer", job.id)
    assert current.status == "completed"
    assert len(review_store.summary(current)["findings"]) == 1
    assert len(calls) == 2
    assert review_store.budget_status()["reserved_credits"] == 60
    review_store.delete_job("reviewer", job.id)
    assert review_store.budget_status()["reserved_credits"] == 60


@pytest.mark.parametrize(("scope", "unsupported_parent", "expected"), [
    ("table-0", None, "completed"),
    ("table-0", "table-0", "partial"),
    ("all", None, "partial"),
])
def test_completion_counts_unsupported_units_only_within_scope(review_store, source_pdf, scope, unsupported_parent, expected):
    import json
    from QualityReviewAgent.engine.pipeline.copilot_client import StructuredResponse
    from QualityReviewAgent.engine.pipeline.review_jobs import ReviewWorker

    review_store.initialize_budget(60)
    table = f'<w:tbl><w:tr><w:tc>{paragraph("27.0 (2.4)")}</w:tc></w:tr></w:tbl>'
    job = review_store.create_job(
        "reviewer", capture(table, ["27.0 (2.4)"], ["27.0 (2.4)"]), [source_pdf],
        "scoped-completion", model_id="synthetic-model", scope=scope,
    )[0]
    job.snapshot["units"].append({
        "unit_id": "unsupported-1", "kind": "unsupported", "text": "", "status": "unverified",
        "parent_id": unsupported_parent, "reason": "unsupported_content",
    })
    job.save(using=review_store.database)
    review_store.control(job.owner, job.id, "start", job.version)
    calls = []

    async def send(prompt, **_kwargs):
        payload = json.loads(prompt.split("\nEVIDENCE:\n")[1])
        calls.append(payload)
        if "source_catalog" in payload:
            result = {"schema_version": 1, "status": "matched", "explanation": "Synthetic mapping",
                      "selections": [{"asset_id": payload["source_catalog"][0]["asset_id"], "page_indices": [0]}]}
        else:
            span = next(span for span in payload["source_spans"] if "27.0 (2.4)" in span["text"])
            quote = {"span_id": span["span_id"], "quote": "27.0 (2.4)"}
            result = {"schema_version": 1, "findings": [], "assessments": [
                {"unit_id": target["unit_id"], "status": "assessed", "reason": "Same value", "source_evidence": [quote]}
                for target in payload["targets"]
            ]}
        return StructuredResponse("model", json.dumps(result), {"reported_nano_aiu": 1000}, True)

    worker = ReviewWorker(review_store, worker_configuration(review_store), send=send)
    assert worker.run_next() and worker.run_next() and worker.run_next()
    assert review_store.get_job(job.owner, job.id).status == expected
    assert len(calls) == 2


def test_cancel_before_submission_cannot_be_overwritten_by_worker(review_store, source_pdf, monkeypatch):
    from QualityReviewAgent.engine.pipeline.review_jobs import ReviewWorker

    review_store.initialize_budget(30)
    job = review_store.create_job("reviewer", capture(paragraph("Table context"), ["Table context"]), [source_pdf],
                                  "request-1", model_id="synthetic-model")[0]
    review_store.control("reviewer", job.id, "start", job.version)

    async def send(*_args, **_kwargs):
        pytest.fail("Cancelled work must not reach AI")

    worker = ReviewWorker(review_store, worker_configuration(review_store), send=send)
    original = worker._reserve

    def cancel_after_reservation(job, item):
        reservation = original(job, item)
        current = review_store.get_job(job.owner, job.id)
        review_store.control(job.owner, job.id, "cancel", current.version)
        return reservation

    monkeypatch.setattr(worker, "_reserve", cancel_after_reservation)
    assert worker.run_next()
    assert review_store.get_job("reviewer", job.id).status == "cancelled"
    assert review_store.budget_status()["reserved_credits"] == 0


@pytest.mark.parametrize("invalid_target", [False, True])
@pytest.mark.parametrize("scope", ["all", "figure-0"])
def test_figure_worker_sends_and_retains_visual_evidence(review_store, source_pdf, invalid_target, scope):
    import base64
    import json
    import fitz
    from QualityReviewAgent.engine.pipeline.copilot_client import StructuredResponse
    from QualityReviewAgent.engine.pipeline.review_jobs import ReviewWorker
    from test_word_snapshot import figure_capture

    with fitz.open(source_pdf) as document:
        image = document[0].get_pixmap(alpha=False).tobytes("png")
    capture = figure_capture(base64.b64encode(image).decode("ascii"))
    review_store.initialize_budget(60)
    job = review_store.create_job("reviewer", capture, [source_pdf], "visual-1", model_id="synthetic-model", scope=scope)[0]
    review_store.control("reviewer", job.id, "start", job.version)
    calls = []

    async def send(prompt, **options):
        assert options["image"].startswith(b"\x89PNG")
        payload = json.loads(prompt.split("\nEVIDENCE:\n")[1])
        calls.append(payload)
        if "source_catalog" in payload:
            result = {"schema_version": 1, "status": "matched", "explanation": "Same synthetic figure.",
                      "selections": [{"asset_id": payload["source_catalog"][0]["asset_id"], "page_indices": [0]}]}
        else:
            assert payload["assessment_unit_ids"] == ["figure-0"]
            span = payload["source_spans"][0]
            quote = {"span_id": span["span_id"], "quote": span["text"]}
            result = {"schema_version": 1, "assessments": [{"unit_id": "figure-0", "status": "finding",
                      "reason": "Synthetic image differs.", "source_evidence": [quote]}],
                      "findings": [{"target_id": "figure-0", "target_quote": "invented visual number" if invalid_target else payload["targets"][0]["text"],
                                    "source_evidence": [quote], "category": "visual", "severity": "error", "message": "Figure differs",
                                    "explanation": "An observation in the labelled image panels."}]}
        return StructuredResponse("model", json.dumps(result), {"reported_nano_aiu": 1000}, True)

    worker = ReviewWorker(review_store, worker_configuration(review_store), send=send)
    for _step in range(3):
        assert worker.run_next()
    assert review_store.get_job("reviewer", job.id).status == ("partial" if invalid_target else "completed")
    assert len(calls) == 2
    items = list(review_store.query(review_store.models.ReviewWorkItem).filter(job=job))
    paths = [review_store.visual_path(job, item.id) for item in items]
    assert all(path.exists() for path in paths)
    assert all(item.result["visual_evidence"]["sha256"] for item in items)
    comparison = next(item for item in items if item.stage == "compare")
    assert comparison.result["provenance"]["prompt_hash"]
    if invalid_target:
        assert comparison.result["validation_error"] == "Target quote is not present in the reviewed unit."
        assert "invented visual number" in comparison.result["rejected_response"]
        assert not comparison.result.get("findings")
    else:
        assert comparison.result["findings"][0]["basis"] == "visual"
    review_store.delete_job("reviewer", job.id)
    assert all(not path.exists() for path in paths) and source_pdf.exists()


@pytest.mark.parametrize("scope", ["figure-99", "table-99", "paragraph-0"])
def test_scope_rejects_missing_or_non_table_figure_units(review_store, source_pdf, scope):
    from test_word_snapshot import figure_capture

    with pytest.raises(ValueError, match="selected table or figure"):
        review_store.create_job("reviewer", figure_capture(), [source_pdf], "invalid-scope", scope=scope)
    assert not review_store.query(review_store.models.ReviewJob).exists()


def test_review_api_csrf_ownership_snapshot_history_and_evidence(review_store, source_pdf, monkeypatch):
    import hashlib
    import json
    from django.test import RequestFactory, override_settings
    from QualityReviewAgent.local_dev import LocalDevelopmentMiddleware
    from QualityReviewAgent.review_protocol import REVIEW_BUILD

    with override_settings(QR_LOCAL_ONLY=True, QR_REVIEW_ROOT=str(review_store.root),
                           BASE_DIR=review_store.root, EXTERNAL_STORAGE=str(review_store.root),
                           ALLOWED_HOSTS=["localhost"]):
        from QualityReviewAgent import review_views, views

        monkeypatch.setattr(review_views, "ReviewStore", lambda: review_store)
        monkeypatch.setattr(views, "_resolve_user_folder_session_or_cookie", lambda *_args, **_kwargs: source_pdf.parent)
        factory = RequestFactory()

        def call(handler, method="get", data=None, token=None, cookie=None, client_build=REVIEW_BUILD, **kwargs):
            request = getattr(factory, method)("/quality_review_agent/api/review-jobs", data=data or {},
                                               content_type="application/json", secure=True,
                                               HTTP_HOST="localhost:3000", HTTP_ORIGIN="https://localhost:3000",
                                               HTTP_X_QR_CLIENT_BUILD=client_build,
                                               REMOTE_ADDR="127.0.0.1")
            if token:
                request.META["HTTP_X_CSRFTOKEN"] = token
            if cookie:
                request.COOKIES["csrftoken"] = cookie
            return LocalDevelopmentMiddleware(lambda request: handler(request, **kwargs))(request)

        status = call(review_views.review_readiness)
        assert status.status_code == 200
        assert json.loads(status.content)["api_version"] == 2
        assert json.loads(status.content)["build"] == REVIEW_BUILD
        assert status["X-QR-Request-ID"]
        token = json.loads(status.content)["csrf_token"]
        cookie = status.cookies["csrftoken"].value
        evidence = capture(paragraph("Table context"), ["Table context"]).model_dump(mode="json")
        assert call(review_views.review_snapshot, "post", evidence).status_code == 403
        outdated = call(review_views.review_snapshot, "post", evidence, token, cookie, client_build="older-build")
        assert outdated.status_code == 409 and json.loads(outdated.content)["code"] == "incompatible_client"
        assert json.loads(outdated.content)["request_id"] == outdated["X-QR-Request-ID"]
        prepared = call(review_views.review_snapshot, "post", evidence, token, cookie)
        assert prepared.status_code == 200
        created = call(review_views.review_jobs, "post", {
            "capture": evidence, "source_names": [source_pdf.name], "idempotency_key": "api-1",
        }, token, cookie)
        assert created.status_code == 201
        job_id = json.loads(created.content)["id"]
        assert json.loads(call(review_views.review_jobs).content)["total"] == 1
        detail = call(review_views.review_detail, job_id=job_id)
        assert json.loads(detail.content)["retention"] == "until_explicit_deletion"
        assert json.loads(detail.content)["coverage"]["counts"]["pending"] == 1
        saved = review_store.query(review_store.models.ReviewJob).get(pk=job_id)
        from QualityReviewAgent.engine.pipeline.review_jobs import ReviewWorker
        saved = review_store.control(saved.owner, saved.id, "start", saved.version)
        worker = ReviewWorker(review_store, worker_configuration(review_store))
        assert worker.run_next()
        saved = review_store.get_job(saved.owner, saved.id)
        review_store.control(saved.owner, saved.id, "pause", saved.version)
        saved = review_store.get_job(saved.owner, saved.id)
        review_store.control(saved.owner, saved.id, "cancel", saved.version)
        assert worker.run_next()
        review_store.query(review_store.models.ReviewWorkItem).create(
            job=saved, item_key="api-comparison", stage="compare", status="completed",
            result={"findings": [{"finding_id": "finding-1"}, {"finding_id": "finding-2"}],
                    "assessments": [{"unit_id": saved.snapshot["units"][0]["unit_id"], "status": "unverified",
                                     "reason": "Source evidence is incomplete."}]},
        )
        review_store.decide(saved.owner, saved.id, "finding-1", "confirmed")
        filtered = json.loads(call(review_views.review_detail, data={"decision": "confirmed"}, job_id=job_id).content)
        assert filtered["findings_all"] == 2 and filtered["findings_total"] == 1
        assert filtered["findings"][0]["finding_id"] == "finding-1"
        assert filtered["coverage"]["units"][0]["reason"] == "Source evidence is incomplete."
        other = create_review(review_store)
        assert call(review_views.review_detail, job_id=other.id).status_code == 404
        assert call(review_views.review_control, "post", {"action": "start", "version": 0}, token, cookie, job_id=job_id).status_code == 400
        digest = hashlib.sha256(source_pdf.read_bytes()).hexdigest()
        request = factory.get("/quality_review_agent/api/review-jobs/evidence", {"asset_id": digest, "page": 0},
                              secure=True, HTTP_HOST="localhost:3000", REMOTE_ADDR="127.0.0.1")
        image = LocalDevelopmentMiddleware(lambda request: review_views.review_evidence(request, job_id=job_id))(request)
        assert image.status_code == 200 and image["Content-Type"] == "image/png"
        assert image.content.startswith(b"\x89PNG")
        assert call(review_views.review_detail, "delete", {}, token, cookie, job_id=job_id).status_code == 200