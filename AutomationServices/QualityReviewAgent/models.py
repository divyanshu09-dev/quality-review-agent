import uuid

from django.db import models


class ReviewSource(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    owner = models.CharField(max_length=128, db_index=True)
    content_hash = models.CharField(max_length=64)
    file_name = models.CharField(max_length=255)
    evidence = models.JSONField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["owner", "content_hash", "file_name"], name="qr_source_version")]


class ReviewJob(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    owner = models.CharField(max_length=128, db_index=True)
    idempotency_key = models.CharField(max_length=100)
    request_hash = models.CharField(max_length=64)
    capture = models.JSONField()
    snapshot = models.JSONField()
    sources = models.ManyToManyField(ReviewSource, related_name="jobs")
    scope = models.CharField(max_length=100, default="all")
    model_id = models.CharField(max_length=128, default="")
    prompt_version = models.CharField(max_length=50, default="ai-primary-v2")
    status = models.CharField(max_length=32, default="prepared", db_index=True)
    reason = models.CharField(max_length=200, default="")
    version = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["owner", "idempotency_key"], name="qr_job_idempotency")]


class ReviewWorkItem(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    job = models.ForeignKey(ReviewJob, on_delete=models.CASCADE, related_name="work_items")
    item_key = models.CharField(max_length=64)
    stage = models.CharField(max_length=24)
    unit_ids = models.JSONField(default=list)
    payload = models.JSONField(default=dict)
    status = models.CharField(max_length=32, default="pending", db_index=True)
    result = models.JSONField(default=dict)
    reason = models.CharField(max_length=200, default="")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["job", "item_key"], name="qr_work_checkpoint")]


class ReviewDecisionEvent(models.Model):
    id = models.BigAutoField(primary_key=True)
    job = models.ForeignKey(ReviewJob, on_delete=models.CASCADE, related_name="decision_events")
    finding_id = models.CharField(max_length=64)
    actor = models.CharField(max_length=128)
    version = models.PositiveIntegerField()
    decision = models.CharField(max_length=24)
    rationale = models.TextField(default="")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["job", "finding_id", "version"], name="qr_decision_version")]


class ReviewUsageLedger(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    job = models.ForeignKey(ReviewJob, null=True, on_delete=models.SET_NULL)
    work_item = models.ForeignKey(ReviewWorkItem, null=True, on_delete=models.SET_NULL)
    owner = models.CharField(max_length=128, db_index=True)
    reserved_credits = models.DecimalField(max_digits=12, decimal_places=4)
    state = models.CharField(max_length=24, default="reserved")
    usage = models.JSONField(default=dict)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)


class ReviewWorkerLease(models.Model):
    name = models.CharField(max_length=32, primary_key=True)
    token = models.CharField(max_length=64)
    expires_at = models.DateTimeField()
    stop_requested = models.BooleanField(default=False)


class ReviewBudget(models.Model):
    name = models.CharField(max_length=32, primary_key=True)
    allowance_credits = models.DecimalField(max_digits=12, decimal_places=4)
    reserved_credits = models.DecimalField(max_digits=12, decimal_places=4, default=0)
    blocked_reason = models.CharField(max_length=100, default="")