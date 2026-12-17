# Quality Review Agent AI Layer

This document explains where the optional AI layer is implemented, what it
does, how it is configured, and what must be completed before enabling it.

## 1) What the AI layer does

The primary Quality Review Agent comparison pipeline is deterministic. It:

1. extracts tables and source references;
2. resolves source files;
3. compares target CSR content with source content; and
4. creates structured findings.

The optional AI layer runs after those findings are created. It sends each
finding to an Ollama model and classifies it as:

- `ERROR`: retain the finding as a possible data or meaning discrepancy;
- `FORMATTING`: identify a purely presentational difference.

The AI layer does not perform the original comparison and does not replace the
deterministic results. If AI is disabled or unavailable, findings pass through
without an AI classification. If an individual model call fails, the code
defaults to `ERROR` so a possible issue is not hidden.

## 2) Relevant files

AI implementation and prompt:

`/www/AutomationServices/QualityReviewAgent/engine/pipeline/slm_filter.py`

Important sections in that file:

- `_SYSTEM_PROMPT`: the editable system prompt;
- `_build_prompt()`: builds the finding-specific prompt;
- `_get_ollama_url()`: reads the Ollama endpoint;
- `_get_model()`: reads the model name;
- `_classify_single()`: sends the request to Ollama;
- `classify_findings()`: classifies all findings.

Pipeline integration:

`/www/AutomationServices/QualityReviewAgent/engine/pipeline/analyze_service.py`

The `AnalyzeService._analyze_objects()` method runs the post-filter after
deterministic findings have been generated.

Response schema:

`/www/AutomationServices/QualityReviewAgent/engine/pipeline/schemas.py`

Relevant response fields:

- `Finding.ai_classification`;
- `AnalyzeResponse.ai_layer_active`.

Persistent uWSGI configuration on dev09:

`/www/AutomationServices.ini`

Python runtime on dev09:

`/www/New_Environment`

## 3) Current dev09 status

At the time this guide was created:

- `AI_LAYER_ENABLED` was not configured;
- `OLLAMA_URL` was not configured;
- `OLLAMA_MODEL` was not configured;
- `httpx` was not installed in `/www/New_Environment`;
- no Ollama service was listening on `http://localhost:11434`.

Therefore, the AI layer was disabled and the application used only the
deterministic pipeline.

## 4) Credentials and authentication

The current implementation does not read or send AI credentials.

It calls:

```text
<OLLAMA_URL>/api/generate
```

The request contains the model, prompt, streaming option, temperature, and
response length. It does not contain an API key, bearer token, username,
password, or authorization header.

This means the implementation expects an approved local or internal Ollama
endpoint that is reachable from the AutomationServices server without
application-level authentication.

The Microsoft Graph credentials in:

`/www/AutomationServices/Wallaby/config.json`

are used for AutomationServices user identity resolution. They are not AI
credentials and are not used for Ollama.

If the approved AI endpoint requires authentication, do not place credentials
in this file, source code, frontend JavaScript, the Word manifest, or Git. The
backend must first be changed to obtain the secret from an approved server-side
secret store or protected environment configuration and send the authentication
scheme required by that endpoint.

## 5) Prerequisites

Before enabling the AI layer:

1. Obtain an approved Ollama endpoint reachable from dev09.
2. Confirm the endpoint is permitted to process the finding content.
3. Confirm the required model is installed on that endpoint.
4. Confirm whether the endpoint requires authentication.
5. Add `httpx` to the project's managed Python dependencies and install it in
   `/www/New_Environment`.
6. Test the endpoint from dev09.

Example connectivity check:

```bash
curl http://approved-ollama-server:11434/api/tags
```

The response should be successful and list the intended model.

## 6) Configure uWSGI

Edit:

`/www/AutomationServices.ini`

Add the following entries inside the `[uwsgi]` section, replacing the example
endpoint and model with approved values:

```ini
env = AI_LAYER_ENABLED=true
env = OLLAMA_URL=http://approved-ollama-server:11434
env = OLLAMA_MODEL=llama3.1:8b-instruct-q4_K_M
```

Configuration meanings:

- `AI_LAYER_ENABLED`: master switch; accepted enabled values are `true`, `1`,
  or `yes`, case-insensitively;
- `OLLAMA_URL`: base URL of the Ollama server, without `/api/generate`;
- `OLLAMA_MODEL`: exact model name installed on the Ollama server.

Do not add quotation marks unless required by the deployment tooling.

## 7) Install the Python dependency

The AI layer imports `httpx`. Add it to the repository's managed Python
dependency file using a version compatible with the deployed Python runtime,
then install through the normal deployment process.

To check the active environment:

```bash
/www/New_Environment/bin/python -c "import httpx; print(httpx.__version__)"
```

Do not enable the layer until this command succeeds.

## 8) Restart the application

Environment changes are read by the uWSGI worker processes at startup. Restart
AutomationServices through the normal dev09 deployment or service procedure.

Do not start a second unmanaged uWSGI instance. Confirm that the existing
workers were replaced and inherited the new variables.

## 9) Verify activation

First confirm Ollama is reachable:

```bash
curl http://approved-ollama-server:11434/api/tags
```

Then run a Quality Review analysis that produces at least one finding. Inspect
the analyze API response:

```json
{
  "ai_layer_active": true,
  "findings": [
    {
      "ai_classification": "ERROR"
    }
  ]
}
```

Expected behavior:

- `ai_layer_active` is `true`;
- findings contain `ai_classification` values of `ERROR` or `FORMATTING`;
- deterministic findings still appear;
- Ollama failures do not hide possible errors.

If `ai_layer_active` remains `false`, check:

1. `httpx` is installed in `/www/New_Environment`;
2. the uWSGI processes were restarted;
3. `AI_LAYER_ENABLED=true` is present in the worker environment;
4. `OLLAMA_URL` is reachable from dev09;
5. `OLLAMA_MODEL` exactly matches an installed model;
6. application logs for `SLM post-filter` or `Ollama not reachable`.

## 10) Modify the prompt

Edit `_SYSTEM_PROMPT` in:

`/www/AutomationServices/QualityReviewAgent/engine/pipeline/slm_filter.py`

The current response parser accepts only:

```text
ERROR
FORMATTING
```

If the prompt is changed to return other labels or structured JSON, update the
response parsing and schema at the same time. Test prompt changes with known
true errors and known formatting-only differences before deployment.

After changing Python code, restart uWSGI and repeat the activation checks.

## 11) Disable or roll back

Set the uWSGI environment value to:

```ini
env = AI_LAYER_ENABLED=false
```

Restart AutomationServices. The deterministic comparison pipeline will continue
to operate without the Ollama post-filter.

## 12) Offline benchmark and cloud-PC implementation (2026-10-26)

Development changes are in `%LOCALAPPDATA%\QualityReviewAgentDev`, not the
preserved OneDrive transfer. No models have been downloaded or contacted by this
implementation. `local_dev.py` still explicitly forces AI off; benchmark runs
are separate processes and do not change the Word profile.

Implemented safeguards and measurement:

- Only a complete trimmed `ERROR` or `FORMATTING` response is accepted, ignoring
  case. Extra prose, stale labels, invalid JSON, incomplete generation, and
  output-limit truncation retain the finding as `ERROR` with a fallback reason.
- Per-analysis deduplication reuses exact requests only when object ID, source
  reference, explanation, and severity also agree. IDs, locations, original
  values, order, and deterministic findings are preserved. There is no disk or
  cross-user classification cache.
- `ai_layer_active` means at least one actual valid model classification.
  `ai_layer_status` distinguishes `disabled`, `skipped`, `unavailable`,
  `completed`, `partial`, and `failed`. `ai_layer_counts` reports model-classified
  findings, fallback findings, generation requests, and reused findings.
  Fallback `ERROR` is not evidence of model success. A partial run may still
  have `ai_layer_active=true`; the status/counts distinguish that condition.
- Model usage and timing come from Ollama's returned fields. Missing usage is
  unknown, not zero. Exception details and raw model responses are not logged.
- A 24,000-character input guard retains oversize findings as `ERROR` without
  truncating or sending them. This is a resource guard, not a model token limit.
- The application retains the legacy prompt. `compact-v1` is an unvalidated
  benchmark-only candidate that treats document content as untrusted data and
  removes broad claims that punctuation or footnotes are harmless. Do not
  promote it based only on its smaller character count.

The benchmark's `legacy` option uses the original prompt with the new strict
parser, not the historical permissive first-word parser. Reports fingerprint
the prompt, classifier implementation, and dataset for reproducibility.

### Reviewer dataset and rubric

The runner generates 200 unlabeled synthetic cases in 20 scenario families:
120 development cases and 80 holdout cases, with families kept separate.
Variants within each family are correlated; this is a pilot, not 200 independent
clinical validation examples. Expand the case mix and holdout coverage before
making deployment claims. Unit tests separately cover missing/long values,
response failures, and request restrictions.

Each case has `reviewer_label: null` and `reviewer_id: null`. A qualified reviewer
must assign `ERROR` or `FORMATTING` and a non-secret reviewer identifier. Do not
treat model output or suggested labels as ground truth. Metrics remain null
when there are no reviewed labels; partially reviewed reports score only the
reviewed subset and report its size.

Use `ERROR` for a real or possible change in interpretation, including uncertain
context. Use `FORMATTING` only for an unambiguously harmless presentation change.
Explicitly assess numeric signs, comparators, units/case, denominators, dates,
footnotes, missing-value conventions, and required reporting precision. Retain
uncertain cases rather than inventing context. Review this draft rubric before
labeling. Freeze labels/splits and model/prompt choices before evaluating the
holdout; changes to a corpus produce a different dataset hash.

### Offline commands

Run from any PowerShell directory using the fresh environment:

```powershell
$Project = Join-Path $env:LOCALAPPDATA "QualityReviewAgentDev"
$App = Join-Path $Project "AutomationServices\QualityReviewAgent"
$Python = Join-Path $Project ".venv\Scripts\python.exe"
$Evaluation = Join-Path $App ".local\evaluation"
& $Python "$App\tests\benchmark_slm.py" --help
& $Python "$App\tests\benchmark_slm.py" --write-cases reviewer-cases.json
& $Python "$App\tests\benchmark_slm.py" --cases "$Evaluation\reviewer-cases.json" --prompt compact-v1
& $Python "$App\tests\benchmark_slm.py" --cases "$Evaluation\reviewer-cases.json" --backend always-error
```

The default backend is `offline` and performs no network calls. `always-error`
is also offline and measures a no-model baseline, not model accuracy. Artifacts
are restricted to the ignored `.local/evaluation/` directory; existing files
are never overwritten. Use a new filename when generating another template.
The initial implementation already generated `synthetic-review-v1.json` and
offline legacy, compact, and always-ERROR reports there.

### Approved Ollama comparison, later

First obtain approval for the endpoint and synthetic payloads, confirm hardware,
and verify model tags. The Ollama client does not implement endpoint authentication;
an endpoint requiring it needs an approved server-side integration first. Do
not put credentials in URLs or reports. No live model execution is authorized
merely by generating an offline report.

After approval, set `$ApprovedOllamaUrl` and `$InstalledModelTag` to the approved
base URL and exact installed model name, then run one model at a time:

```powershell
& $Python "$App\tests\benchmark_slm.py" --backend ollama --allow-network --url "$ApprovedOllamaUrl" --model "$InstalledModelTag" --cases "$Evaluation\reviewer-cases.json" --prompt legacy --concurrency 1
& $Python "$App\tests\benchmark_slm.py" --backend ollama --allow-network --url "$ApprovedOllamaUrl" --model "$InstalledModelTag" --cases "$Evaluation\reviewer-cases.json" --prompt compact-v1 --concurrency 1
```

The preflight checks `/api/tags` and records the installed model digest and
Ollama version; it never calls a model-download endpoint. Use
`--hardware-note "approved server hardware description"` to record server
capacity. `/api/ps` residency, when available, is not a peak-memory measurement.
The runner does not unload models or force a cold start. Inspect load durations
and repeat runs to distinguish cold/warm behavior; temperature zero is not a
guarantee of identical predictions.

Keep deduplication off for model-to-model comparisons (the benchmark default).
Use `--deduplicate` for a separate end-to-end efficiency experiment. Start at
concurrency 1, then compare 2 and up to 5 only when memory and latency permit.
The five-token output cap is retained; inspect truncated outcomes before
changing `--num-predict`, and use the same documented setting across comparisons.
Holdout model/baseline runs require `--split holdout --confirm-holdout`.

Selection must consider false-FORMATTING count/rate, formatting precision and
recall, valid-response coverage, and failures alongside actual token usage and
latency. Reports separate valid model predictions from end-to-end fallback
behavior. Per-request p50/p95 exclude queue time; run wall time includes endpoint
metadata, health checks, and queueing. Do not interpret offline elapsed time as
inference latency or repeated prompt bytes as proof that server prefix caching
is absent. No measured token reduction, model ranking, or accuracy claim exists
yet. Zero observed dangerous mistakes in a small pilot is not proof of safety.

### Deferred changes and verification

Category-based bypass rules, batching, persistent caching, deployment of the
compact prompt to the legacy Ollama path, and further prompt changes are deferred
until reviewer policy and measurements support them. The local Copilot opt-in
in section 14 uses compact-v1. Keep all deterministic findings available.
Word certificate trust/sideloading remain separate IT approval gates.

Focused tests require no model or network:

```powershell
& $Python -m pytest "$App\tests\test_slm_filter.py" "$App\tests\test_integration.py" -q
& $Python "$App\local_dev.py" --check
```

Run the full existing suite as a regression check. The documented pre-existing
pipeline failures both expect two numeric mismatches but receive three; do not
change those expectations to conceal a regression or claim a fully passing suite.

## 13) GitHub Copilot SDK benchmark (2026-10-28)

The optional Copilot backend uses the official Python SDK, not GitHub Models,
VS Code extension credentials, or an Ollama URL substitution. It is available
in the standalone benchmark and the guarded local Word integration in section
14. Both use `engine/pipeline/copilot_classifier.py`; the benchmark wrapper
retains its canonical-synthetic guard. The normal local launch still disables AI.

### Installed dependencies and authentication

This local copy has `github-copilot-sdk==1.0.28`, its pinned runtime `1.0.105`,
and `python-dotenv==1.2.4`, installed with user approval. The runtime downloader
verifies the release checksums. No local model download is needed. Recreate
these optional dependencies only after installation approval:

```powershell
$Project = Join-Path $env:LOCALAPPDATA "QualityReviewAgentDev"
$App = Join-Path $Project "AutomationServices\QualityReviewAgent"
$Python = Join-Path $Project ".venv\Scripts\python.exe"
& $Python -m pip install -r "$App\requirements-copilot.txt"
& $Python -m copilot download-runtime
```

An active Copilot subscription and organization permission for SDK/CLI and the
selected models are required. Synthetic Copilot processing has been approved
for this pilot. The user now reports IT approval for real CSR/TFL processing,
but this does not authorize spending: no billable calls are approved yet, and
all implementation verification uses synthetic data. Revoke any credential
exposed in chat before live use. A replacement user-owned fine-grained PAT needs the
Account **Copilot Requests** permission; private repository access is not
needed for these classifications. Never paste a replacement token into chat.

The empty `.env.example` template defines `COPILOT_GITHUB_TOKEN`. The existing
`.local/copilot.env` was initialized empty and is now user-managed; do not assume
it is empty or overwrite it. Enter a fresh credential there locally, or supply
`COPILOT_GITHUB_TOKEN` in the process environment for the benchmark. Never read
its contents into chat or tool output.

`--env-file` is explicit and restricted to the app's `.local` directory. When
provided, that file is the credential source, without fallback to an ambient
token. Only `COPILOT_GITHUB_TOKEN` is read; interpolation is disabled and other
keys are not exported. Without the flag, the process variable is required.
The adapter does not reuse GitHub CLI, VS Code, or another account's credentials.
Do not put a token in a command argument, report, manifest, or frontend code.
The root `.gitignore` excludes `.local` and environment files except the empty
example. An environment file is plaintext local storage, not a secrets vault;
do not sync or share it, and remove the credential when testing ends.

### List and benchmark models

Model listing requires network/policy opt-in but starts no generation sessions:

```powershell
& $Python "$App\tests\benchmark_slm.py" --backend copilot --allow-network --confirm-copilot-policy --env-file "$App\.local\copilot.env" --list-models
```

Choose an exact returned model ID, not `auto`. After approving a credit
allowance, run the first five development cases sequentially. The values below
are examples to set explicitly; no benchmark has been run against a live model:

```powershell
$ApprovedModel = "REPLACE_WITH_EXACT_LISTED_MODEL_ID"
$ApprovedCredits = 1.0
& $Python "$App\tests\benchmark_slm.py" --backend copilot --allow-network --confirm-copilot-policy --env-file "$App\.local\copilot.env" --model $ApprovedModel --max-ai-credits $ApprovedCredits --max-cases 5 --prompt compact-v1
```

Repeat with another listed model and with `--prompt legacy`, using identical
cases and settings. Omit `--env-file` when using the process environment.
Reports use unique names under `.local/evaluation`; `--output` never overwrites.
The five-case smoke test checks connectivity and response handling, not model
quality. The default ordered subset contains variants from the first family.
Use the complete reviewed development split before comparing accuracy.

`--cases` may supply reviewer labels and attribution for the built-in corpus,
but the case IDs, families, splits, and finding contents must match the generator
exactly. A `synthetic: true` assertion is not sufficient. Arbitrary or changed
content is rejected before constructing a client. Review labels are never sent
to the model. To increase the corpus, explicitly set `--max-cases` (maximum 200)
and an appropriate `--run-timeout`; the default run deadline is 180 seconds and
the per-case timeout is 30 seconds. Holdout use also requires
`--split holdout --confirm-holdout` after development choices and labels freeze.

### Isolation, limits, and reports

- One SDK-owned stdio runtime per run, pinned version checked before inference.
  Automatic downloads and alternate endpoint/provider routing are not enabled.
  `COPILOT_CLI_PATH`, if needed, must identify an already approved compatible
  executable. The default Windows path uses the SDK's versioned runtime cache.
- A fresh session per finding, with built-in/custom/MCP tools excluded and an
  explicit deny-all permission handler. Workspace/config/instruction discovery,
  skills, file hooks, host Git operations, session retrieval, memory, compaction,
  and Autopilot continuation are disabled. Organization-managed settings remain
  enabled; an unexpected model change or tool attempt fails the run.
- The working directory and SDK state are isolated under a newly owned temporary
  directory in `.local/evaluation`, removed after shutdown. A crash may leave
  residual synthetic transcripts there; disabling memory alone is not a claim
  that no transcript was written. Optional runtime/session telemetry is disabled;
  this does not establish the provider's data-retention policy.
- Timeouts explicitly abort the session and stop further cases. Authentication,
  policy, rate-limit, budget, and cleanup errors also stop further cases. No
  automatic retry is added by the benchmark. SDK-internal API calls, where
  reported, are counted separately from per-finding request attempts.
- Only a complete `ERROR` or `FORMATTING` reply is accepted. Failures retain
  `ERROR` with a non-model status; unattempted cases remain visible. Partial or
  failed Copilot runs write their report and exit with code 2; setup failures
  exit with code 1. No raw model prose, exception payloads, or credentials are
  included in reports.
- `--max-ai-credits` is required for generation and divided across the configured
  maximum case count as SDK session thresholds. This experimental SDK control
  is not an account-level hard spending cap. Configure GitHub billing limits
  independently; limits may be reached after a request has incurred usage.
- Copilot usage records actual input/output/cache/reasoning tokens when returned,
  deduplicated by API-call identity, plus raw reported nano-AIU units. Unknown
  fields remain unknown, including dollar cost and immutable provider model
  revision. Partial token reporting is not presented as a complete total.
  No nano-AIU-to-dollar conversion is assumed. Consult current account-specific
  Copilot billing; legacy request plans and token/AI-credit plans can differ.
- Per-finding latency includes session creation and cleanup. Run wall time also
  includes runtime/model preflight. `--num-predict`, `--url`, concurrency above
  one, and deduplication are rejected for this backend. Ollama's temperature and
  output-token cap are not implied Copilot settings. Compare measured usage,
  not the earlier compact prompt character reduction, to establish efficiency.

Verification on 2026-10-28: 52 Copilot-focused tests and 49 existing classifier
tests pass without model calls. The full suite has 166 passing tests and the
same two pre-existing numeric-mismatch failures. SDK constructor/session
signatures, credential-source isolation, synthetic provenance, tool denial,
usage accounting, strict responses, abort/cleanup, and CLI gates are covered.
`pip check` and the local Django checks pass. Live authentication, provider
usage, reviewer-scored accuracy, and model rankings are not yet verified.

References: [Python SDK](https://github.com/github/copilot-sdk/tree/main/python),
[Copilot authentication](https://docs.github.com/en/copilot/how-tos/copilot-cli/install-copilot-cli),
[current billing](https://docs.github.com/en/copilot/reference/copilot-billing/models-and-pricing).

## 14) Local Word Copilot integration (2026-10-29)

The source-reference and PDF/DOCX baseline API paths now share guarded optional
classification. `AnalyzeTablesRequest.ai_requested` defaults to false; the API
requires a JSON boolean. The browser cannot supply a token, endpoint, model or
larger budget. Uploaded-document analysis does not implicitly opt into Copilot.
Existing Ollama behavior and the list-returning classifier API are preserved.

### Server and request gates

`local_dev.py` requires `--enable-copilot`, `--confirm-copilot-policy`,
`--confirm-token-rotated`, an exact `--copilot-model` and explicit positive finite
`--copilot-max-ai-credits`. `--copilot-max-findings` accepts 1-10 (default 10).
The credential path is fixed to `.local/copilot.env`; no account fallback is used.
These flags are attestations, not a way to revoke or validate a credential.
Missing prerequisites leave deterministic review usable without network calls.

`--check-ai` and the local authenticated `GET /api/copilot-status` only inspect
local configuration. They do not start a runtime, authenticate, or generate.
`configured_unverified` is not proof of token validity. Do not pass the rotation
confirmation while the exposed credential remains in use. After replacement,
the benchmark's `--list-models` provides a separate metadata-only connectivity
check; an inference smoke test still requires explicit spending approval.
The earlier reported model-listing exit code 1 was not reproduced or diagnosed.

The exact launch and rollback commands are in the root README's
[Local Copilot Reviews](../../README.md#local-copilot-reviews) section. Keep the
loopback binding, current-user HTTPS certificate, local identity and origin
restrictions. This is not a corporate deployment profile. Do not change Word's
registry, caches, manifest or certificate trust to enable the classifier.

### Work limits and outcomes

Local reviews run sequentially with at most 10 findings, 30 seconds per finding,
and a 60-second AI work deadline plus bounded session/runtime cleanup. An
in-process nonblocking lock prevents overlapping AI reviews. Remaining findings
are retained with limit or unattempted outcomes. SDK credit thresholds split the
approved allowance across the maximum finding count; they are not a dollar limit
or an account-level hard cap. There is no automatic retry or increase of limits.

Owned runtime state is temporarily stored under `.local/copilot-runtime`, not
the document or project directories. A crash or cleanup error can leave residual
state; optional telemetry and memory being disabled do not establish provider
retention policy. Cleanup failures invalidate AI success, retain observed usage,
and block subsequent application AI reviews until a local-server restart.

`ai_layer_active` is true only for a valid model classification, not merely an
enabled server. `ai_layer_status` can be disabled, skipped, unavailable,
completed, partial or failed while deterministic comparison still completes.
`ai_layer_details` adds provider/model, safe reason, outcome counts, elapsed time,
allowance and usage without credential data or runtime paths. Existing finding
IDs, values, severity, locations and deterministic counts are not rewritten.

Usage fields retain observed totals plus known/unknown request counts. The pane
distinguishes requested and reported model identity, per-finding attempts and
provider API calls. Input/output/cache/reasoning tokens and raw nano-AIU units
are shown only when reported. Unknown consumption, model revision and dollar
cost are not inferred from prompt characters or an approved credit allowance.

| Safe Reason | Meaning / Action |
| --- | --- |
| `server_disabled`, `not_requested` | Enablement or per-review choice is absent; no Copilot call |
| `fresh_credential_required` | Revoke/replace any exposed credential outside chat |
| `model_required`, `credit_approval_required` | Supply an exact allowed model and separately approved allowance |
| `configuration_error` | Check optional package pins, credential configuration and existing approved runtime |
| `authentication_error` | A reported HTTP 401; replace/check credential and entitlement |
| `policy_denied` | Reported access/policy rejection; consult organizational permissions |
| `rate_limited`, `budget_exceeded` | Stop; do not retry automatically or enlarge limits |
| `busy`, `finding_limit`, `not_attempted` | AI work was bounded; deterministic findings are retained |
| `timeout`, `request_error` | Timed out or an unclassified SDK/network error; no authentication claim |
| `tool_blocked`, `model_mismatch`, `invalid_response`, `truncated` | Response rejected; no valid model classification |
| `cleanup_error` | Runtime/session/state cleanup failed; inspect local host before restarting |

### Word and verification

The Copilot checkbox starts unchecked. Both ERROR and FORMATTING are initially
highlighted for Copilot; labels never automatically dismiss a finding. Requests
run outside `Word.run`. A fresh Word context verifies table values and source
lines before adding markers. Stale results remain listed, but navigation,
dismissal and highlight toggles are disabled until another validation. A
180-second fetch deadline is separate from backend inference cancellation.

Verification: 113 focused classifier/Copilot tests pass; the full Python suite
has 186 passing tests and the same two known numeric-count failures. All 14 UI
workflow/rendered-component tests, webpack production build, local Django system
check and `pip check` pass. Normal HTTPS on the separate loopback port 3001
reports AI disabled and authentication unverified. The existing port 3000
process and LOCAL manifest were left unchanged.

The standalone browser has no real Word runtime; the browser mock harness did
not complete startup. Actual synthetic Word upload/validation/highlighting,
fresh-token authentication, and any approved generation smoke test remain
unverified. No real document, exposed credential, live Copilot call, billable
generation, model accuracy claim or corporate deployment was used for this work.
