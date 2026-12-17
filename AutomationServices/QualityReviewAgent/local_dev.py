"""Explicit, loopback-only development host. Never use this profile in deployment."""

import argparse
from datetime import datetime, timedelta, timezone
import ipaddress
import json
import os
from pathlib import Path
import secrets
import socket
import subprocess
import sys
import threading
from types import SimpleNamespace
from urllib.parse import urlsplit
import uuid
from xml.etree import ElementTree

from django.conf import settings
from django.core.exceptions import ImproperlyConfigured
from django.http import HttpResponse, HttpResponseForbidden, HttpResponseRedirect


APP_DIR = Path(__file__).resolve().parent
LOCAL_DIR = APP_DIR / ".local"
PORT = 3000
ORIGIN = f"https://localhost:{PORT}"
LOCAL_USER = "local-reviewer"
urlpatterns = []


class LocalDevelopmentMiddleware:
    def __init__(self, get_response):
        if not getattr(settings, "QR_LOCAL_ONLY", False):
            raise ImproperlyConfigured("Local test identity requires QR_LOCAL_ONLY=True")
        self.get_response = get_response

    def __call__(self, request):
        if request.META.get("REMOTE_ADDR") not in ("127.0.0.1", "::1"):
            return HttpResponseForbidden("Local development accepts loopback clients only.")
        if request.get_host() not in (f"localhost:{PORT}", f"127.0.0.1:{PORT}"):
            return HttpResponseForbidden("Unexpected local development host.")
        if request.path.startswith("/quality_review_agent/api/"):
            origin = request.META.get("HTTP_ORIGIN", "")
            if origin not in ("", ORIGIN, f"https://127.0.0.1:{PORT}") or (
                request.META.get("HTTP_SEC_FETCH_SITE") == "cross-site"
            ):
                return HttpResponseForbidden("Cross-site access to the local API is disabled.")

        request.session = {"userid": LOCAL_USER}
        request.user = SimpleNamespace(
            username=LOCAL_USER,
            email=f"{LOCAL_USER}@example.invalid",
            is_authenticated=True,
        )
        response = self.get_response(request)
        response["X-QualityReview-Mode"] = "local-development"
        response["Cache-Control"] = "no-store"
        return response


def local_manifest(request):
    root = ElementTree.parse(APP_DIR / "office_manifests" / "manifest_local.xml").getroot()

    def local_url(value):
        parsed = urlsplit(value)
        if parsed.scheme == "https" and parsed.hostname == "localhost":
            return parsed._replace(netloc=urlsplit(ORIGIN).netloc).geturl()
        return value

    for element in root.iter():
        if element.text:
            element.text = local_url(element.text)
        for name, value in element.attrib.items():
            element.set(name, local_url(value))
    return HttpResponse(ElementTree.tostring(root, encoding="utf-8", xml_declaration=True), content_type="application/xml")


def local_home(request):
    return HttpResponseRedirect("/quality_review_agent/")


def create_application(copilot_configuration=None, review_root=None, ai_primary=False):
    from django.core.asgi import get_asgi_application
    from django.urls import include, path

    if settings.configured:
        raise RuntimeError("Run local_dev.py in its own process, not inside the production host.")
    sys.path.insert(0, str(APP_DIR.parent))
    from QualityReviewAgent.engine.pipeline.copilot_classifier import ReviewConfiguration, configure_review

    copilot_configuration = copilot_configuration or ReviewConfiguration()
    configure_review(copilot_configuration)
    os.environ["AI_LAYER_ENABLED"] = "true" if copilot_configuration.enabled else "false"
    os.environ["AI_LAYER_PROVIDER"] = "copilot"
    storage = LOCAL_DIR / "uploads"
    storage.mkdir(parents=True, exist_ok=True)
    review_root = Path(review_root or LOCAL_DIR / "reviews").resolve()
    review_root.mkdir(parents=True, exist_ok=True)
    settings.configure(
        SECRET_KEY=secrets.token_urlsafe(48),
        DEBUG=False,
        QR_LOCAL_ONLY=True,
        QR_REVIEW_ROOT=str(review_root),
        QR_AI_PRIMARY=ai_primary,
        DATABASES={"default": {"ENGINE": "django.db.backends.sqlite3", "NAME": str(review_root / "reviews.sqlite3"),
                       "OPTIONS": {"timeout": 10, "transaction_mode": "IMMEDIATE"}}},
        DATA_UPLOAD_MAX_MEMORY_SIZE=40 * 1024 * 1024,
        CSRF_COOKIE_SECURE=True,
        CSRF_COOKIE_SAMESITE="None",
        CSRF_COOKIE_HTTPONLY=True,
        CSRF_TRUSTED_ORIGINS=[ORIGIN, f"https://127.0.0.1:{PORT}"],
        ALLOWED_HOSTS=["localhost", "127.0.0.1"],
        BASE_DIR=APP_DIR.parent,
        EXTERNAL_STORAGE=str(storage),
        SSO_URL="",
        ROOT_URLCONF=__name__,
        INSTALLED_APPS=["QualityReviewAgent"],
        MIDDLEWARE=[
            f"{__name__}.LocalDevelopmentMiddleware",
            "AutomationServices.addin_middleware.OfficeAddinCorsMiddleware",
        ],
        USE_TZ=True,
        DEFAULT_AUTO_FIELD="django.db.models.BigAutoField",
        LOGGING={"version": 1, "disable_existing_loggers": False,
             "handlers": {"review_console": {"class": "logging.StreamHandler"}},
             "loggers": {"QualityReviewAgent.review_views": {"handlers": ["review_console"], "level": "INFO", "propagate": False}}},
    )
    urlpatterns.extend([
        path("", local_home),
        path("tools", local_home),
        path("quality_review_agent/manifest.xml", local_manifest),
        path("quality_review_agent/manifest_local.xml", local_manifest),
        path("quality_review_agent/", include("QualityReviewAgent.urls")),
    ])
    return get_asgi_application()


def run_review_worker(configuration, token, once=False):
    from QualityReviewAgent.engine.pipeline.review_jobs import ReviewStore, ReviewWorker

    store = ReviewStore()
    worker = ReviewWorker(store, configuration, token=token)
    if not worker.claim():
        print("A local review worker already owns this store.", flush=True)
        return
    idle = threading.Event()
    try:
        while not store.query(store.models.ReviewWorkerLease).filter(name="local", token=token, stop_requested=True).exists():
            processed = worker.run_next()
            if once:
                break
            if not processed:
                idle.wait(0.5)
    except Exception as error:
        origin = error.__traceback__
        while origin.tb_next is not None:
            origin = origin.tb_next
        print(
            f"Local review worker failure: type={type(error).__name__} "
            f"location={Path(origin.tb_frame.f_code.co_filename).name}:{origin.tb_lineno}",
            flush=True,
        )
        try:
            worker.record_failure()
        except Exception:
            pass
        raise RuntimeError("The local review worker stopped. Inspect the review state before restarting; unknown AI requests are never replayed automatically.") from None
    finally:
        worker.release()


def prepare_certificate():
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import rsa
    from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

    cert_dir = LOCAL_DIR / "certs"
    cert_path = cert_dir / "localhost-cert.pem"
    key_path = cert_dir / "localhost-key.pem"
    if cert_path.exists() and key_path.exists():
        certificate = x509.load_pem_x509_certificate(cert_path.read_bytes())
        if certificate.not_valid_after_utc <= datetime.now(timezone.utc):
            raise RuntimeError("Local certificate expired. Remove the old certificate and regenerate it.")
        return cert_path, key_path
    if cert_path.exists() or key_path.exists():
        raise RuntimeError("Incomplete certificate pair. Restore it or remove both files and regenerate.")

    cert_dir.mkdir(parents=True, exist_ok=True)
    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    subject = x509.Name([
        x509.NameAttribute(NameOID.COMMON_NAME, "Quality Review localhost development"),
    ])
    now = datetime.now(timezone.utc)
    certificate = (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(subject)
        .public_key(private_key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(minutes=1))
        .not_valid_after(now + timedelta(days=30))
        .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
        .add_extension(x509.SubjectAlternativeName([
            x509.DNSName("localhost"),
            x509.IPAddress(ipaddress.ip_address("127.0.0.1")),
        ]), critical=False)
        .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
        .add_extension(x509.KeyUsage(
            digital_signature=True,
            content_commitment=False,
            key_encipherment=True,
            data_encipherment=False,
            key_agreement=False,
            key_cert_sign=False,
            crl_sign=False,
            encipher_only=False,
            decipher_only=False,
        ), critical=True)
        .sign(private_key, hashes.SHA256())
    )
    with key_path.open("xb") as key_file:
        key_file.write(private_key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        ))
    os.chmod(key_path, 0o600)
    cert_path.write_bytes(certificate.public_bytes(serialization.Encoding.PEM))
    return cert_path, key_path


def main():
    global PORT, ORIGIN
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true", help="Check the isolated Django configuration")
    mode.add_argument("--prepare", action="store_true", help="Generate the local certificate without trusting it")
    mode.add_argument("--check-ai", action="store_true", help="Print local AI readiness without network access")
    mode.add_argument("--review-migrate", action="store_true", help="Initialize or migrate the local review database")
    mode.add_argument("--review-worker", action="store_true", help="Run the single local review worker")
    mode.add_argument("--review-increase-budget-to", metavar="CREDITS", help="Explicitly increase the existing total allowance (maximum 10000); never starts or resumes reviews")
    parser.add_argument("--expected-review-budget", metavar="CREDITS", help="Previously verified total allowance required for an explicit increase")
    parser.add_argument("--review-worker-once", action="store_true", help="Process at most one work item with --review-worker")
    parser.add_argument("--worker-id", default="", help=argparse.SUPPRESS)
    parser.add_argument("--enable-ai-review", action="store_true", help="Enable the AI-primary Word review pilot")
    parser.add_argument("--review-budget-credits", type=float, help="Initialize the explicitly approved pilot allowance (maximum 1000 credits); never resets an existing allowance")
    parser.add_argument("--port", type=int, default=3003, help="Loopback HTTPS port (default: 3003)")
    parser.add_argument("--copilot-env-file", type=Path, help="Explicit fresh credential file inside the local application directory")
    parser.add_argument("--enable-copilot", action="store_true", help="Opt the local server into Copilot classification")
    parser.add_argument("--copilot-model", default="", help="Exact, policy-approved model ID")
    parser.add_argument("--copilot-max-ai-credits", type=float, help="SDK soft credit threshold: per call in AI-primary mode; per review in legacy mode (minimum 30 per session)")
    parser.add_argument("--copilot-max-findings", type=int, default=10, help="Legacy classifier finding limit (1-10); ignored by AI-primary review")
    parser.add_argument("--confirm-copilot-policy", action="store_true")
    parser.add_argument("--confirm-token-rotated", action="store_true", help="Confirm the exposed credential was replaced")
    args = parser.parse_args()
    if (args.review_increase_budget_to is None) != (args.expected_review_budget is None):
        parser.error("--review-increase-budget-to and --expected-review-budget must be supplied together")
    if args.review_increase_budget_to is not None and args.review_budget_credits is not None:
        parser.error("Do not combine allowance initialization with an explicit increase")
    if args.review_worker_once and not args.review_worker:
        parser.error("--review-worker-once requires --review-worker")
    if not 1024 <= args.port <= 65535:
        parser.error("Choose a port between 1024 and 65535")
    PORT = args.port
    ORIGIN = f"https://localhost:{PORT}"
    env_file = (args.copilot_env_file or LOCAL_DIR / "copilot.env").resolve()
    if not env_file.is_relative_to(APP_DIR.resolve()):
        parser.error("Keep the credential file inside the nonsynced local application directory")

    sys.path.insert(0, str(APP_DIR.parent))
    from QualityReviewAgent.engine.pipeline.copilot_classifier import ReviewConfiguration, configure_review, review_status

    try:
        configuration = ReviewConfiguration(
            enabled=args.enable_copilot or args.enable_ai_review, model=args.copilot_model,
            max_ai_credits=args.copilot_max_ai_credits, max_findings=1 if args.enable_ai_review else args.copilot_max_findings,
            policy_approved=args.confirm_copilot_policy, token_rotation_confirmed=args.confirm_token_rotated,
            env_file=env_file, runtime_directory=LOCAL_DIR / "copilot-runtime",
            primary_only=args.enable_ai_review,
        )
    except ValueError as error:
        parser.error(str(error))
    if args.review_increase_budget_to is not None:
        from QualityReviewAgent.engine.pipeline.review_jobs import ReviewStore

        create_application(configuration, ai_primary=args.enable_ai_review)
        store = ReviewStore()
        try:
            store.increase_budget(args.review_increase_budget_to, expected_allowance=args.expected_review_budget)
        except ValueError as error:
            parser.error(str(error))
        print(json.dumps(store.budget_status(), indent=2))
        return
    if args.check_ai:
        configure_review(configuration)
        print(json.dumps(review_status(primary=args.enable_ai_review), indent=2))
        return

    if args.check:
        from django.core.management import call_command

        create_application(configuration, ai_primary=args.enable_ai_review)
        call_command("check")
        return

    if args.review_migrate or args.review_worker:
        from django.core.management import call_command
        from QualityReviewAgent.engine.pipeline.review_jobs import ReviewStore

        create_application(configuration, ai_primary=args.enable_ai_review)
        if args.review_migrate:
            call_command("migrate", interactive=False)
            if args.review_budget_credits is not None:
                ReviewStore().initialize_budget(args.review_budget_credits)
            return
        if not args.enable_ai_review:
            parser.error("The review worker requires --enable-ai-review")
        run_review_worker(configuration, args.worker_id or uuid.uuid4().hex, once=args.review_worker_once)
        return

    if args.prepare:
        cert_path, _key_path = prepare_certificate()
        print(f"Public certificate to trust for your current Windows user: {cert_path}")
        print("Trust is not changed automatically. Do not share the private key.")
        return

    listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            listener.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        listener.bind(("127.0.0.1", PORT))
        listener.listen(socket.SOMAXCONN)
    except OSError:
        listener.close()
        parser.error(f"Cannot listen on localhost:{PORT}. Another service may already be running. "
                     f"Check {ORIGIN}/quality_review_agent/ before starting another instance. "
                     "No review worker was started.")

    import uvicorn

    worker_process = None
    worker_id = uuid.uuid4().hex
    try:
        cert_path, key_path = prepare_certificate()
        application = create_application(configuration, ai_primary=args.enable_ai_review)
        if args.enable_ai_review:
            from QualityReviewAgent.engine.pipeline.review_jobs import ReviewStore

            store = ReviewStore()
            try:
                store.query(store.models.ReviewJob).exists()
                if args.review_budget_credits is not None:
                    store.initialize_budget(args.review_budget_credits)
            except Exception as error:
                raise RuntimeError("Initialize the review store with --review-migrate before starting the pilot; verify its allowance.") from error
            worker_args = [sys.executable, str(Path(__file__)), "--review-worker", "--worker-id", worker_id,
                           "--enable-ai-review", "--port", str(PORT), "--copilot-model", args.copilot_model,
                           "--copilot-env-file", str(env_file)]
            if args.copilot_max_ai_credits is not None:
                worker_args.extend(["--copilot-max-ai-credits", str(args.copilot_max_ai_credits)])
            if args.confirm_copilot_policy:
                worker_args.append("--confirm-copilot-policy")
            if args.confirm_token_rotated:
                worker_args.append("--confirm-token-rotated")
            worker_process = subprocess.Popen(worker_args)
            settings.QR_REVIEW_WORKER_PROCESS = worker_process
        print(f"LOCAL DEVELOPMENT ONLY: {ORIGIN}/quality_review_agent/", flush=True)
        print(f"Test identity: {LOCAL_USER}; Copilot server opt-in: {configuration.enabled}; per-review opt-in required", flush=True)
        server = uvicorn.Server(uvicorn.Config(
            application,
            host="127.0.0.1",
            port=PORT,
            ssl_certfile=str(cert_path),
            ssl_keyfile=str(key_path),
            proxy_headers=False,
            lifespan="off",
            timeout_graceful_shutdown=15,
        ))
        server.run(sockets=[listener])
    finally:
        listener.close()
        if worker_process is not None:
            store.query(store.models.ReviewWorkerLease).filter(name="local", token=worker_id).update(stop_requested=True)
            try:
                worker_process.wait(timeout=50)
            except subprocess.TimeoutExpired:
                worker_process.terminate()
                worker_process.wait(timeout=10)


if __name__ == "__main__":
    main()