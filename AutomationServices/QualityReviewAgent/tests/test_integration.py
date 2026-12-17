"""Isolated checks for the integration points included in this partial export."""

import json
from pathlib import Path

import django
import pytest
from django.apps import apps
from django.conf import settings
from django.http import HttpResponse
from django.middleware.clickjacking import XFrameOptionsMiddleware
from django.template import Context, Engine
from django.test import RequestFactory, override_settings
from django.urls import include, path, resolve

from AutomationServices.addin_middleware import (
    AddinUserTrackerDedupeMiddleware,
    OfficeAddinCorsMiddleware,
)


@pytest.fixture(scope="module")
def integration_views(tmp_path_factory):
    if not settings.configured:
        settings.configure(
            SECRET_KEY="isolated-integration-test-key",
            INSTALLED_APPS=["QualityReviewAgent"],
        )
    django.setup()
    with override_settings(
        BASE_DIR=Path(__file__).resolve().parents[2],
        EXTERNAL_STORAGE=str(tmp_path_factory.mktemp("integration-storage")),
    ):
        from QualityReviewAgent import views

        with pytest.MonkeyPatch.context() as patcher:
            patcher.setattr(views, "UPLOAD_ROOT", Path(settings.EXTERNAL_STORAGE) / "QualityReviewAgent")
            yield views


@pytest.mark.parametrize(
    ("endpoint", "content_type"),
    [
        ("health", "application/json"),
        ("manifest.xml", "application/xml"),
        ("?et=", "text/html"),
    ],
)
def test_public_endpoints(integration_views, endpoint, content_type):
    url = "/quality_review_agent/" + endpoint
    urlconf = (path("quality_review_agent/", include("QualityReviewAgent.urls")),)
    match = resolve(url.split("?")[0], urlconf=urlconf)
    response = match.func(RequestFactory().get(url), **match.kwargs)
    try:
        assert response.status_code == 200
        assert response["Content-Type"].startswith(content_type)
        if endpoint == "health":
            assert json.loads(response.content)["status"] == "healthy"
    finally:
        response.close()


@pytest.mark.parametrize("method", ["get", "options"])
def test_office_cors_and_frame_headers(integration_views, method):
    origin = "https://word-edit.officeapps.live.com"
    request = getattr(RequestFactory(), method)(
        "/quality_review_agent/health", HTTP_ORIGIN=origin
    )
    middleware = OfficeAddinCorsMiddleware(
        XFrameOptionsMiddleware(lambda request: HttpResponse("ok"))
    )
    response = middleware(request)
    assert response.status_code == (204 if method == "options" else 200)
    assert response["Access-Control-Allow-Origin"] == origin
    assert response["Access-Control-Allow-Credentials"] == "true"
    assert response["X-Frame-Options"] not in ("DENY", "SAMEORIGIN")
    assert "https://*.officeapps.live.com" in response["Content-Security-Policy"]


def test_app_and_tracker_registration(integration_views):
    assert apps.is_installed("QualityReviewAgent")
    assert (
        "/quality_review_agent/",
        "X-QualityReview-UserTracker-Debug",
    ) in AddinUserTrackerDedupeMiddleware.APPS


def test_sso_bridge_template_tag(integration_views):
    engine = Engine(libraries={"addin_bridges": "AutomationServices.addin_bridges"})
    template = engine.from_string("{% load addin_bridges %}{% addin_sso_bridges %}")
    rendered = template.render(Context())
    assert "qr_review_sso" in rendered
    assert "/quality_review_agent/api/get-current-user" in rendered


@pytest.mark.parametrize("request_headers", [
    {"REMOTE_ADDR": "192.0.2.1"},
    {"HTTP_ORIGIN": "https://untrusted.example"},
    {"HTTP_SEC_FETCH_SITE": "cross-site"},
    {"HTTP_HOST": "localhost:8000"},
])
def test_local_profile_rejects_nonlocal_requests(integration_views, request_headers):
    from QualityReviewAgent.local_dev import LocalDevelopmentMiddleware

    headers = {"HTTP_HOST": "localhost:3000", "REMOTE_ADDR": "127.0.0.1"}
    headers.update(request_headers)
    request = RequestFactory().get("/quality_review_agent/api/get-current-user", **headers)
    with override_settings(QR_LOCAL_ONLY=True, ALLOWED_HOSTS=["localhost"]):
        response = LocalDevelopmentMiddleware(lambda request: HttpResponse("unexpected"))(request)
    assert response.status_code == 403


def test_local_identity_requires_explicit_profile(integration_views):
    from django.core.exceptions import ImproperlyConfigured
    from QualityReviewAgent.local_dev import LocalDevelopmentMiddleware

    with override_settings(QR_LOCAL_ONLY=False):
        with pytest.raises(ImproperlyConfigured):
            LocalDevelopmentMiddleware(lambda request: HttpResponse("unexpected"))


def test_local_worker_lease_waits_for_concurrent_submission(tmp_path):
    import subprocess
    import sys

    script = """
import sqlite3
import sys
import threading
from django.db import connection
from QualityReviewAgent.local_dev import create_application
from QualityReviewAgent.engine.pipeline.copilot_classifier import ReviewConfiguration
from QualityReviewAgent.engine.pipeline.review_jobs import ReviewStore, ReviewWorker

create_application(review_root=sys.argv[1])
store = ReviewStore()
with connection.schema_editor() as editor:
    editor.create_model(store.models.ReviewWorkerLease)
worker = ReviewWorker(store, ReviewConfiguration())
assert worker.claim()
writer_ready = threading.Event()
release_writer = threading.Event()
database = connection.settings_dict['NAME']

def submit():
    with sqlite3.connect(database) as writer:
        writer.execute('BEGIN IMMEDIATE')
        writer_ready.set()
        release_writer.wait(1)
        writer.rollback()

writer_thread = threading.Thread(target=submit)
writer_thread.start()
try:
    assert writer_ready.wait(5)
    assert worker.claim()
finally:
    release_writer.set()
    writer_thread.join(5)
    connection.close()
"""
    result = subprocess.run(
        [sys.executable, "-c", script, str(tmp_path)],
        cwd=Path(__file__).resolve().parents[2], capture_output=True, text=True, timeout=20,
    )
    assert result.returncode == 0, result.stdout + result.stderr


@pytest.mark.parametrize("port", [3003, 3111])
def test_local_manifest_uses_the_active_server_port(integration_views, monkeypatch, port):
    from xml.etree import ElementTree
    from QualityReviewAgent import local_dev

    origin = f"https://localhost:{port}"
    monkeypatch.setattr(local_dev, "ORIGIN", origin)
    response = local_dev.local_manifest(RequestFactory().get("/quality_review_agent/manifest.xml"))
    root = ElementTree.fromstring(response.content)
    urls = [value for element in root.iter() for value in [element.text or "", *element.attrib.values()]
            if value.startswith("https://localhost:")]
    assert urls and all(value == origin or value.startswith(origin + "/") for value in urls)
    assert any("QR_form.html?review=2" in value for value in urls)
    assert b"1.1.0.0" in response.content


def test_local_start_rejects_busy_port_before_worker(monkeypatch, capsys):
    import socket
    import sys
    from QualityReviewAgent import local_dev

    monkeypatch.setattr(local_dev, "PORT", local_dev.PORT)
    monkeypatch.setattr(local_dev, "ORIGIN", local_dev.ORIGIN)
    monkeypatch.setattr(local_dev, "prepare_certificate", lambda: pytest.fail("Certificate accessed"))
    monkeypatch.setattr(local_dev, "create_application", lambda *args, **kwargs: pytest.fail("Store accessed"))
    monkeypatch.setattr(local_dev.subprocess, "Popen", lambda *args, **kwargs: pytest.fail("Worker started"))
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as occupied:
        occupied.bind(("127.0.0.1", 0))
        occupied.listen(1)
        port = occupied.getsockname()[1]
        monkeypatch.setattr(sys, "argv", ["local_dev.py", "--port", str(port)])
        with pytest.raises(SystemExit) as result:
            local_dev.main()
    assert result.value.code == 2
    assert f"Cannot listen on localhost:{port}" in capsys.readouterr().err


def test_local_start_passes_reserved_socket_and_releases_it(monkeypatch):
    import socket
    import sys
    import uvicorn
    from QualityReviewAgent import local_dev

    monkeypatch.setattr(local_dev, "PORT", local_dev.PORT)
    monkeypatch.setattr(local_dev, "ORIGIN", local_dev.ORIGIN)
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    monkeypatch.setattr(sys, "argv", ["local_dev.py", "--port", str(port)])
    monkeypatch.setattr(local_dev, "prepare_certificate", lambda: ("unused-cert", "unused-key"))
    application = object()
    monkeypatch.setattr(local_dev, "create_application", lambda *args, **kwargs: application)
    observed = []

    def run(server, sockets):
        assert server.config.app is application
        assert sockets[0].getsockname() == ("127.0.0.1", port)
        observed.extend(sockets)

    monkeypatch.setattr(uvicorn.Server, "run", run)
    local_dev.main()
    assert len(observed) == 1 and observed[0].fileno() == -1


@pytest.mark.parametrize(("ai_requested", "ai_enabled"), [(False, False), (False, True), (True, False), (True, True)])
@pytest.mark.parametrize("explicit_baseline", [False, True])
def test_local_upload_validate_delete_clear(integration_views, monkeypatch, tmp_path, source_pdf, ai_requested, ai_enabled, explicit_baseline):
    from django.core.files.uploadedfile import SimpleUploadedFile
    from conftest import TARGET_WITH_ERRORS
    from QualityReviewAgent.local_dev import LocalDevelopmentMiddleware
    from QualityReviewAgent.engine.pipeline import copilot_classifier, slm_filter

    calls = []

    async def classify(findings):
        calls.append(len(findings))
        outcomes = []
        for finding in findings:
            finding.ai_classification = "FORMATTING"
            outcomes.append(slm_filter.ClassificationOutcome("FORMATTING", "model", request_sent=True))
        return slm_filter.ClassificationReport("completed", outcomes, outcomes, metadata={"provider": "copilot"})

    monkeypatch.setenv("AI_LAYER_ENABLED", "true" if ai_enabled else "false")
    monkeypatch.setenv("AI_LAYER_PROVIDER", "copilot")
    monkeypatch.setattr(copilot_classifier, "classify_review", classify)

    monkeypatch.setattr(integration_views, "UPLOAD_ROOT", tmp_path / "QualityReviewAgent")
    factory = RequestFactory()

    def call(view_name, method, data=None, **kwargs):
        request = getattr(factory, method)(
            "/quality_review_agent/api/" + view_name.replace("_", "-"),
            data=data,
            secure=True,
            HTTP_HOST="localhost:3000",
            HTTP_ORIGIN="https://localhost:3000",
            REMOTE_ADDR="127.0.0.1",
            **kwargs,
        )
        response = LocalDevelopmentMiddleware(getattr(integration_views, view_name))(request)
        assert response.status_code == 200
        return json.loads(response.content)

    def upload():
        return call("upload_source_files", "post", {
            "files": SimpleUploadedFile(source_pdf.name, source_pdf.read_bytes(), "application/pdf"),
        })

    with override_settings(QR_LOCAL_ONLY=True, ALLOWED_HOSTS=["localhost"]):
        assert call("get_current_user", "get")["username"] == "local-reviewer"
        saved_names = upload()["saved"]
        assert len(saved_names) == 1
        assert len(call("list_source_files", "get")["files"]) == 1
        result = call("analyze_tables", "post", {
            "tables": [{"tableIndex": 0, "values": TARGET_WITH_ERRORS, "sourceLine": "Source: Table 15.8.3.1"}],
            "ai_requested": ai_requested,
            **({"baseline_file": saved_names[0]} if explicit_baseline else {}),
        }, content_type="application/json")
        assert result["success"] is True
        assert result["comparison_mode"] == ("pdf_baseline" if explicit_baseline else "source_references")
        assert result["findings"]
        assert result["ai_layer_active"] is (ai_requested and ai_enabled)
        assert bool(calls) is (ai_requested and ai_enabled)
        if calls:
            assert calls == [len(result["findings"])]
            assert result["ai_layer_details"]["provider"] == "copilot"
        call("delete_source_file", "post", {"name": saved_names[0]}, content_type="application/json")
        assert call("list_source_files", "get")["files"] == []
        assert upload()["success"] is True
        assert call("clear_source_files", "post")["removed"] == 1
        assert call("list_source_files", "get")["files"] == []


def test_cited_tfl_is_used_instead_of_first_uploaded_pdf(integration_views, monkeypatch, source_pdf):
    from conftest import TARGET_WITH_ERRORS

    unrelated = source_pdf.with_name("Table 15.0.0.pdf")
    unrelated.write_bytes(source_pdf.read_bytes())
    monkeypatch.setenv("AI_LAYER_ENABLED", "false")
    monkeypatch.setattr(integration_views, "_resolve_user_folder_session_or_cookie", lambda *args, **kwargs: source_pdf.parent)
    monkeypatch.setattr(integration_views, "_analyze_against_baseline_document", lambda *args: pytest.fail("Implicit baseline selected"))
    request = RequestFactory().post("/quality_review_agent/api/analyze-tables", {
        "tables": [{"tableIndex": 4, "values": TARGET_WITH_ERRORS, "sourceLine": "Source: Table 15.8.3.1"}],
    }, content_type="application/json")

    response = integration_views.analyze_tables(request)
    result = json.loads(response.content)

    assert response.status_code == 200
    assert result["comparison_mode"] == "source_references"
    assert result["source_map"][0]["file_name"] == source_pdf.name
    assert result["objects"][0]["table_index"] == 4
    assert all(finding["source_reference"] == "Table 15.8.3.1" for finding in result["findings"])


def test_local_copilot_status_does_not_start_runtime(integration_views, monkeypatch):
    from QualityReviewAgent.local_dev import LocalDevelopmentMiddleware
    from QualityReviewAgent.engine.pipeline import copilot_classifier

    monkeypatch.setattr(copilot_classifier, "_review_configuration", copilot_classifier.ReviewConfiguration())
    monkeypatch.setattr(copilot_classifier, "create_client", lambda *args: pytest.fail("Runtime started"))
    request = RequestFactory().get("/quality_review_agent/api/copilot-status", HTTP_HOST="localhost:3000", REMOTE_ADDR="127.0.0.1")
    with override_settings(QR_LOCAL_ONLY=True, ALLOWED_HOSTS=["localhost"]):
        response = LocalDevelopmentMiddleware(integration_views.copilot_status)(request)
    data = json.loads(response.content)
    assert response.status_code == 200 and response["Cache-Control"] == "no-store"
    assert data["available"] is False and data["authentication"] == "unverified"
    assert "env_file" not in data and "runtime_directory" not in data
    with override_settings(QR_LOCAL_ONLY=False):
        assert integration_views.copilot_status(request).status_code == 404


@pytest.mark.parametrize("choice", ["true", "false", 1, None])
def test_ai_request_requires_explicit_json_boolean(integration_views, choice):
    from QualityReviewAgent.local_dev import LocalDevelopmentMiddleware

    request = RequestFactory().post("/quality_review_agent/api/analyze-tables", {"ai_requested": choice},
                                    content_type="application/json", HTTP_HOST="localhost:3000", REMOTE_ADDR="127.0.0.1")
    with override_settings(QR_LOCAL_ONLY=True, ALLOWED_HOSTS=["localhost"]):
        response = LocalDevelopmentMiddleware(integration_views.analyze_tables)(request)
    assert response.status_code == 400


def test_uploaded_csr_review_and_source_preview(integration_views, monkeypatch, tmp_path, source_pdf):
    from django.core.files.uploadedfile import SimpleUploadedFile
    from conftest import TARGET_WITH_ERRORS, make_csr_docx

    monkeypatch.setenv("AI_LAYER_ENABLED", "false")
    monkeypatch.setattr(integration_views, "_resolve_user_folder_session_or_cookie", lambda *args, **kwargs: source_pdf.parent)
    csr = make_csr_docx(tmp_path / "accepted.docx", TARGET_WITH_ERRORS)
    request = RequestFactory().post("/quality_review_agent/api/analyze-document", {
        "document": SimpleUploadedFile(csr.name, csr.read_bytes()), "ai_requested": "false",
    })
    response = integration_views.analyze_document(request)
    result = json.loads(response.content)
    assert response.status_code == 200 and result["success"]
    assert result["document_id"] == "accepted.docx"
    assert result["review_origin"] == "uploaded_docx"
    assert result["summary"]["cells_compared"] > 0
    assert result["ai_layer_status"] == "disabled"
    assert not list(source_pdf.parent.glob("*.docx"))
    preview = integration_views.source_file(RequestFactory().get("/api/source-file", {"name": source_pdf.name}))
    try:
        assert preview.status_code == 200
        assert preview["Cache-Control"] == "no-store"
        assert preview["Content-Type"] == "application/pdf"
    finally:
        preview.close()
    assert integration_views.source_file(RequestFactory().get("/api/source-file", {"name": "../accepted.docx"})).status_code == 404


def test_browser_review_rejects_tracked_revisions(integration_views, monkeypatch, tmp_path, source_pdf):
    from docx import Document
    from docx.oxml import OxmlElement
    from django.core.files.uploadedfile import SimpleUploadedFile

    monkeypatch.setattr(integration_views, "_resolve_user_folder_session_or_cookie", lambda *args, **kwargs: source_pdf.parent)
    document = Document()
    document.add_paragraph("Synthetic change")._p.append(OxmlElement("w:ins"))
    path = tmp_path / "tracked.docx"
    document.save(path)
    response = integration_views.analyze_document(RequestFactory().post("/api/analyze-document", {
        "document": SimpleUploadedFile(path.name, path.read_bytes()),
    }))
    assert response.status_code == 400
    assert "Tracked revisions" in json.loads(response.content)["error"]


def test_source_upload_never_overwrites_existing_file(integration_views, monkeypatch, source_pdf):
    from django.core.files.uploadedfile import SimpleUploadedFile

    monkeypatch.setattr(integration_views, "_resolve_user_folder_session_or_cookie", lambda *args, **kwargs: source_pdf.parent)
    stored = source_pdf.rename(source_pdf.with_name(integration_views._safe_filename(source_pdf.name)))
    original = stored.read_bytes()
    response = integration_views.upload_source_files(RequestFactory().post("/api/upload-source-files", {
        "files": SimpleUploadedFile(source_pdf.name, b"replacement"),
    }))
    assert response.status_code == 400
    payload = json.loads(response.content)
    assert payload["error"] == "; ".join(payload["rejected"])
    assert "already uploaded" in payload["error"]
    assert stored.read_bytes() == original


def test_local_manifest_uses_selected_port(integration_views, monkeypatch):
    from QualityReviewAgent import local_dev

    monkeypatch.setattr(local_dev, "ORIGIN", "https://localhost:3002")
    response = local_dev.local_manifest(RequestFactory().get("/manifest.xml"))
    assert b"https://localhost:3002" in response.content
    assert b"https://localhost:3000" not in response.content