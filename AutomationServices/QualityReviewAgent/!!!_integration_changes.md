# Quality Review Agent Integration Guide

Use this checklist when migrating the dev09 Quality Review Agent deployment to
another AutomationServices environment. The add-in package lives at:

`/www/AutomationServices/QualityReviewAgent`

The files listed below are the required integration points outside that folder.

## 1) Root project URL routing

File: `/www/AutomationServices/AutomationServices/urls.py`

Required route:

```python
path("quality_review_agent/", include("QualityReviewAgent.urls")),
```

Add the route to the active root `urlpatterns`. Do not replace the root URLconf
with a minimal example because the deployed project contains many legacy routes.

## 2) Shared Office add-in middleware

File: `/www/AutomationServices/AutomationServices/addin_middleware.py`

`OfficeAddinCorsMiddleware.TARGET_PREFIXES` must include:

```python
"/quality_review_agent/"
```

`AddinUserTrackerDedupeMiddleware.APPS` must include:

```python
("/quality_review_agent/", "X-QualityReview-UserTracker-Debug")
```

File: `/www/AutomationServices/AutomationServices/settings.py`

The middleware stack must include both shared middleware classes:

```python
"AutomationServices.addin_middleware.OfficeAddinCorsMiddleware"
"AutomationServices.addin_middleware.AddinUserTrackerDedupeMiddleware"
```

Keep `OfficeAddinCorsMiddleware` before Django's
`XFrameOptionsMiddleware` so its response phase can allow the Word task pane
iframe.

Keep `AddinUserTrackerDedupeMiddleware` after Django's session and authentication
middleware, but before the host's existing `UserTrackerMiddleware`. It requires
`request.session`, `request.user`, and the host `Users`/`UserTracker` models.

## 3) Django app registration and environment configuration

File: `/www/AutomationServices/AutomationServices/settings.py`

dev09 appends `config["APPS"]` to `INSTALLED_APPS`. The target environment's
`/www/config.json` must therefore include `QualityReviewAgent`.

The same config file must provide the existing AutomationServices settings used
by this add-in, including:

- `EXTERNAL_STORAGE`, where uploads are stored under `QualityReviewAgent/`
- `SSO_URL`
- `SECRET_KEY`, which derives the encrypted add-in identity cookie key

The SSO identity fallback also reads:

`/www/AutomationServices/Wallaby/config.json`

That file must contain the existing Wallaby Microsoft Graph application
settings used by dev09. Do not copy credentials into this repository.

## 4) `/tools` SSO completion bridge

The add-in ships:

`/www/AutomationServices/QualityReviewAgent/templates/addin_sso_popup_complete.html`

The shared tag in:

`/www/AutomationServices/AutomationServices/addin_bridges.py`

discovers that file. The active `/tools` base template must load and render the
tag before `</body>`.

File:
`/www/AutomationServices/AutomationServices/templates/new_home/base_home.html`

Required template integration:

```django
{% load addin_bridges %}
...
{% addin_sso_bridges %}
</body>
```

This is required because the shared SAML flow can return the popup to `/tools`.
The bridge broadcasts the resolved username back to the Word task pane.

The shared tag module is outside a Django `templatetags` package. The host's
Django template backend must therefore register it as a library. Merge this into
the existing template configuration in `settings.py`; do not replace `TEMPLATES`:

```python
for template_backend in TEMPLATES:
   if template_backend["BACKEND"] == "django.template.backends.django.DjangoTemplates":
      template_backend.setdefault("OPTIONS", {}).setdefault("libraries", {})[
         "addin_bridges"
      ] = "AutomationServices.addin_bridges"
```

## 5) Python and frontend dependencies

The host Python environment must provide the dependencies imported by the app,
including Django, `msal`, `requests`, `cryptography`, PyMuPDF (`fitz`),
`python-docx`, `pypdf`, `striprtf`, `pandas`, `pdfplumber`, and `pydantic`.
The optional Ollama filter uses `httpx`. The legacy RTF-to-DOCX parser also needs
the LibreOffice `soffice` executable on `PATH`.

`requirements.txt` and `requirements-dev.txt` now provide a local Python setup,
including pytest in the latter. These use Django 5.2 LTS for local checks on
Python 3.14; reconcile them with the full host's existing requirements before
deploying. In particular, this exported host URLconf imports `django.conf.urls.url`,
which is unavailable in Django 4 and later. Do not upgrade a legacy host solely
to match the isolated test environment.

The committed frontend bundle is served from `QualityReviewAgent/frontend/`.
To rebuild it, run `npm ci` and `npm run build` inside the
`QualityReviewAgent` folder. Do not deploy `node_modules`.

## 6) Verification after migration

1. Confirm Django starts with `QualityReviewAgent` in `INSTALLED_APPS`.
2. `GET /quality_review_agent/health` returns HTTP 200.
3. `GET /quality_review_agent/manifest.xml` returns the Word manifest.
4. `GET /quality_review_agent/?et=` returns the task pane without a 404 or 500.
5. An Office-origin request receives the expected CORS and frame headers.
6. `/tools` renders the Quality Review SSO bridge.
7. Sign-in completes in both Word Desktop and Word Online.
8. Upload, list, delete, clear, and analyze requests use the correct
   per-user folder below `EXTERNAL_STORAGE/QualityReviewAgent`.

## 7) Status of this repository export

| Integration point | Status |
| --- | --- |
| Root Quality Review URL route | Already present; legacy routes retained |
| CORS `TARGET_PREFIXES` entry | Already present |
| Tracker `APPS` entry | Already present |
| `/tools` template load/render calls and bridge partial | Already present |
| Host middleware ordering and template library registration | Requires the missing host `settings.py` |
| App registration, storage, SSO URL, and secret key | Requires the target environment's private `/www/config.json` |
| Microsoft Graph fallback | Requires the private Wallaby config and host identity setup |
| Local dependencies and frontend build | Installed and build verified; npm lockfile fixes applied |
| Isolated integration checks | Seven tests pass with explicit test settings |

The export also omits `manage.py` and host models/views used by its root URLconf.
A successful isolated test run is not proof that the complete host starts or that
Word sign-in works. Obtain the full target host project to finish the pending
settings/configuration steps and run section 6 there. Keep credentials outside
this repository. See the root README for the exact local setup commands and
the two outstanding pipeline-test failures.

## 8) Local-only Word testing

For local testing without the corporate host, use
`office_manifests/manifest_local.xml` and the opt-in `local_dev.py` launcher.
The launcher serves the existing app over HTTPS on `127.0.0.1:3000` using a
synthetic `local-reviewer` identity and isolated `.local/uploads/` storage.
The local manifest uses `https://localhost:3000/quality_review_agent/` paths;
the DEV manifest and production authentication are unchanged.

This is not a replacement host configuration or an SSO integration test.
The AI layer is disabled. Never deploy the launcher or expose it to a network.
The root README contains certificate trust, server startup, and Word sideload
instructions. Thirteen focused integration tests pass, including the original
seven checks and six local workflow/request-restriction checks.
