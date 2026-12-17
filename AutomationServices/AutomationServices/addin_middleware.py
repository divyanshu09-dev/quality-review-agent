import json
import logging

from django.http import HttpResponse


logger = logging.getLogger(__name__)


# Shared with FD Draft middleware — desktop task pane / same-origin hosts (not Office on the web).
DESKTOP_ORIGIN_PREFIXES = (
    "https://w1autowebdevn09.na.gilead.com",
    "https://sjautowebtstn01.na.gilead.com",
    "https://w1autowebprdn03.na.gilead.com",
)

OFFICE_ONLINE_ORIGIN_MARKERS = (
    "officeapps.live.com",
    "officeapps.microsoft.com",
    "office.com",
    "microsoft.com",
    "sharepoint.com",
    "sharepointonline.com",
)


def _origin_looks_office_online(origin):
    ol = (origin or "").lower()
    return any(m in ol for m in OFFICE_ONLINE_ORIGIN_MARKERS)


class OfficeAddinCorsMiddleware:
    """
    Shared Office add-in CORS/frame middleware for add-in endpoints.
    
    """

    TARGET_PREFIXES = ("/fd_draft_creation/", "/quality_review_agent/")

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        path = request.path or ""
        if not any(path.startswith(prefix) for prefix in self.TARGET_PREFIXES):
            return self.get_response(request)

        if request.method == "OPTIONS":
            response = HttpResponse(status=204)
        else:
            response = self.get_response(request)

        origin = request.META.get("HTTP_ORIGIN", "")
        is_office_origin = (
            ".officeapps.live.com" in origin
            or "office.com" in origin
            or "office365.com" in origin
            or "localhost" in origin
        )
        is_corporate_desktop_origin = (
            "gilead.com" in origin
            or "sjautowebtstn01" in origin
            or "w1autowebdevn09" in origin
        )

        if is_office_origin or is_corporate_desktop_origin:
            response["Access-Control-Allow-Origin"] = origin
            response["Access-Control-Allow-Credentials"] = "true"
            response["Vary"] = "Origin"
        else:
            response["Access-Control-Allow-Origin"] = "*"

        response["Access-Control-Allow-Methods"] = "GET, POST, OPTIONS"
        response["Access-Control-Allow-Headers"] = (
            "Content-Type, Authorization, X-Requested-With, Office-Addin-Host"
        )
        response["Access-Control-Expose-Headers"] = "Content-Disposition"

        # Allow rendering inside Office add-in webviews/iframes — but never on
        # static binary assets (images, fonts). Some strict fetchers reject
        # images that carry an unrecognized X-Frame-Options value such as
        # "ALLOWALL". Skip those headers for image/font content types.
        # Also stamp a long Cache-Control on icons so Windows WinINET can
        # serve them without revalidation (helps Word ribbon icon fetch).
        content_type = (response.get("Content-Type") or "").split(";")[0].strip().lower()
        if content_type.startswith("image/") or content_type.startswith("font/"):
            if "X-Frame-Options" in response:
                del response["X-Frame-Options"]
            if "Content-Security-Policy" in response:
                del response["Content-Security-Policy"]
            # Word Desktop's ribbon icon fetcher refuses to use cached images
            # whose response advertises Vary: Cookie (treats them as session-
            # private). Strip it on static binary assets where session has no
            # bearing on the body.
            if "Vary" in response:
                vary_parts = [
                    v.strip()
                    for v in response["Vary"].split(",")
                    if v.strip() and v.strip().lower() != "cookie"
                ]
                if vary_parts:
                    response["Vary"] = ", ".join(vary_parts)
                else:
                    del response["Vary"]
            if not response.get("Cache-Control"):
                response["Cache-Control"] = "public, max-age=86400"
        else:
            response["X-Frame-Options"] = "ALLOWALL"
            response["Content-Security-Policy"] = (
                "frame-ancestors 'self' "
                "https://*.officeapps.live.com https://*.office.com https://*.office.net "
                "https://*.microsoft365.com https://*.sharepoint.com "
                "https://*.gilead.com https://*.na.gilead.com;"
            )
        return response


def _is_addin_desktop_word_request(request, path_prefix):
    """
    True for same-origin corporate hosts (Word desktop task pane) under `path_prefix`,
    not Office on the web. Used to decide whether to attach the per-app debug header.
    """
    path = request.path or ""
    if not path.startswith(path_prefix):
        return False
    origin = request.META.get("HTTP_ORIGIN", "") or ""
    if _origin_looks_office_online(origin):
        return False
    if any(origin.startswith(p) for p in DESKTOP_ORIGIN_PREFIXES):
        return True
    host = (request.META.get("HTTP_HOST") or "").lower()
    if _origin_looks_office_online(host):
        return False
    if "gilead.com" in host:
        return True
    return False


class AddinUserTrackerDedupeMiddleware:
    """
    Shared replacement for per-app UserTrackerDedupeMiddleware classes.

    Runs before UserTrackerMiddleware. Collapses duplicate UserTracker rows for the same
    (user, session_id) so get_or_create's internal .get() never raises MultipleObjectsReturned.
    Dedupe is path-agnostic (one consolidation per request is enough).

    For each (path_prefix, debug_header) entry in APPS, when the request path matches and the
    origin is a same-origin corporate (desktop) host, the configured response header is
    attached with a JSON debug payload so the add-in console can log server-side steps.

    Adding a new add-in only requires appending a new (prefix, header) tuple to APPS — no
    new middleware class per app.
    """

    APPS = (
        ("/fd_draft_creation/", "X-FDDraft-UserTracker-Debug"),
        ("/quality_review_agent/", "X-QualityReview-UserTracker-Debug"),
        # ("/risk_score/", "X-RiskScore-UserTracker-Debug"),  # add after TST/PROD update
    )

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        # Local imports keep this module importable even when AutomationServices.models
        # isn't fully ready (e.g. early Django boot).
        from AutomationServices.models import UserTracker, Users

        request._addin_usertracker_debug = None

        if request.user.is_authenticated:
            session_id = request.session.session_key
            if not session_id:
                request.session.save()
                session_id = request.session.session_key
            try:
                user = Users.objects.get(UserID=request.user)
            except Users.DoesNotExist:
                user = None

            if user is not None:
                qs = UserTracker.objects.filter(user=user, session_id=session_id)
                rows_before = qs.count()
                canonical = qs.order_by("-last_active", "-id").first()
                removed = 0
                if canonical is not None:
                    del_count, _ = (
                        UserTracker.objects.filter(user=user, session_id=session_id)
                        .exclude(pk=canonical.pk)
                        .delete()
                    )
                    removed = int(del_count)
                request._addin_usertracker_debug = {
                    "step1": "AddinUserTrackerDedupeMiddleware",
                    "rows_for_session_before_dedupe": rows_before,
                    "extra_duplicate_rows_deleted": removed,
                    "kept_user_tracker_row_id": canonical.pk if canonical else None,
                }

        response = self.get_response(request)

        dbg = getattr(request, "_addin_usertracker_debug", None)
        if dbg is None or not request.user.is_authenticated:
            return response

        match = None
        for prefix, header in self.APPS:
            if _is_addin_desktop_word_request(request, prefix):
                match = (prefix, header)
                break
        if match is None:
            return response

        try:
            user = Users.objects.get(UserID=request.user)
            session_id = request.session.session_key or ""
            rows_after = UserTracker.objects.filter(
                user=user, session_id=session_id
            ).count()
            dbg = dict(dbg)
            dbg["step2"] = "UserTrackerMiddleware (get_or_create + last_active update)"
            dbg["rows_for_session_after_user_tracker_middleware"] = rows_after
            dbg["summary"] = (
                "Dedupe runs first; then UserTrackerMiddleware finds at most one row, "
                "so MultipleObjectsReturned should not occur."
            )
            response[match[1]] = json.dumps(dbg, separators=(",", ":"))
        except Exception as exc:  # noqa: BLE001
            logger.debug("Addin user tracker debug header skipped: %s", exc)

        return response
