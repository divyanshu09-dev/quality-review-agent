"""Canonical synthetic-only wrapper around the optional application classifier."""

from QualityReviewAgent.engine.pipeline import copilot_classifier
from QualityReviewAgent.engine.pipeline.copilot_classifier import (
    CopilotOptions, CopilotSetupError, RUNTIME_VERSION, SDK_VERSION, USAGE_FIELDS,
    check_configuration, create_client, load_credential,
)
from QualityReviewAgent.engine.pipeline.schemas import Finding


async def run_copilot(cases, options, directory, *, list_models=False, confirm_holdout=False, client_factory=None):
    from benchmark_slm import validate_copilot_cases

    validate_copilot_cases({"schema_version": 1, "synthetic": True, "cases": cases})
    if not confirm_holdout and any(case["split"] == "holdout" for case in cases):
        raise CopilotSetupError("Freeze development choices before enabling the holdout benchmark")
    findings = [Finding.model_validate(case["finding"]) for case in cases]
    return await copilot_classifier.run_findings(
        findings, options, directory, list_models=list_models, client_factory=client_factory or create_client,
    )