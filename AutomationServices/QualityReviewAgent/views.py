"""Django views for the CSR Quality Review Word add-in.

Mirrors the FD_Draft_Creation add-in layout: the task pane and its assets are
served from this app, identity comes from the AutomationServices Django session
(with an encrypted fallback cookie for Word Desktop / Word Online), and the
analysis endpoint drives the deterministic engine in ``QualityReviewAgent.engine``.
"""

import hashlib
import json
import logging
import mimetypes
import os
import re
import tempfile
import zipfile
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutureTimeout
from pathlib import Path
from typing import Any, Dict, List, Optional

import msal
import requests

from django.conf import settings
from django.core.cache import cache
from django.http import FileResponse, HttpResponse, HttpResponseRedirect, JsonResponse
from django.views.decorators.clickjacking import xframe_options_exempt
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_GET, require_POST

try:
    # Present in the production host project. For local runs, this model may not exist.
    from AutomationServices.models import Users  # type: ignore
except Exception:  # pragma: no cover
    Users = None  # type: ignore

from .cookie_crypto import decrypt_username, encrypt_username

logger = logging.getLogger(__name__)

BASE_DIR = Path(__file__).resolve().parent

# Per-user source-TFL folders live on the AutomationServices shared CIFS share
# mounted as settings.EXTERNAL_STORAGE (/storage/Dev, /storage/Tst, /storage/Prd),
# matching Orca, Maui, Indus, BlueFrog, Odobenus and FD_Draft_Creation.
UPLOAD_ROOT = Path(settings.EXTERNAL_STORAGE) / "QualityReviewAgent"
ALLOWED_EXTENSIONS = {".pdf", ".rtf", ".docx"}

# Identity hint cookie: always a Fernet-encrypted token, HttpOnly, set by the
# server on the response to /api/get-current-user for both Word Desktop and
# Word Online. Folder layout uses a host suffix so the two flows never collide:
#   <UPLOAD_ROOT>/<user>_desktop/   <- Word Desktop
#   <UPLOAD_ROOT>/<user>_online/    <- Word Online
QR_COOKIE_USERNAME = "qr_review_u"
QR_HOST_COOKIE = "qr_review_host"
QR_HOST_HEADER = "HTTP_X_QR_HOST"
QR_COOKIE_MAX_AGE = 8 * 60 * 60  # 8h
QR_VALID_HOSTS = ("desktop", "online")

MAX_SOURCE_FILE_SIZE_BYTES = 40 * 1024 * 1024
MAX_SOURCE_FILES_PER_USER = 400
MAX_ANALYZE_TABLES = 200


# ---------------------------------------------------------------------------
# Identity
# ---------------------------------------------------------------------------

def _qr_cookie_fingerprint(request) -> str:
    ua = (request.META.get("HTTP_USER_AGENT") or "").strip().lower()
    lang = (request.META.get("HTTP_ACCEPT_LANGUAGE") or "").strip().lower()
    return hashlib.sha256(("%s|%s" % (ua, lang)).encode("utf-8")).hexdigest()


def _login_hint(request) -> str:
    try:
        scheme = "https" if request.is_secure() else "http"
        return "Open %s://%s/tools in your browser and log in" % (scheme, request.get_host())
    except Exception:
        return "Log in to AutomationServices via /tools first"


def _qr_identity_cache_key(user_id: Any) -> str:
    return "qr_identity_v1:%s" % user_id


def _qr_graph_fetch_mail_nickname(user_id: str) -> Optional[str]:
    """MSAL + Graph lookup of mailNickname (or UPN prefix).

    Runs in a worker thread with a deadline in _get_session_identity because an
    unbounded Graph call can outlast the add-in's polling window.
    """
    try:
        with open("/www/AutomationServices/Wallaby/config.json") as f:
            wallaby_config = json.load(f)
        authority = "%s/%s" % (wallaby_config["WALLABY_AUTHORITY"], wallaby_config["WALLABY_TENET_ID"])
        graph_app = msal.ConfidentialClientApplication(
            wallaby_config["WALLABY_CLIENT_ID"],
            authority=authority,
            client_credential=wallaby_config["WALLABY_GRAPH_REST_API_SECRET"],
        )
        token_result = graph_app.acquire_token_for_client(scopes=wallaby_config["WALLABY_SCOPE"])
        if "access_token" not in token_result:
            return None
        endpoint = (
            "https://graph.microsoft.com/v1.0/users?$filter=employeeId eq '"
            + str(user_id).replace("'", "''")
            + "'&$select=mail,userPrincipalName,mailNickname,displayName,employeeId"
        )
        graph_call = requests.get(
            endpoint,
            headers={
                "Authorization": "Bearer " + token_result["access_token"],
                "Content-Type": "application/json",
            },
            timeout=(2, 4),
        )
        if graph_call.status_code != 200:
            return None
        values = (graph_call.json() or {}).get("value") or []
        if not values:
            return None
        user_data = values[0]
        if user_data.get("mailNickname"):
            return str(user_data["mailNickname"])
        email_g = user_data.get("userPrincipalName") or user_data.get("mail")
        if email_g and "@" in str(email_g):
            return str(email_g).split("@")[0]
        return None
    except Exception:
        logger.exception("Quality Review: Graph API lookup failed")
        return None


def _username_from_email(email: str, fallback: str) -> str:
    if not email or "@" not in email:
        return fallback
    email_local = email.split("@")[0]
    if "." not in email_local:
        return email_local
    parts = email_local.split(".")
    if len(parts) >= 2:
        return parts[0][0] + "".join(parts[1:])
    return email_local


def _get_session_identity(request) -> Optional[Dict[str, Any]]:
    """Resolve the authenticated user from the Django session, request.user,
    REMOTE_USER and the Users model. Returns None when there is no identity."""
    user_id = None
    if "userid" in request.session:
        user_id = request.session["userid"]
    elif getattr(request.user, "is_authenticated", False):
        user_id = request.user.username
    elif "REMOTE_USER" in request.META:
        user_id = request.META["REMOTE_USER"]
        if "\\" in user_id:
            user_id = user_id.split("\\")[-1]

    if not user_id:
        return None

    method = "session" if "userid" in request.session else "auth"
    cache_key = _qr_identity_cache_key(user_id)
    hit = cache.get(cache_key)
    if isinstance(hit, dict) and "username" in hit:
        return {
            "user_id": user_id,
            "username": hit.get("username") or user_id,
            "email": hit.get("email"),
            "method": method,
        }

    username = user_id
    email = None
    try:
        if getattr(request.user, "is_authenticated", False) and request.user.email:
            email = request.user.email
            username = _username_from_email(email, user_id)
        else:
            try:
                if Users is not None:
                    user_obj = Users.objects.get(UserID=user_id)
                    if user_obj.Email and "@" in user_obj.Email:
                        email = user_obj.Email
                        username = _username_from_email(email, user_id)
                    elif user_obj.Name_of_the_Person:
                        username = user_obj.Name_of_the_Person.lower().replace(" ", "")
            except Exception:
                # Users model missing or lookup failed; continue with other strategies.
                pass

            # Graph + MSAL alone can exceed the HTTP timeout; cap the chain so
            # the add-in's polling loop still gets an answer.
            if not email:
                executor = ThreadPoolExecutor(max_workers=1)
                future = executor.submit(_qr_graph_fetch_mail_nickname, str(user_id))
                try:
                    graph_nick = future.result(timeout=3.5)
                    if graph_nick:
                        username = graph_nick
                except FutureTimeout:
                    logger.warning("Quality Review: Graph resolution timed out for user_id=%s", user_id)
                finally:
                    executor.shutdown(wait=False)
    except Exception:
        logger.exception("Quality Review: user lookup error")
        username = user_id

    try:
        cache.set(cache_key, {"username": username, "email": email}, timeout=86400)
    except Exception:
        pass
    return {"user_id": user_id, "username": username, "email": email, "method": method}


def _auth_error_json(request, status_code: int = 401):
    return JsonResponse(
        {
            "success": False,
            "authenticated": False,
            "username": "unknown",
            "error": "User not authenticated - please sign in to AutomationServices",
            "hint": _login_hint(request),
        },
        status=status_code,
    )


# ---------------------------------------------------------------------------
# Per-user folders
# ---------------------------------------------------------------------------

def _safe_slug(value: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9._-]", "_", str(value or "").strip()).strip("._-")
    return cleaned[:200] if cleaned else "unknown_user"


def _prepare_user_subfolder(folder: Path) -> Path:
    UPLOAD_ROOT.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(str(UPLOAD_ROOT), 0o755)
    except OSError:
        pass
    folder.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(str(folder), 0o755)
    except OSError:
        pass
    return folder


def _resolve_host_kind(request) -> str:
    """Return 'desktop' or 'online'.

    Priority: X-QR-Host header > ?host= query > qr_review_host cookie >
    implicit detection from a valid encrypted cookie > 'desktop'.
    """
    for candidate in (
        (request.META.get(QR_HOST_HEADER) or "").strip().lower(),
        (request.GET.get("host") or "").strip().lower(),
        (request.COOKIES.get(QR_HOST_COOKIE) or "").strip().lower(),
    ):
        if candidate in QR_VALID_HOSTS:
            return candidate
    raw = (request.COOKIES.get(QR_COOKIE_USERNAME) or "").strip()
    if raw and decrypt_username(raw, fingerprint=_qr_cookie_fingerprint(request), max_age=QR_COOKIE_MAX_AGE):
        return "desktop"
    return "online" if raw else "desktop"


def _folder_for(username: str, host_kind: str) -> Path:
    if host_kind not in QR_VALID_HOSTS:
        host_kind = "desktop"
    return UPLOAD_ROOT / ("%s_%s" % (_safe_slug(str(username)), host_kind))


def _read_qr_cookie_username(request) -> Optional[str]:
    """Plaintext username carried by the encrypted ``qr_review_u`` cookie.

    Plain (unencrypted) values are rejected so a forged cookie cannot spoof an
    identity and read another user's folder.
    """
    raw = (request.COOKIES.get(QR_COOKIE_USERNAME) or "").strip()
    if not raw or raw.lower() == "unknown":
        return None
    return decrypt_username(raw, fingerprint=_qr_cookie_fingerprint(request), max_age=QR_COOKIE_MAX_AGE)


def _set_qr_encrypted_cookie(request, response, username: str) -> None:
    """Stamp the encrypted, HttpOnly ``qr_review_u`` cookie on a response."""
    secure = request.is_secure()
    if not secure:
        # Behind nginx/uWSGI Django may not see the connection as HTTPS even
        # though the edge terminated TLS.
        forwarded_proto = (request.META.get("HTTP_X_FORWARDED_PROTO") or "").lower()
        forwarded_ssl = (request.META.get("HTTP_X_FORWARDED_SSL") or "").lower()
        if forwarded_proto != "https" and forwarded_ssl != "on":
            logger.warning("Quality Review: skip qr_review_u set_cookie on non-HTTPS request")
            return
    try:
        token = encrypt_username(str(username or ""), fingerprint=_qr_cookie_fingerprint(request))
    except Exception:
        logger.exception("Quality Review: failed to encrypt qr_review_u cookie value")
        return
    response.set_cookie(
        QR_COOKIE_USERNAME,
        token,
        max_age=QR_COOKIE_MAX_AGE,
        path="/",
        httponly=True,
        secure=True,
        samesite="None",
    )


def _resolve_user_folder(request) -> Optional[Path]:
    ident = _get_session_identity(request)
    if not ident:
        return None
    folder_key = ident.get("username") or ident.get("user_id")
    return _prepare_user_subfolder(_folder_for(str(folder_key), _resolve_host_kind(request)))


def _resolve_user_folder_from_cookie(request, ensure_folder: bool = False) -> Optional[Path]:
    username = _read_qr_cookie_username(request)
    if not username:
        return None
    folder = _folder_for(username, _resolve_host_kind(request))
    return _prepare_user_subfolder(folder) if ensure_folder else folder


def _resolve_user_folder_session_or_cookie(request, ensure_cookie_folder: bool = False) -> Optional[Path]:
    """Prefer the Django session; fall back to the encrypted+signed cookie for
    Word Web third-party-cookie blocks and pre-session Desktop calls."""
    session_folder = _resolve_user_folder(request)
    if session_folder is not None:
        return session_folder
    return _resolve_user_folder_from_cookie(request, ensure_folder=ensure_cookie_folder)


# ---------------------------------------------------------------------------
# Files
# ---------------------------------------------------------------------------

def _serve_file_response(file_path: Path, content_type: str = None) -> FileResponse:
    if not file_path.exists() or not file_path.is_file():
        raise FileNotFoundError("File not found: %s" % file_path)
    guessed, _ = mimetypes.guess_type(str(file_path))
    return FileResponse(open(str(file_path), "rb"), content_type=content_type or guessed or "application/octet-stream")


def _safe_filename(name: str) -> str:
    just_name = Path(name or "").name
    suffix = Path(just_name).suffix.lower()
    if suffix not in ALLOWED_EXTENSIONS:
        return ""
    stem = _safe_slug(Path(just_name).stem)[:200] or "uploaded"
    return "%s%s" % (stem, suffix)


def _path_is_under_root(path: Path, root: Path) -> bool:
    try:
        path.resolve().relative_to(root.resolve())
        return True
    except (ValueError, OSError):
        return False


def _list_source_files(user_folder: Path) -> List[Dict[str, Any]]:
    if not user_folder.exists():
        return []
    entries = [
        p for p in user_folder.iterdir()
        if p.is_file() and p.suffix.lower() in ALLOWED_EXTENSIONS and not p.name.startswith("~$")
    ]
    entries.sort(key=lambda p: p.name.lower())
    out = []
    for p in entries:
        try:
            size = p.stat().st_size
        except OSError:
            size = 0
        out.append({"name": p.name, "size": size})
    return out


def _resolve_target_file(user_folder: Path, raw_name: str) -> Optional[Path]:
    """Map a client-supplied file name onto a real file inside user_folder.

    Upload and list return on-disk names, but a round-trip through
    _safe_filename can diverge (case on Linux, slug/length edges), so try
    exact, sanitised, then case-insensitive before giving up.
    """
    if not user_folder.is_dir():
        return None
    try:
        user_root = user_folder.resolve()
    except OSError:
        return None

    def inside(candidate: Path) -> Optional[Path]:
        try:
            resolved = candidate.resolve()
        except OSError:
            return None
        if resolved == user_root or not _path_is_under_root(resolved, user_root):
            return None
        if not resolved.is_file() or resolved.suffix.lower() not in ALLOWED_EXTENSIONS:
            return None
        return resolved

    raw_base = Path(str(raw_name or "")).name
    if raw_base:
        exact = inside(user_folder / raw_base)
        if exact:
            return exact

    safe_name = _safe_filename(raw_name)
    if safe_name:
        sanitised = inside(user_folder / safe_name)
        if sanitised:
            return sanitised

    if not raw_base:
        return None
    wanted = raw_base.lower()
    try:
        for candidate in user_folder.iterdir():
            if candidate.name.lower() == wanted:
                resolved = inside(candidate)
                if resolved:
                    return resolved
    except OSError:
        return None
    return None


# ---------------------------------------------------------------------------
# Static / meta endpoints
# ---------------------------------------------------------------------------

@require_GET
def favicon(request):
    return HttpResponse(status=204, content_type="image/x-icon")


@require_GET
@xframe_options_exempt
def index(request):
    return _serve_file_response(BASE_DIR / "frontend" / "QR_form.html", content_type="text/html")


@require_GET
@xframe_options_exempt
def manifest(request):
    return _serve_file_response(BASE_DIR / "office_manifests" / "manifest.xml", content_type="application/xml")


@require_GET
def health(request):
    checks = {
        "manifest_file": (BASE_DIR / "office_manifests" / "manifest.xml").exists(),
        "main_page": (BASE_DIR / "frontend" / "QR_form.html").exists(),
        "upload_root": UPLOAD_ROOT.exists() or UPLOAD_ROOT.parent.exists(),
        "engine": _engine_available(),
    }
    return JsonResponse({"status": "healthy" if all(checks.values()) else "degraded", "checks": checks})


@require_GET
@xframe_options_exempt
def serve_static(request, path: str):
    if ".." in path:
        return HttpResponse("Invalid path", status=400, content_type="text/plain")
    path = path.lstrip("/")
    if path.startswith("quality_review_agent/"):
        path = path[len("quality_review_agent/"):]
    file_path = (BASE_DIR / path).resolve()
    if not _path_is_under_root(file_path, BASE_DIR):
        return HttpResponse("Invalid path", status=400, content_type="text/plain")
    # Only the browser-facing folders are public; engine code and docs are not.
    if file_path.parts[len(BASE_DIR.resolve().parts):][:1] not in (("frontend",), ("assets",), ("office_manifests",)):
        return HttpResponse("Not found", status=404, content_type="text/plain")
    if not file_path.exists() or not file_path.is_file():
        return HttpResponse("File not found", status=404, content_type="text/plain")
    try:
        return _serve_file_response(file_path)
    except OSError as exc:
        logger.exception("Quality Review: failed to serve %s", file_path)
        return HttpResponse("Cannot read file: %s" % exc, status=500, content_type="text/plain")


# ---------------------------------------------------------------------------
# Auth endpoints
# ---------------------------------------------------------------------------

@require_GET
def get_current_user(request):
    host_kind = _resolve_host_kind(request)
    ident = _get_session_identity(request)
    if ident:
        user_folder = _resolve_user_folder(request)
        if not user_folder:
            return JsonResponse(
                {
                    "success": False,
                    "username": "unknown",
                    "error": "Could not resolve user folder",
                    "hint": _login_hint(request),
                }
            )
        response = JsonResponse(
            {
                "success": True,
                "username": ident["username"],
                "email": ident.get("email"),
                "user_id": ident["user_id"],
                "method": ident["method"],
                "host_kind": host_kind,
                "folder": user_folder.name,
            }
        )
        # The popup that triggers this endpoint runs in a first-party browser
        # context for our origin, so this Set-Cookie lands in the jar the task
        # pane reads from on subsequent XHRs. Encrypting on both hosts keeps
        # the username off the document.cookie surface entirely.
        _set_qr_encrypted_cookie(request, response, ident["username"])
        return response

    username = _read_qr_cookie_username(request)
    if username:
        folder = _prepare_user_subfolder(_folder_for(username, host_kind))
        return JsonResponse(
            {
                "success": True,
                "username": username,
                "email": None,
                "user_id": folder.name,
                "method": "qr_cookie",
                "host_kind": host_kind,
                "folder": folder.name,
            }
        )

    return JsonResponse(
        {
            "success": False,
            "username": "unknown",
            "host_kind": host_kind,
            "error": "User not authenticated - please log in to AutomationServices first",
            "hint": _login_hint(request),
        }
    )


@require_GET
@xframe_options_exempt
def sso_popup(request):
    """Sign-in popup target for the add-in.

    If the browser already has an AutomationServices session it reports the
    username back to the task pane and closes; otherwise it hands off to the
    SAML flow via /tools.
    """
    return _serve_file_response(BASE_DIR / "frontend" / "sso_popup.html", content_type="text/html")


@require_GET
@xframe_options_exempt
def sso_return_bridge(request):
    """Post-login landing page for the popup.

    Behaves like /tools for kicking off SAML when there is no session, but once
    a session exists it always serves the username bridge script. /tools itself
    often never runs its BroadcastChannel snippet after SAML because the ACS
    lands elsewhere and the query string is lost.
    """
    sso_url = getattr(settings, "SSO_URL", "") or ""
    if "userid" not in request.session and len(sso_url) > 2:
        return HttpResponseRedirect(sso_url)
    return _serve_file_response(BASE_DIR / "frontend" / "sso_return.html", content_type="text/html")


# ---------------------------------------------------------------------------
# Source file endpoints
# ---------------------------------------------------------------------------

@csrf_exempt
@require_POST
def upload_source_files(request):
    user_folder = _resolve_user_folder_session_or_cookie(request, ensure_cookie_folder=True)
    if not user_folder:
        return _auth_error_json(request, 401)

    uploaded = request.FILES.getlist("files")
    if not uploaded:
        return JsonResponse({"success": False, "error": "No files uploaded"}, status=400)

    existing_count = len(_list_source_files(user_folder))
    saved, rejected = [], []
    for upload in uploaded:
        safe_name = _safe_filename(upload.name)
        if not safe_name:
            rejected.append("%s: unsupported type (allowed: %s)" % (
                upload.name, ", ".join(sorted(ALLOWED_EXTENSIONS))))
            continue
        if upload.size > MAX_SOURCE_FILE_SIZE_BYTES:
            rejected.append("%s: exceeds %dMB limit" % (
                upload.name, MAX_SOURCE_FILE_SIZE_BYTES // (1024 * 1024)))
            continue
        if existing_count + len(saved) >= MAX_SOURCE_FILES_PER_USER:
            rejected.append("%s: folder limit of %d files reached" % (upload.name, MAX_SOURCE_FILES_PER_USER))
            continue
        target = user_folder / safe_name
        if target.exists():
            rejected.append("%s: already uploaded; remove it before replacing it" % upload.name)
            continue
        try:
            with open(str(target), "wb") as handle:
                for chunk in upload.chunks():
                    handle.write(chunk)
        except OSError:
            logger.exception("Quality Review: failed to store upload %s", target)
            rejected.append("%s: could not be saved" % upload.name)
            continue
        try:
            os.chmod(str(target), 0o644)
        except OSError:
            # The CIFS share does not always allow chmod; the write itself is what matters.
            pass
        saved.append(safe_name)

    payload = {
        "success": bool(saved),
        "saved": saved,
        "rejected": rejected,
        "files": _list_source_files(user_folder),
    }
    if not saved:
        payload["error"] = "; ".join(rejected)
    return JsonResponse(payload, status=200 if saved else 400)


@require_GET
def list_source_files(request):
    user_folder = _resolve_user_folder_session_or_cookie(request)
    if not user_folder:
        return _auth_error_json(request, 401)
    return JsonResponse({"success": True, "files": _list_source_files(user_folder)})


@require_GET
def source_file(request):
    user_folder = _resolve_user_folder_session_or_cookie(request)
    if not user_folder:
        return _auth_error_json(request, 401)
    target = _resolve_target_file(user_folder, request.GET.get("name"))
    if target is None:
        return JsonResponse({"success": False, "error": "Source file not found"}, status=404)
    response = FileResponse(target.open("rb"), filename=target.name, as_attachment=target.suffix.lower() != ".pdf")
    response["Cache-Control"] = "no-store"
    response["X-Content-Type-Options"] = "nosniff"
    return response


@csrf_exempt
@require_POST
def delete_source_file(request):
    user_folder = _resolve_user_folder_session_or_cookie(request)
    if not user_folder:
        return _auth_error_json(request, 401)
    try:
        payload = json.loads((request.body or b"{}").decode("utf-8"))
    except ValueError:
        return JsonResponse({"success": False, "error": "Invalid JSON body"}, status=400)

    target = _resolve_target_file(user_folder, payload.get("name"))
    if target is None:
        return JsonResponse({"success": False, "error": "File not found"}, status=404)
    try:
        target.unlink()
    except OSError:
        logger.exception("Quality Review: failed to delete %s", target)
        return JsonResponse({"success": False, "error": "Could not delete file"}, status=500)
    return JsonResponse({"success": True, "files": _list_source_files(user_folder)})


@csrf_exempt
@require_POST
def clear_source_files(request):
    user_folder = _resolve_user_folder_session_or_cookie(request)
    if not user_folder:
        return _auth_error_json(request, 401)
    removed = 0
    for entry in _list_source_files(user_folder):
        target = _resolve_target_file(user_folder, entry["name"])
        if target is None:
            continue
        try:
            target.unlink()
            removed += 1
        except OSError:
            logger.exception("Quality Review: failed to delete %s", target)
    return JsonResponse({"success": True, "removed": removed, "files": _list_source_files(user_folder)})


# ---------------------------------------------------------------------------
# Analysis endpoint
# ---------------------------------------------------------------------------

@csrf_exempt
@require_POST
def analyze_document(request):
    user_folder = _resolve_user_folder_session_or_cookie(request, ensure_cookie_folder=True)
    if not user_folder:
        return _auth_error_json(request, 401)
    upload = request.FILES.get("document")
    ai_requested = request.POST.get("ai_requested", "false")
    if ai_requested not in ("true", "false"):
        return JsonResponse({"success": False, "error": "ai_requested must be true or false"}, status=400)
    if upload is None or Path(upload.name).suffix.lower() != ".docx":
        return JsonResponse({"success": False, "error": "Select an accepted CSR DOCX file"}, status=400)
    if upload.size > MAX_SOURCE_FILE_SIZE_BYTES:
        return JsonResponse({"success": False, "error": "CSR exceeds the 40MB file limit"}, status=400)
    if not _list_source_files(user_folder):
        return JsonResponse({"success": False, "error": "Upload source TFL files first"}, status=400)

    from lxml import etree
    from .engine.pipeline.analyze_service import AnalyzeService

    try:
        with tempfile.TemporaryDirectory(prefix="qr-csr-") as temporary:
            document_path = Path(temporary) / "csr.docx"
            with document_path.open("wb") as handle:
                for chunk in upload.chunks():
                    handle.write(chunk)
            with zipfile.ZipFile(document_path) as archive:
                entries = archive.infolist()
                if len(entries) > 10000 or sum(entry.file_size for entry in entries) > 200 * 1024 * 1024:
                    return JsonResponse({"success": False, "error": "Expanded DOCX exceeds the processing limit"}, status=400)
                document_xml = etree.fromstring(
                    archive.read("word/document.xml"),
                    parser=etree.XMLParser(resolve_entities=False, no_network=True),
                )
                word_namespace = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
                revisions = {f"{{{word_namespace}}}{name}" for name in ("ins", "del", "moveFrom", "moveTo")}
                if any(element.tag in revisions for element in document_xml.iter()):
                    return JsonResponse({"success": False, "error": "Tracked revisions detected. Select the Accepted DOCX copy for browser review."}, status=400)
            result = AnalyzeService([user_folder], user_folder).analyze_docx(
                document_path, ai_requested=ai_requested == "true", max_objects=MAX_ANALYZE_TABLES,
            )
    except (zipfile.BadZipFile, KeyError, etree.XMLSyntaxError):
        return JsonResponse({"success": False, "error": "The file is not a readable DOCX document"}, status=400)
    except Exception:
        logger.exception("Quality Review: uploaded CSR analysis failed")
        return JsonResponse({"success": False, "error": "Document analysis failed"}, status=500)

    result.document_id = upload.name
    data = result.model_dump(mode="json")
    data.update(success=result.status == "completed", comparison_mode="source_references", review_origin="uploaded_docx")
    response = JsonResponse(data)
    response["Cache-Control"] = "no-store"
    return response


def _engine_available() -> bool:
    try:
        from .engine.pipeline.analyze_service import AnalyzeService  # noqa: F401
        return True
    except Exception:
        logger.exception("Quality Review: analysis engine is not importable")
        return False


def _table_grid(normalized_table) -> List[List[str]]:
    """Convert a parsed DOCX table into the grid shape used by the diff engine."""
    headers = ["" if value is None else str(value) for value in (normalized_table.column_headers or [])]
    rows = []
    if normalized_table.data is not None:
        for row in normalized_table.data.itertuples(index=False, name=None):
            rows.append(["" if value is None else str(value) for value in row])
    return [headers] + rows if headers or rows else []


def _analyze_against_baseline_document(tables, baseline_path: Path):
    """Compare live Word tables against a user-uploaded reference document.

    Supports the common review workflow where the active document is the
    Tracked version and the Accepted version is uploaded as the comparison
    baseline, either as:
      - .docx: tables are aligned by index (Nth Word table <-> Nth baseline
        table) and diffed cell-by-cell.
      - .pdf: automated table-boundary detection is unreliable across a full
        narrative CSR export (borderless tables, mixed body text), so instead
        every value in every target table is checked for presence in the
        PDF's full extracted text/number pool (same content-based comparison
        the engine already uses for non-grid TFL sources).
    """
    from .engine.pipeline.schemas import AnalyzeResponse, AnalyzeSummary, AnalyzedObject, Finding, FindingCategory, Location, ObjectType, Severity

    ext = baseline_path.suffix.lower()
    findings = []
    analyzed = []

    if ext == ".pdf":
        from .engine.pipeline.pdf_extractor import extract_source
        extracted = extract_source(baseline_path)
        if not extracted.ok:
            raise RuntimeError(extracted.error or "Could not extract content from the uploaded PDF")

        from .engine.pipeline.simple_diff import simple_diff_content
        for index, target in enumerate(tables):
            target_grid = target.get("values") or []
            table_findings = simple_diff_content(
                target_grid=target_grid,
                source_content=extracted.content,
                object_id="table-%d" % (index + 1),
                object_type=ObjectType.TABLE,
                source_reference="Baseline: %s" % baseline_path.name,
                source_file=baseline_path.name,
                table_index=index,
            )
            findings.extend(table_findings)
            analyzed.append(AnalyzedObject(
                object_id="table-%d" % (index + 1),
                object_type=ObjectType.TABLE,
                title="",
                source_references=["Baseline: %s" % baseline_path.name],
                resolved=True,
                table_index=index,
                rows=len(target_grid),
                cols=max([len(row) for row in target_grid] or [0]),
                location=Location(kind="table", table_index=index),
                extraction_confidence=0.85,
                findings_count=len(table_findings),
            ))
        compared = len(tables)
    else:
        from .engine.pipeline.simple_diff import simple_diff_grids
        from .engine.parser.docx_parser import parse_docx

        baseline_tables = parse_docx(baseline_path)
        compared = min(len(tables), len(baseline_tables))

        for index, target in enumerate(tables):
            target_grid = target.get("values") or []
            table_findings = []
            if index < compared:
                source_grid = _table_grid(baseline_tables[index])
                table_findings = simple_diff_grids(
                    target_grid=target_grid,
                    source_grid=source_grid,
                    object_id="table-%d" % (index + 1),
                    object_type=ObjectType.TABLE,
                    source_reference="Baseline: %s" % baseline_path.name,
                    source_file=baseline_path.name,
                    table_index=index,
                )
            findings.extend(table_findings)
            analyzed.append(AnalyzedObject(
                object_id="table-%d" % (index + 1),
                object_type=ObjectType.TABLE,
                title="",
                source_references=["Baseline: %s" % baseline_path.name],
                resolved=index < compared,
                table_index=index,
                rows=len(target_grid),
                cols=max([len(row) for row in target_grid] or [0]),
                location=Location(kind="table", table_index=index),
                extraction_confidence=1.0,
                findings_count=len(table_findings),
            ))

        for index in range(compared, len(tables)):
            findings.append(Finding(
                finding_id="",
                severity=Severity.ERROR,
                category=FindingCategory.STRUCTURE,
                object_id="table-%d" % (index + 1),
                message="The active document contains a table with no matching table in the baseline.",
                target_location=Location(kind="table", table_index=index),
            ))

    for index, finding in enumerate(findings, start=1):
        finding.finding_id = "F-%04d" % index

    summary = AnalyzeSummary(
        objects_discovered=len(tables),
        sources_required=len(tables),
        sources_resolved=compared,
        sources_unresolved=max(0, len(tables) - compared),
        findings_total=len(findings),
        critical=sum(1 for f in findings if f.severity == Severity.CRITICAL),
        errors=sum(1 for f in findings if f.severity == Severity.ERROR),
        warnings=sum(1 for f in findings if f.severity == Severity.WARNING),
        info=sum(1 for f in findings if f.severity == Severity.INFO),
    )
    return AnalyzeResponse(
        document_id="word-addin-session",
        status="completed",
        summary=summary,
        objects=analyzed,
        source_map=[],
        findings=findings,
        ai_layer_active=False,
    )


@require_GET
def copilot_status(request):
    if not getattr(settings, "QR_LOCAL_ONLY", False):
        return JsonResponse({"success": False, "error": "Local development only"}, status=404)
    if not _resolve_user_folder_session_or_cookie(request, ensure_cookie_folder=False):
        return _auth_error_json(request, 401)
    from .engine.pipeline.copilot_classifier import review_status

    response = JsonResponse({"success": True, **review_status()})
    response["Cache-Control"] = "no-store"
    return response


@csrf_exempt
@require_POST
def analyze_tables(request):
    """Analyse tables streamed live from the Word task pane.

    Each entry carries the raw cell values (values[0] is the header row) and the
    'Source:' line found beneath the table. Findings address cells as
    target_location.{table_index,row,col} in Word table coordinates so the add-in
    can shade the exact cell.
    """
    user_folder = _resolve_user_folder_session_or_cookie(request, ensure_cookie_folder=True)
    if not user_folder:
        return _auth_error_json(request, 401)

    try:
        payload = json.loads((request.body or b"{}").decode("utf-8"))
    except ValueError:
        return JsonResponse({"success": False, "error": "Invalid JSON body"}, status=400)

    if not isinstance(payload, dict) or type(payload.get("ai_requested", False)) is not bool:
        return JsonResponse({"success": False, "error": "ai_requested must be a JSON boolean"}, status=400)
    ai_requested = payload.get("ai_requested", False)
    tables = payload.get("tables")
    if not isinstance(tables, list) or not tables:
        return JsonResponse({"success": False, "error": "No tables supplied"}, status=400)
    if len(tables) > MAX_ANALYZE_TABLES:
        return JsonResponse(
            {"success": False, "error": "Document has more than %d tables" % MAX_ANALYZE_TABLES},
            status=400,
        )

    source_entries = _list_source_files(user_folder)
    if not source_entries:
        return JsonResponse(
            {
                "success": False,
                "error": "No source TFL files uploaded yet. Use 'Upload source TFLs' first.",
            },
            status=400,
        )

    baseline_name = payload.get("baseline_file")
    if baseline_name is not None:
        if (
            not isinstance(baseline_name, str)
            or baseline_name not in {entry["name"] for entry in source_entries}
            or not baseline_name.lower().endswith((".docx", ".pdf"))
        ):
            return JsonResponse({"success": False, "error": "Select an uploaded DOCX or PDF baseline file"}, status=400)
        baseline_path = _resolve_target_file(user_folder, baseline_name)
        if baseline_path is None:
            return JsonResponse({"success": False, "error": "Baseline file unavailable"}, status=400)
        try:
            result = _analyze_against_baseline_document(tables, baseline_path)
            if ai_requested:
                from .engine.pipeline.analyze_service import classify_for_review

                report = classify_for_review(result.findings, ai_requested=True)
                result.ai_layer_active = report.active
                result.ai_layer_status = report.status
                result.ai_layer_counts = report.counts
                result.ai_layer_details = report.metadata
        except Exception:
            logger.exception("Quality Review: baseline document analysis failed")
            return JsonResponse({"success": False, "error": "Could not compare against the uploaded baseline document"}, status=500)
        data = json.loads(result.json())
        data["success"] = True
        data["comparison_mode"] = "docx_baseline" if baseline_path.suffix.lower() == ".docx" else "pdf_baseline"
        data["baseline_file"] = baseline_path.name
        return JsonResponse(data)

    try:
        from .engine.pipeline.analyze_service import AnalyzeService
        from .engine.pipeline.schemas import AnalyzeTablesRequest
    except Exception:
        logger.exception("Quality Review: analysis engine import failed")
        return JsonResponse({"success": False, "error": "Analysis engine unavailable"}, status=500)

    try:
        request_model = AnalyzeTablesRequest(
            tables=tables,
            debug=bool(payload.get("debug")),
            max_findings_per_object=int(payload.get("max_findings_per_object", 0)),
            ai_requested=ai_requested,
        )
    except Exception as exc:
        return JsonResponse({"success": False, "error": "Invalid payload: %s" % exc}, status=400)

    try:
        service = AnalyzeService(source_dirs=[user_folder], project_root=user_folder)
        result = service.analyze_tables(request_model)
    except Exception:
        logger.exception("Quality Review: analysis failed")
        return JsonResponse({"success": False, "error": "Analysis failed - see server logs"}, status=500)

    data = json.loads(result.json())
    data["success"] = True
    data["comparison_mode"] = "source_references"
    return JsonResponse(data)
