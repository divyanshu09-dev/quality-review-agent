"""Submit once, then inspect a synthetic review through the existing local worker."""

import argparse
import hashlib
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from urllib.request import urlopen

import fitz
from lxml import etree


REQUEST_KEY = "synthetic-connection-check-2026-11-27-v1"
OWNER = hashlib.sha256(b"local-reviewer").hexdigest()
MODEL = "gpt-6-luna"


def submit_check(store, readiness):
    from QualityReviewAgent.engine.pipeline.review_jobs import ACTIVE_STATES, ReviewConflict
    from QualityReviewAgent.engine.pipeline.schemas import WordCapture
    from QualityReviewAgent.engine.pipeline.word_snapshot import WORD_NS

    existing = store.query(store.models.ReviewJob).filter(owner=OWNER, idempotency_key=REQUEST_KEY).first()
    if existing is not None:
        return existing
    if not (readiness.get("available") and readiness.get("worker_available")
            and readiness.get("model") == MODEL and readiness.get("session_allowance_credits") == 30):
        raise ReviewConflict("The live worker must use gpt-6-luna with a 30-credit session reservation.")
    budget = store.budget_status()
    if not budget["available"] or budget.get("remaining_credits", 0) < 60:
        raise ReviewConflict("The existing allowance cannot cover the 60-credit diagnostic reservation.")
    if store.query(store.models.ReviewJob).filter(status__in=ACTIVE_STATES).exists():
        raise ReviewConflict("Wait for the active review before submitting the diagnostic.")
    if store.query(store.models.ReviewUsageLedger).filter(state__in=["reserved", "unknown"]).exists():
        raise ReviewConflict("Unsettled usage must be reconciled before this diagnostic.")
    text = "Synthetic connection test: the sample contains 20 items."
    document = etree.Element(f"{{{WORD_NS}}}document", nsmap={"w": WORD_NS})
    body = etree.SubElement(document, f"{{{WORD_NS}}}body")
    paragraph = etree.SubElement(body, f"{{{WORD_NS}}}p")
    run = etree.SubElement(paragraph, f"{{{WORD_NS}}}r")
    etree.SubElement(run, f"{{{WORD_NS}}}t").text = text
    capture = WordCapture(body_ooxml=etree.tostring(document, encoding="unicode"), current_text=text,
                          paragraphs=[{"index": 0, "current_text": text}], tables=[])
    with TemporaryDirectory(prefix="qr-synthetic-connection-") as temporary:
        source = Path(temporary) / "Synthetic connection reference.pdf"
        with fitz.open() as pdf:
            page = pdf.new_page()
            page.insert_text((72, 72), "Synthetic connection test: the sample contains 23 items.")
            pdf.save(source)
        job, _created = store.create_job(OWNER, capture, [source], REQUEST_KEY, model_id=MODEL,
                                        defer_extraction=True)
    return store.control(OWNER, job.id, "start", job.version)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--submit", action="store_true", help="Authorize the one-time synthetic review (up to two calls).")
    args = parser.parse_args()
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
    from QualityReviewAgent import local_dev
    from QualityReviewAgent.engine.pipeline.review_jobs import ReviewConflict, ReviewStore

    local_dev.create_application()
    store = ReviewStore()
    try:
        job = store.query(store.models.ReviewJob).filter(owner=OWNER, idempotency_key=REQUEST_KEY).first()
        if args.submit and job is None:
            try:
                with urlopen("https://localhost:3003/quality_review_agent/api/review-status", timeout=10) as response:
                    if response.headers.get("X-QualityReview-Mode") != "local-development":
                        raise ValueError("Unexpected service")
                    readiness = json.load(response)
            except Exception:
                print(json.dumps({"submitted": False, "reason": "Trusted local service readiness could not be verified."}))
                return 1
            job = submit_check(store, readiness)
    except ReviewConflict as error:
        print(json.dumps({"submitted": False, "reason": str(error)}))
        return 1
    report = {"budget": store.budget_status(), "diagnostic": None}
    if job is not None:
        report["diagnostic"] = {
            "id": str(job.id), "status": job.status, "reason": job.reason,
            "work": list(store.query(store.models.ReviewWorkItem).filter(job=job).values("stage", "status", "reason", "result")),
            "usage": list(store.query(store.models.ReviewUsageLedger).filter(job=job).values("state", "usage")),
        }
    print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())