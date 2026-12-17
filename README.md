# Python-QualityReviewAgent-Backend
A repo for the Quality Review AI Agent, focused on the backend. When the project is more finalised we can merge this into the main Python repo. 

## AI-Primary Word Pilot (2026-12-15)

The normal task pane now reviews the active Word document through a separate
AI-primary pipeline. AI receives captured CSR/TFL evidence to select sources and
discover findings; the legacy deterministic comparator does not seed or gate
this path. Code still validates extraction, quotes, identities, access, and
accounting. This is an **unvalidated local pilot**, not a guarantee of complete
discrepancy detection or a clinically validated quality system.

Whole-document review includes factual prose, tables, notes, and supported inline
figures. AI maps complete extracted reference pages in batches, then compares
the selected evidence. There is no lexical first-page shortlist or fixed finding
count. Unsupported, unreadable, ambiguous, or over-limit evidence stays unverified.

All implementation is in `%LOCALAPPDATA%\QualityReviewAgentDev`. The OneDrive
transfer and original study documents are unchanged. No CSR file upload,
conversion, report generation, or export is required for the Word workflow.

### Local Startup

Use the existing nonsynced environment and trusted local certificate:

```powershell
& "$env:LOCALAPPDATA\QualityReviewAgentDev\start-local.ps1"
```

Keep that terminal open. Add `-CheckOnly` to check without starting a service.
The launcher uses port 3003, checks the production bundle, certificate expiry,
Django configuration and applied migrations, and never resets the allowance.
It reuses only a matching service with a live worker; an old or unrelated
service is rejected without killing it. Stop only the known old review server
in its own terminal before retrying. The active certificate expires December
19, 2026 at 10:29:19 UTC. Current-user trust and trusted HTTPS were verified
November 27; renewal requires the approved trust procedure, not a TLS bypass.
Missing migrations require the explicit `local_dev.py --review-migrate`
maintenance command with this project's existing virtual environment.

The launcher's confirmation flags reflect the previously approved local setup and token
replacement. They do not prove current authentication, model entitlement, or
clinical suitability. Credentials remain server-side in the existing private
environment file; never paste them into the task pane or logs.

The preview is `https://localhost:3003/quality_review_agent/`. The served
`https://localhost:3003/quality_review_agent/manifest.xml` uses that port and
requires WordApi 1.5. Load that LOCAL manifest through the already-approved
Word sideloading process on this computer. The current manifest is version
**1.1.0.0**, named **Quality Review AI (LOCAL)**, with task-pane query `review=2`.
An already installed port-3000 manifest does not update automatically: upload
the current manifest in Word. Reloading a stale installation alone is insufficient.
Do not use the old cache-clearing
setup script, modify trust/tenant policy, or expose localhost through a tunnel.
Do not silently change the port or stop unrelated services. Client/server build
`2026-12-15.6` and API version 2 are checked before review mutations; a stale
task pane must be reopened against the updated server.

The launcher owns one worker with a database lease and graceful shutdown. A
dead worker makes readiness unavailable; uncertain paid requests are not
automatically restarted or replayed. The optional
`--review-worker --review-worker-once --enable-ai-review` mode processes at
most one work item; it is a verification/maintenance command, not a second
worker to start alongside the supervised service. `--check` validates Django.

Local SQLite transactions acquire their write reservation before reading to
avoid lease-renewal lock upgrades during submission. Explicit Resume requeues
only transient failures whose provenance and every usage record confirm that
no request was sent and no reservation remains. Completed or uncertain paid
requests are never replayed by this recovery path.
SQLite BUSY failures during lease acquisition are retried before any AI reservation
or request; other database errors still stop processing. Immutable reference
preparation has a bounded 15-minute client deadline because local file I/O can
be slow for large source libraries. Other API requests retain their 60-second
deadline. Timeouts never automatically resubmit a review.

### Allowance Gate

The user explicitly approved **$10 additional / 1,000 credits** on November 5.
That separately authorized allowance was initialized in the previously
uninitialized local store. Earlier usage and the original $5 authorization were
not reset or treated as unused. On December 15, the explicitly authorized real
participant-disposition table review completed two additional AI calls against
exactly the three selected reference PDFs. The separately authorized synthetic
Word-comment test completed another two calls. Fourteen submitted calls now reserve
**420 credits**, leaving **580 credits** at that checkpoint. A subsequent
whole-document run reserved another 570 credits before it was cancelled.
The user then explicitly approved increasing the total allowance to **5,000
credits**. The live ledger now retains **990 reserved / 4,010 remaining**;
neither previous usage nor saved reviews were reset. The user subsequently
approved **10,000 total credits** and a whole-document run against the verified
155-PDF/571-page GS-US-382-5445 reference set. Its offline upper bound is 300 calls
and 9,000 reserved credits. Before that run, the ledger is **990 reserved / 9,010
remaining**. These are conservative reservations, not billed dollars or a hard
provider spending cap.
Failed attempts and their accounting remain retained; the authentication failure
before model discovery sent no prompt and retained no reservation.

Normal startup does not initialize a new allowance. First-time initialization
uses `--review-migrate --review-budget-credits <explicitly-approved-amount>`.
Initialization cannot reset/increase an existing allowance and cannot exceed
the pilot ceiling of 1,000 credits. Each submitted mapping/comparison call
reserves its entire configured threshold, conservatively retaining it even
when observed usage is smaller. Review deletion and server restart do not refund
submitted reservations. Unknown usage or failed SDK cleanup blocks further
spending; no automatic reconciliation or retry is provided.

Explicit increases of an existing allowance use
`--review-increase-budget-to <approved-total> --expected-review-budget <current-total>`
with the existing local Python environment and `local_dev.py`. Both arguments are
required; the approved ceiling for this operation is 10,000 credits. The operation
requires active reviews to be paused, preserves reservations and safety blocks,
and never starts or resumes a review. Repeating the same total is idempotent.
It does not buy provider credits or change provider billing limits. Normal startup
and the initialization command still cannot increase an existing allowance.

Reference extraction and work planning run before generation. The plan exposes
mapping batches, maximum comparison calls and the upper-bound reservation.
If the whole plan cannot fit, it pauses before spending. The reviewer may
explicitly allow a partial review within the remaining allowance; this does
not increase the allowance or silently reduce the selected source set.

The pinned runtime requires at least 30 credits per **session**, not per cell
or finding. This is a soft threshold, not an upfront charge or a hard dollar
cap. Provider stop-usage settings remain user-attested, not independently
verified. Actual billed USD is unknown. A complete study is not promised within
the initial allowance. Other applications/older services are not accounted for
by this local ledger. Legacy classification is disabled on an AI-primary server
so that its endpoints cannot bypass the persistent job allowance.

### Connection Diagnostic (2026-11-27)

The production worker completed a synthetic review with `gpt-6-luna`: the target
said **20 items**, the reference PDF said **23 items**, and AI returned a numeric
discrepancy with the exact reference quote. Both mapping and comparison returned
completed usage records. This confirms the application's provider connection
worked for that test; it does not establish this coding assistant's account
balance, native Word capture, or clinical review accuracy.

Inspect the retained diagnostic without making an AI request:

```powershell
& "$env:LOCALAPPDATA\QualityReviewAgentDev\.venv\Scripts\python.exe" `
	"$env:LOCALAPPDATA\QualityReviewAgentDev\AutomationServices\QualityReviewAgent\tests\check_review_connection.py"
```

On an environment where this diagnostic has never been submitted, `--submit`
authorizes one synthetic review through the already-running local worker. It
requires trusted HTTPS, the exact model, a 30-credit per-session setting, at least
60 remaining credits, and no active review or unsettled usage. It does not
initialize an allowance, create another worker, or read clinical documents.
Repeating `--submit` returns the existing job, even if interrupted; it never
requeues it. Keep the fixed diagnostic identity and retained accounting intact.
This November 27 check used two calls and reserved 60 credits, not a verified
60-credit provider charge.

### Native Word Verification (2026-12-15)

After renewing the Microsoft session, Word Online capture succeeded with 46
top-level tables, 2,039 paragraphs and 17 pictures. The retained XML contains
49 tables including three nested tables, yielding 1,996 evidence units and no
document-wide extraction issues. Equations and unsupported objects remain
explicitly unverified; these counts do not imply universal extraction support.
Capture tolerates verified volatile Word serialization identities while retaining
substantive content, formatting, revision, comment-link and image checks.
The synthetic document also exposed regenerated `w14:textId` values; frontend
capture identity and backend annotation identity now normalize that specific
namespace-qualified field without changing retained raw evidence.

The real one-table job `997f9323-1c70-4475-99ba-3715f972ba91` used only
`Table_15.8.1.1.pdf`, `Table_15.8.1.2.pdf` and `Table_15.8.1.3.pdf`.
Its mapping and comparison completed: 34 units assessed, five not applicable,
zero discrepancies published. This is not independent confirmation that the
table is error-free. No CSR values or comments were changed. Its historical
`partial` status predates the scope correction: unsupported units elsewhere
in the document affected completion even though selected coverage was complete.
New table reviews now check unsupported units only within the selected scope.

Source lists refresh after Office host initialization and ignore stale responses,
so the selected online library matches the submission library. The three approved
PDFs were copied to the same user's online library with matching SHA-256 hashes;
the five other PDFs remain untouched. Model-discovery authentication errors are
reported explicitly.

The separate synthetic job `74200440-00a6-47b2-8c82-ebe25486f847` completed both
AI calls and correctly found 20 items in Word versus 23 in its PDF reference.
Native Word Online verification passed for exact quote navigation, retained PDF
page preview, one cited finding comment, duplicate-comment prevention, saved
reviewer decision, History reopening, and explicit relinking after comments.
The synthetic document text and Track Changes setting remained unchanged;
comment `1470013520` was the only comment added. The original CSR was untouched.
This used real Word APIs from the task pane, not mocked Office calls.

Linking and review deletion now use cancellable in-pane dialogs because native
`window.confirm` is unsupported in the tested Word host. Cancelling linking kept
navigation blocked; confirming reran capture verification before linking.
Cancelling deletion preserved the saved review and decision.

The test document is named `QR Synthetic Comment Test 20261215 d2bfe1bf.docx`.
Its temporary PDF was removed from the upload library, restoring the original
eight files at that checkpoint. The saved review's immutable PDF copy still returns HTTP 200.
No additional AI request was made for navigation, comments, decisions or history.

The tracked CSR initially produced no reviewable evidence because deleted
paragraph marks caused a document-wide block. Build `2026-12-15.2` confines this
uncertainty to the affected paragraphs, their following paragraphs, and containing
tables. Word/XML text-consistency failures still block review. Native capture now
retains 48 reviewable tables out of 49 XML tables (including nested tables), all
17 inline pictures, and explicit unverified regions. The previous native check
confirmed unchanged text, 19 insertions, 43 deletions, and TrackAll mode. No
revisions were accepted or rejected. Full clinical accuracy remains unvalidated.

The complete GS-US-382-5445 source set has since been imported: 155 study PDFs,
571 pages, including 27 figure PDFs. Uploaded and retained versions were verified
against the originals by SHA-256. The library contains 160 files because five
other pre-existing uploads were preserved; they are not part of this study run.
The authorized full-document review is `0d627bb6-dfec-4a71-b932-cec645eb4b39`.
It started from native Word after a fresh identity check with no document changes
or comments. The run finished with **partial coverage**, not full clinical
verification: 257 AI requests completed and produced 13 candidate findings
(including two visual findings). All 155 references prepared without failures.
Coverage is 358 assessed units, 17 units associated with findings, 89 not
applicable, 1,533 unverified, and zero pending. Parent tables and their cells can
both have a finding disposition, so 17 coverage units is not 17 distinct findings.
Unverified content includes uncertain mapping, rejected evidence responses,
comparison-context limits, unsupported equations and revision-affected regions.
Final accounting is **8,700 reserved / 1,300 remaining** of the approved 10,000
total, with no active or unsettled requests. Actual billed cost remains unknown.

During this run, native navigation selected the exact numeric quote for finding
`346fcb45ca9aefd0cad12b9da7ed3165`, and the retained reference preview for
`Table_15.8.3.2.pdf`, page 1, loaded successfully. TrackAll remained enabled.
This verifies navigation and evidence access, not independent clinical validation
of the finding.

Visual finding `da9e39d1a1b052d23d0b4aea59c119fb` also passed native navigation:
Word selected exactly the anchored inline picture, and page 2 of the retained
`Figure_15.10.2.1.pdf` rendered at 1188 by 918 pixels. A subsequent read-only
check confirmed unchanged text, 19 insertions, 43 deletions, TrackAll, and zero
comments. This is workflow verification, not confirmation of the AI's visual
interpretation. The staged parser safeguard preserves this saved review's
annotation identity and retains all 17 captured visual targets.
Inspection of the retained composite shows that this particular visual finding
concerns the absence of the reference's additional linear-scale view, while Word
contains its semi-log view. That omission may be intentional presentation and
does not by itself establish a numeric or clinical discrepancy. Keep it pending
until the report's presentation requirements have been checked.

Known current-run caveat: finding `bb7c2d1b76302af6bdccb358d9122305` describes
missing content in a text-empty cell that actually contains an inline image.
Do not present that finding as a confirmed discrepancy. A parser safeguard now
has passing regression tests: image-only table/cell containers remain unverified
as text while their captured figures are reviewed visually. Build `2026-12-15.5`
includes it for new captures; it is not applied to this saved review's frozen evidence.
Existing saved AI responses and reviewer decisions have not been rewritten.

Native figure navigation also exposed a Word export issue: one API-exported image
changed from 617 to 616 pixels wide even though all embedded image bytes, normalized
document XML, text and Word ranges were unchanged. Build `2026-12-15.6` derives
annotation identity from safely resolved embedded images instead of that regenerated
export. Image content, crop, display dimensions, formatting and revisions still
participate in identity checks. Unresolved image sources retain strict export
checks; malformed or ambiguous package bindings are rejected. Legacy saved reviews
derive the current identity read-only, without rewriting their snapshots or AI
results. The original and fresh native captures now match under this identity.
The post-deployment native History check passed: the full review relinked with no
alerts and all 13 findings accessible. Its retained figure PDF still returned
HTTP 200. The temporary unstarted diagnostic copy was removed; the original
review and 155 reference versions were preserved. No additional AI request was
made, and the allowance remained at 8,700 reserved / 1,300 remaining.

Latest checks: **374 backend tests and 58 task-pane tests pass**; production webpack
build and trusted HTTPS/worker readiness pass. Nine existing Pydantic deprecation
warnings and the 254 KiB bundle-size advisory remain. Compatible updates to
`cross-spawn`, `fast-uri` and `terser` removed the critical advisory and two moderate
advisories. Five moderate development-tool advisories remain in the
`html-webpack-plugin` dependency chain; no forced breaking downgrade was applied.
Desktop Word and clinical accuracy acceptance remain pending. The local
certificate requires approved renewal before December 19, 2026.

### Demo With Saved Results

1. Start the local service and open **Review with AI (LOCAL)** in the tracked
	GS-US-382-5445 Word document. Keep the server terminal open.
2. Open the existing full review from **History** (ID begins `0d627bb6`). Use
	**Link active document** and confirm if Word navigation is disabled. Do not
	start a second review just to demonstrate saved results.
3. Show **Coverage** and the review status before findings. Unverified evidence,
	ambiguous mappings and rejected responses are not clean results. The known
	image-container finding above must not be presented as a confirmed discrepancy.
4. In **Findings**, demonstrate a numeric quote's Word location and retained PDF
	evidence, then the visual finding with the two-page figure reference. Reviewer
	decisions remain pending until checked. Comments are optional document changes;
	the full-review acceptance run did not add any.

### Review Workflow

1. In Word, upload/select the study's PDF sources in **Sources**. Membership is
	explicit; new uploads are not silently included in a prepared review.
2. In **Review**, authorize remote AI processing and choose **Review with AI**.
	This captures the active document, retains the selected reference versions,
	and starts a whole-document job in one action. Capture shows stages and counts;
	selected PDFs are prepared by the worker after a durable job is returned.
	Readiness/history errors are independent. Connection/capture details show the
	origin, build, operation/request identifiers and safe errors without document
	text. A timed-out submission may still exist: check **History** before retrying.
3. Optionally use **Capture active document** first to inspect extraction issues
	or select one table or inline figure in **Scope** before choosing **Review with AI**. Unsupported
	tables and figures cannot be selected for a scoped review. Capture
	alone does not call the model. It reads proposed-final content: inserted text is
	included and deleted text excluded. It does not accept/reject revisions,
	turn Track Changes off, or permanently shade cells. Capture consistency and
	Word/OOXML text parity are checked; inline picture pixels are captured and
	fingerprinted, while unsupported structures stay unverified.
4. The allowance, policy, model, and worker gates must all pass. Pause checkpoints
	the current call; cancel reaches SDK abort/cleanup. Closing the pane does
	not cancel server work. Unknown in-flight outcomes are not replayed.
5. Inspect **Findings**, exact quotes, retained PDF page regions, source mappings,
	and **Coverage**. Assessed/not-applicable are AI dispositions, not clinical
	verification. Save Pending/Confirmed/Acceptable decisions with rationale;
	filter the saved decisions and reopen reviews from **History**. Empty results
	distinguish active, paused, interrupted, incomplete, unassessed and completed
	comparisons; zero findings alone never means that the CSR is clean.
6. Use the comment button on a finding or **Mark all findings in Word** to add
	persistent comments containing the target, reference filename/page/quote, and
	AI explanation. All findings pages are considered; acceptable decisions are
	skipped. Existing review markers are checked for duplicates and moved ranges;
	other reviewers' comments are not removed. Clinical values are never replaced.
	Temporary highlighting is used only on WordApi 1.8; it is not permanent shading.
7. Reopened history must be explicitly linked to the active document. Every
	navigation rechecks its snapshot and exact location. Changed/ambiguous text
	blocks navigation; capture a new review. Decisions are not silently carried
	to a changed document. An annotation-aware structural hash tolerates comment
	markers and equivalent run splits, but preserves text, formatting, revisions,
	table geometry, and picture identity checks.
8. **Delete review** removes that review's evidence/decisions and unshared
	retained PDF copies after active work has stopped. Original documents,
	other retained reviews, and usage accounting are kept. Clearing the upload
	library is separate from deleting retained reviews.

### Visual Evidence

The configured `gpt-6-luna` capability lookup confirmed vision support, with one
image of at most 3 MiB per request. The worker composes a labelled PNG containing
the Word figure and selected retained PDF pages, preserves proportions, verifies
source hashes, and retains the sent image with its SHA-256 and dimensions. Only
that controlled image is attached; model tools and ambient workspace access stay
disabled. Oversized or unreadable composites are unverified, not silently dropped.

Visual findings are labelled separately. Their quoted caption is a location
identifier; image-only values appear in the explanation, not as invented PDF text
quotes. Floating shapes, embedded charts/OLE, non-main stories, and source pages
without enough identifying text are not fully supported. The current text-input
guard is 750,000 characters; individual oversized contexts still require splitting
or a narrower review. A complete study is not guaranteed to fit the allowance.

The store is under the active app's `.local/reviews` directory, using SQLite,
owned PDF copies, and retained visual composites. Rejected model responses and
validation errors are retained for diagnosis, but are never treated as findings.
Request provenance includes the prompt hash. Retention is until explicit deletion, with no automatic
expiry. SQLite storage is not encrypted by this app; device encryption and
organizational storage approval are not established by these tests. Deletion
is application-level deletion, not a certified secure erase. A crash during
file import can require orphan-artifact maintenance; ordinary failed imports
roll back their newly created copies.

### Verification And Remaining Gates

The following paragraphs preserve historical verification checkpoints. Current
December 15 results, allowance, native Word checks and limitations are recorded
above; historical build, authentication and credit figures are not current state.

Offline tests cover read-only capture, current-text projection, repeated-cell
navigation, cropped/rotated PDF evidence, strict AI response grounding, an
independently generated fake-provider finding with the comparator disabled,
SDK isolation/cancellation, resumable jobs, ownership/CSRF, decisions, deletion,
and persistent allowance safeguards. The November 9 suite passes **309 backend
tests and 51 task-pane tests**, including deferred preparation, exact-source
cache reuse, no-spend allowance preflight, safe interrupted work, bounded
capture/transport errors and incompatible-client rejection. Django and migration
checks pass. The production bundle builds at 248 KiB with webpack's size
advisory; nine existing legacy Pydantic deprecation warnings remain.

Build `2026-11-09.1` is running at the port-3003 address above. Cold-start
preflight and repeat-launch reuse pass over trusted HTTPS; the served manifest's
ten localhost URLs agree with that origin. The live worker is available, but
current provider authentication remains unverified without a new model request.
No additional paid request was made for this implementation verification:
the ledger remains 240 credits reserved and 760 remaining.

A no-spend browser handler check using **mock Word and mock review APIs** passes
one-step capture/create/start despite a history outage, duplicate-click refusal,
CSRF/build/operation headers, partial-review consent preservation, preparation
and paused states, and safe Office/HTTP diagnostics. Real retained history and
the PDF evidence preview load after restart. Findings and diagnostics have no
horizontal overflow at 320, 390 and 1120 pixels; the narrow source-preview
screenshot was inspected. Mocks were removed and no live review was created.
These DOM-driven checks do not establish native Word pointer behavior or host
acceptance. The actual Word document tab was not shared for this verification.

Historical November 5 live synthetic checks used SDK 1.0.28, runtime 1.0.105, and reported model
`gpt-6-luna` throughout:

- Text review `7aa2c7c0-3b1a-475e-9901-c7bf9086df94` completed: x1 was flagged
	as 20 versus 23 mg, with x2=8 correctly recognized as agreeing.
- Pixel-only figure review `5965d0f0-293f-4b27-925b-43a6bf86a10c` completed
	with the same mismatch and correct control. Its reference values were absent
	from extracted PDF text. The preceding failed quote-contract attempt is kept.
- Reordered-column table review `16033c91-558f-4785-bf55-7232d86e55b2` produced
	the correct Cohort A finding at physical row 1/cell 2 (zero-based). Its parent
	table roll-up was initially rejected. The validator was fixed and the exact
	retained response passed offline revalidation with no new model call. The
	original partial job was deliberately not rewritten as a completed review.

The November 5 no-spend browser simulation passed consent/CSRF-gated one-step
submission despite a failing history endpoint, and restored whole-document scope
after a table-only review was deleted. Text findings and assets rendered without
horizontal overflow at 320, 390, and 1120 pixels. Browser mocks were removed.

A November 2 local-API browser smoke test with a **mock Word host and labelled
synthetic finding** exercised capture, preparation, allowance blocking, history
reload, PDF preview, saved decisions, filtering, explicit reattachment, stale
navigation refusal, and deletion. It made no model call. Its review/upload were
removed, the existing source file preserved, and the mock Office script removed.
Layout was checked at 320, 390, and 1280 pixels; native pointer actionability in
the integrated hidden browser is not established by DOM-driven interactions.

Still required before pilot acceptance:

- Actual Windows Word and Word-on-the-web tests, including sideloading, cookie
  behavior, merged/nested tables, tracked structural revisions, note references,
  and unchanged tracking/formatting. Standalone browser tests are not host proof.
- Native Word acceptance of the current table review and a labelled evaluation
	corpus. The retained live table response was revalidated offline, not replayed
	through a new paid job after the roll-up fix. No clinical
  precision/recall, complete-study coverage, or qualified-reviewer approval is
  established.
- Further coverage of non-main stories and complex structures. Headers/footers,
  unsupported embedded content, OCR, full figures/listings analysis, and complex
  revision projection are not certified by this pilot. Context/catalog limits
  can leave content unverified; zero findings does not mean a clean CSR.
- Real-host acceptance of the implemented Word comments, page-level source overrides, automated billing
  reconciliation, and comprehensive crash/power-loss recovery remain follow-ups.
  No clinical correction or Word comment is inserted automatically.

The browser DOCX/deterministic workflow remains an explicitly separate
development compatibility view at `?workflow=compatibility`. It is not the
normal Word review path. The historical instructions below describe the old
classifier-first baseline and do not supersede this section.

## Historical Classification Workflow (2026-10-31)

Work is in `%LOCALAPPDATA%\QualityReviewAgentDev`; the OneDrive transfer and
study documents are unchanged. Start the updated browser/Word app:

```powershell
$Project = Join-Path $env:LOCALAPPDATA "QualityReviewAgentDev"
$App = Join-Path $Project "AutomationServices\QualityReviewAgent"
$Python = Join-Path $Project ".venv\Scripts\python.exe"
& $Python "$App\local_dev.py" --port 3002 `
	--enable-copilot --copilot-model gpt-6-luna `
	--copilot-max-findings 3 --copilot-max-ai-credits 90 `
	--confirm-copilot-policy --confirm-token-rotated
```

These confirmations reflect the user's approved local setup and replacement
credential. Omit the AI flags to run deterministic-only reviews. This section
supersedes the older dated setup snapshots below.

Open `https://localhost:3002/quality_review_agent/`. The served manifest at
`/quality_review_agent/manifest.xml` uses the selected port. Existing services
are not stopped; the checked-in port-3000 manifest is unchanged.

1. Upload one study's PDF TFL folder. Files upload in batches of ten; duplicate
	names are rejected, not overwritten. Clear the source set before changing studies.
2. Select the study's **Accepted** CSR DOCX and choose **Review uploaded CSR**.
	Tracked revisions are rejected. The CSR is processed temporarily and deleted;
	source PDFs remain until removed from the upload set.
3. Review **Discrepancies**, **Not verified**, and **Source omissions** separately.
	Values, contextual evidence, and source PDF links remain available. Extracted
	source row/column coordinates are not PDF page coordinates.
4. Record **Confirmed discrepancy** or **Acceptable difference**, then export
	CSV/JSON. Decisions live in the current browser view, not an audit database;
	export before refreshing. The original CSR values are never automatically edited.
5. In Word, **Review active Word document** remains available. Uploaded-DOCX
	results never navigate or modify the active Word document.

Comparison now requires unique citation/type matching and contextual row and
treatment-column alignment. Ambiguous sources, duplicate labels, unsupported
extraction, and multiple-source cell assignments remain explicitly unverified.
Flat PDF number presence is not cell verification. Baseline comparison requires
an explicit API `baseline_file`, rather than silently selecting the first PDF.
The default finding response is uncapped; the UI paginates without losing exports.

All six Word files and all 487 source PDFs were inspected locally: 2,992 PDF
pages contain extractable text; all Accepted copies are revision-free.
Observed deterministic coverage, not validated accuracy:

| Study suffix | Table structures | Cells compared / total | Fully compared tables |
| --- | ---: | ---: | ---: |
| 5445 | 46 | 399 / 1020 | 3 |
| 6153 | 63 | 1052 / 2615 | 3 |
| 6549 | 52 | 238 / 1563 | 0 |

Layout tables, figures, condensed tables, and uncertain alignments still need
manual review or further extraction work. No findings is not a clean result
for unverified cells. This is not a clinically validated or production system.

Verification: 211 Python tests, 19 UI tests, production webpack build, and
Django checks pass. A real HTTPS browser review found the expected two numeric
and one precision discrepancy in a 14-cell synthetic table. Source PDF viewing,
decision retention, CSV content, and desktop/mobile fit were checked. Native
download completion and actual Word-host annotations remain unverified.

### Live AI Status and Limits

Live Copilot authentication and generation were verified on 2026-10-31 using
the replacement credential and exact model `gpt-6-luna`. Model discovery returned
19 choices; `auto` is deliberately not accepted for reviews. One canonical
numeric smoke case returned `ERROR`. The actual browser DOCX review then made
one successful AI request for its precision finding while keeping both numeric
findings deterministic. AI was active, with zero fallbacks. Only synthetic data
was sent in these two generation requests; no clinical accuracy is established.

The user confirmed revocation of the exposed token and saved the replacement
privately in `.local/copilot.env`, under `COPILOT_GITHUB_TOKEN`. The application
loads that file internally; its contents were not displayed or modified.
Use a user-owned fine-grained token with the **Copilot Requests** account
permission; keep the Read-only setting when that is what GitHub offers.

The **$5 USD initial test allowance** remains unchanged. The user confirmed that
GitHub's budget stops usage at the limit; this setting was not independently
audited or changed by the assistant. The current runtime requires at least
30 AI credits per session. Local reviews allow three eligible findings and
90 credits total, split into 30-credit session thresholds. Undersized limits
now fail locally before authentication or generation, without automatic increases.

[GitHub pricing](https://docs.github.com/en/copilot/reference/copilot-billing/models-and-pricing)
defines one AI credit as $0.01 USD. Thus 30 credits is a $0.30 threshold, not an
upfront charge. SDK limits are soft caps checked after a model call and can be
exceeded by that call; the GitHub budget remains the spending control. Measured
token usage is available in review results; actual billed cost remains unverified.

The launcher accepts `--enable-copilot`, `--confirm-copilot-policy`,
`--confirm-token-rotated`, `--copilot-model`, `--copilot-max-ai-credits`, and
`--copilot-max-findings` (1-10). Set credits to at least 30 times the finding
limit. `--check-ai` checks local readiness without authentication or generation;
its `configured_unverified` result is not the status of the last live review.
The results panel reports the actual review's AI completion and usage.
`--copilot-env-file` explicitly selects a private
file inside the nonsynced application directory; there is no credential fallback.
The existing benchmark requires its selected credential file under `.local`.

Each review also requires **Copilot classification** to be selected. Only
evidenced text, precision, and header findings are eligible; numeric mismatches
and unverified content do not need billable classification. All findings remain
visible. Usage and limits are reported separately; actual cost stays unknown.
No model is yet validated on the supplied studies.

## Project Layout

This is an add-in package plus selected integration files, not a complete
standalone AutomationServices deployment.

| Location | Purpose |
| --- | --- |
| `AutomationServices/AutomationServices/` | Shared host URLconf, Office middleware, and SSO template bridge |
| `AutomationServices/QualityReviewAgent/views.py` | Django endpoints, identity, uploads, and analysis |
| `AutomationServices/QualityReviewAgent/engine/` | Parsers, comparison pipeline, and deterministic rules |
| `AutomationServices/QualityReviewAgent/src/taskpane/` | React task-pane source |
| `AutomationServices/QualityReviewAgent/frontend/` | Built frontend and SSO pages served by Django |
| `AutomationServices/QualityReviewAgent/package.json` | npm dependencies and webpack build commands |
| `AutomationServices/QualityReviewAgent/tests/` | Pipeline tests and isolated integration checks |
| `AutomationServices/QualityReviewAgent/office_manifests/` | Word add-in manifest |
| `AutomationServices/QualityReviewAgent/assets/` | Icons and bundled Office JavaScript |
| `AutomationServices/QualityReviewAgent/docs/` | Specifications, sample documents, and Word setup scripts |

Node.js/npm are required to rebuild the frontend, not to run Django with the
committed bundle. There is no `npm start` script or standalone Node server.
The package file belongs in the add-in folder, not the outer download folder.

## Windows Local Setup

Verified on the cloud PC on 2026-10-21: Windows 11 Enterprise, Python 3.14.7,
Node.js 24.20.0, and npm 11.19.0. Python and Node were installed for the current
user. The development copy is `%LOCALAPPDATA%\QualityReviewAgentDev`, outside
OneDrive, with a fresh `.venv` in that directory. Open this directory in VS Code
and select `.venv\Scripts\python.exe` as the interpreter.

The original nested OneDrive transfer remains unchanged. Its environments,
certificates, uploads, caches, and document samples were not copied. All 111
copied source/assets files were hash-verified before rebuilding. No `.git`
metadata was present; transferred changes cannot be compared against history.
Git installation was abandoned when the installer requested administrator
approval. Have IT install Git if needed; it is not required to run this export.

The following commands describe recreating dependencies in a fresh copy.
Do not reuse the transferred `.venv` or `node_modules`:

```powershell
$Project = Join-Path $env:LOCALAPPDATA "QualityReviewAgentDev"
$App = Join-Path $Project "AutomationServices\QualityReviewAgent"
$BasePython = Join-Path $env:LOCALAPPDATA "Programs\Python\Python314\python.exe"
& $BasePython -m venv "$Project\.venv"
$Python = Join-Path $Project ".venv\Scripts\python.exe"
& $Python -m pip install -r "$App\requirements-dev.txt"
$NodePackage = Get-ChildItem "$env:LOCALAPPDATA\Microsoft\WinGet\Packages" -Directory -Filter "OpenJS.NodeJS.LTS*" | Select-Object -First 1
$NodeDirectory = (Get-ChildItem $NodePackage.FullName -Filter node.exe -File -Recurse | Select-Object -First 1).DirectoryName
$env:Path = "$NodeDirectory;$env:Path"
$env:NODE_USE_SYSTEM_CA = "1"
npm.cmd --prefix "$App" ci
npm.cmd --prefix "$App" run build
& $Python -m pip check
& $Python -m pytest "$App\tests" -q
```

The environment and dependencies are installed in this development copy.
Python was installed without the `py` launcher. The Node directory lookup above
also makes `npm.cmd` available in terminals opened before installation.
Using `npm.cmd` avoids PowerShell execution-policy restrictions on `npm.ps1`.
The first npm install failed with `SELF_SIGNED_CERT_IN_CHAIN`; using Node's
existing Windows system trust store resolved it. `NODE_USE_SYSTEM_CA=1` does
not disable TLS verification or import certificates. Do not set
`strict-ssl=false` or disable certificate validation.
Do not deploy or commit `.venv`, `node_modules`, or `.local`.

The Python requirements cover the imported packages, the integration guide's
dependencies, and the optional AI HTTP client. `requirements-dev.txt` adds pytest.
They select Django 5.2 LTS for isolated checks on Python 3.14. Do not apply that
Django constraint blindly to the existing production host: the exported root
URLconf still uses `django.conf.urls.url`, removed in Django 4, and imports host
modules absent here. Reconcile dependencies with the complete host's constraints
before deploying; this setup does not upgrade or replace the legacy host.

LibreOffice is additionally required only for the legacy RTF-to-DOCX parser.
It was not found in the standard Windows installation locations. For that
workflow, install an approved LibreOffice distribution and put its `program`
directory on `PATH` so `soffice --version` works. An installation requiring
administrator approval must be performed by the user or IT. The optional Ollama
service is not required for the deterministic pipeline and was not installed.

## Local Word Add-in

Use [manifest_local.xml](AutomationServices/QualityReviewAgent/office_manifests/manifest_local.xml)
for local testing. It uses a distinct add-in ID and the ribbon label
**Validate CSR (LOCAL)**. The original DEV manifest is unchanged.

The opt-in [local_dev.py](AutomationServices/QualityReviewAgent/local_dev.py)
launcher serves the existing app at `https://localhost:3000/quality_review_agent/`.
It does not load or replace the incomplete corporate host configuration.
It binds only to `127.0.0.1`, rejects cross-site API requests, and automatically
uses the synthetic `local-reviewer` identity. No corporate SSO, database tracker,
or Graph lookup is used. AI remains disabled unless the separate server and
per-review opt-ins below are enabled. This profile is for local development only;
never deploy it, expose it through a tunnel, or use it as production authentication.

From any PowerShell directory, after the dependency installation above:

```powershell
$Project = Join-Path $env:LOCALAPPDATA "QualityReviewAgentDev"
$App = Join-Path $Project "AutomationServices\QualityReviewAgent"
$Python = Join-Path $Project ".venv\Scripts\python.exe"
& $Python "$App\local_dev.py" --check
& $Python "$App\local_dev.py" --prepare
```

Fresh keys were generated on this PC. On 2026-10-27, after the user confirmed
organizational permission and approved the Windows Security Warning, the
localhost certificate was imported into the Current User Trusted Root store.
Thumbprint: `B1E5C53C95F0FF88E7F7EFA4AFC3FA204C46D984`; expires 2026-11-20.
No machine-wide trust, Word registration, or cache changes were made.
For a new or renewed certificate, obtain permission before this separate trust
change; it is already complete for the certificate above:

```powershell
Import-Certificate -FilePath "$App\.local\certs\localhost-cert.pem" -CertStoreLocation Cert:\CurrentUser\Root
```

The certificate import is a one-time, current-user trust change. Approve only
the Windows confirmation for **Quality Review localhost development**. If your
organization blocks certificate imports, ask IT; do not disable HTTPS validation.
The generated certificate expires after 30 days and covers only `localhost` and
`127.0.0.1`. Its private key and uploaded files are under the ignored `.local/`
directory. Do not share or commit that directory. To renew, stop the server,
remove the old development certificate from the current user's Trusted Root
Certification Authorities store, remove its local certificate/key files, and
repeat preparation and import. Remove that trust entry when local testing ends.

The Word-web loading investigation found that the service was reachable but
normal Windows HTTPS validation rejected its untrusted certificate. After the
approved import, normal Windows HTTPS requests returned 200 for health, the
task pane, LOCAL manifest, frontend bundle, Office.js, Word-web runtime, English
language file, and icon. No certificate bypass was used. Refresh Word for the
web and reopen Validate CSR (LOCAL); that in-Word retest, upload, and highlighting
remain pending because the user could not test Word at that time. A healthy
backend response alone does not verify the Office integration.

Update on 2026-10-28: the user reports Word-browser access is now available.
Normal HTTPS health still passes and the service listens only on
`127.0.0.1:3000`. The standalone task pane renders, but it is not a Word host:
the Word runtime is absent and Office.js requests an unavailable fallback
`o15apptofilemappingtable.js`. This browser-only observation does not establish
an in-Word failure or successful highlighting. Complete the synthetic Word
workflow below before considering Office integration verified.

Start the server only when port 3000 is free; do not expose it to other machines:

```powershell
& $Python "$App\local_dev.py"
```

Keep the server terminal running. Check
`https://localhost:3000/quality_review_agent/health`; it should report `healthy`.
Then sideload the local manifest in Word, open **Validate CSR (LOCAL)**,
upload a reference PDF, and select **Validate Document** in a document containing
tables. The task pane must run inside Word to read/highlight the active document;
opening it in a browser only checks that the page loads. Start with synthetic
test documents. Clear uploaded files in the task pane when finished.

Do not run `docs/open-quality-review-word.bat` for this workflow: it registers
the DEV manifest and clears Word's add-in cache. No Word registry or cache
changes have been made. Run Word on this same cloud PC; `localhost` on another
machine does not reach this service.

Synthetic samples generated from the existing test fixtures are available only
in this development copy, under the ignored `.local/synthetic/` directory:
`synthetic-csr.docx` and `sources/Table 15.8.3.1.pdf`. Use them for the pending
Word upload, Validate Document, findings, and highlighting checks. Browser/API
checks do not establish that Office.js or highlighting works inside Word.

Uploads are isolated under `.local/uploads/QualityReviewAgent/` and do not touch
DEV storage. The default launch disables the AI layer. Deterministic comparison
always creates the findings; optional Copilot classification only adds labels.
Local tests cover upload, list, analyze, delete, clear, and request restrictions;
actual Word UI behavior still requires sideloading on your machine. The two
existing analysis-suite failures described below remain unresolved.

## Integration Status

Follow [the integration guide](AutomationServices/QualityReviewAgent/!!!_integration_changes.md).
The supplied root route, middleware app entries, and `/tools` bridge calls are
already present. The repository does **not** include the host settings,
`manage.py`, shared models/views, `/www/config.json`, or Wallaby's private config.
Do not replace these missing host files with minimal examples or commit SSO
credentials. Full server startup and Word sign-in require the complete host.

Verification on the cloud PC (2026-10-21):

- Production webpack build succeeds; npm audit reports zero vulnerabilities
	after compatible updates to two transitive build dependencies.
- `pip check` reports no broken requirements.
- Seven isolated integration tests pass. They explicitly supply test settings
	and mount the add-in URLconf; they do not boot the missing host URLconf.
- Six additional local-profile tests pass, including PDF upload/validation,
	delete/clear, and rejection of nonlocal/cross-site API requests.
- `local_dev.py --check` passes and `--prepare` generated fresh localhost keys.
- Live HTTPS checks pass for health, the task pane, identity, the LOCAL manifest,
	JavaScript, and an icon. The test client explicitly trusted the fresh public
	certificate and validated the hostname; Windows trust was not changed.
- Live synthetic PDF upload, list, analysis (four findings, AI disabled), and
	deletion pass. Uploaded test data was removed. The listener is `127.0.0.1:3000`.
- The existing pipeline suite has 52 passing tests and two failures in
	`test_analyze_service.py`: both expect two numeric mismatches but receive three.
	The analysis implementation and those expectations were not changed.
- Actual SSO, host database tracking, and Word Desktop/Online workflows remain
	deployment checks, not verified local behavior.

## Optional AI Follow-up

Ollama and model tags remain unconfirmed; no model was installed or downloaded.
This PC has four logical processors, 15.95 GB RAM (about 6.7 GB free during
inspection), and only virtual display adapters, with no compute GPU reported.
Prefer an approved internal endpoint if available; do not send clinical data
to unapproved services. Establish the Word deterministic baseline first.

The local launcher remains default-off; environment variables alone cannot
enable AI. The separate Copilot opt-in is documented below. For legacy Ollama
benchmarking, start with one approved model, confirm its installed tag and
capacity, and evaluate reviewer-labeled examples
with particular attention to real discrepancies mislabeled `FORMATTING`.
The existing default is `llama3.1:8b-instruct-q4_K_M`; the proposed alternative
`qwen2.5:7b-instruct` is not benchmarked here.

## Copilot Synthetic Benchmarks

The optional GitHub Copilot SDK benchmark is implemented in this development
copy. SDK `1.0.28`, pinned runtime `1.0.105`, and the `.env` parser are installed
with approval. The benchmark shares the isolated classifier with the local Word
integration, but running it does not enable Word AI or replace deterministic
comparison. There is no local Copilot model download or GitHub Models API usage.

Use a fresh user-owned fine-grained PAT with **Copilot Requests** permission,
subject to your organization's Copilot SDK/model policies. Revoke any token
exposed in chat. Enter the replacement locally in
`AutomationServices/QualityReviewAgent/.local/copilot.env`, never in chat or a
command argument. The provided `.env.example` contains no credential.

From any PowerShell directory:

```powershell
$Project = Join-Path $env:LOCALAPPDATA "QualityReviewAgentDev"
$App = Join-Path $Project "AutomationServices\QualityReviewAgent"
$Python = Join-Path $Project ".venv\Scripts\python.exe"
& $Python "$App\tests\benchmark_slm.py" --backend copilot --allow-network --confirm-copilot-policy --env-file "$App\.local\copilot.env" --list-models
```

After selecting an exact listed model and approving a credit allowance, use
the smoke-run commands in [the AI guide](AutomationServices/QualityReviewAgent/!!!_AI_layer.md#13-github-copilot-sdk-benchmark-2026-10-28).
Copilot accepts only the unchanged built-in synthetic corpus with optional
reviewer labels. Each finding uses a fresh tool-disabled session; raw document
text from arbitrary case files is rejected. The default remains offline.
The generation CLI requires an explicit model, network/policy opt-in and
`--max-ai-credits`. SDK credit thresholds are not a hard account spending cap.

Validation on 2026-10-29: 113 classifier/Copilot tests pass; the full Python
suite has 186 passing tests and the same two documented analysis failures.
All 14 offline UI tests, the production build, local Django checks, and
`pip check` pass. No live model calls or accuracy/cost comparisons were performed.

## Local Copilot Reviews

Copilot classification is now wired into both the source-reference pipeline and
the PDF/DOCX baseline route used by the task pane. It is local-development-only
and off by default. A normal launch and an unchecked **Copilot classification**
control never start Copilot. Browser requests cannot select credentials, models,
runtime paths, credit allowances, or larger limits.

Check local readiness without authentication or generation:

```powershell
$Project = Join-Path $env:LOCALAPPDATA "QualityReviewAgentDev"
$App = Join-Path $Project "AutomationServices\QualityReviewAgent"
$Python = Join-Path $Project ".venv\Scripts\python.exe"
& $Python "$App\local_dev.py" --check-ai
& $Python "$App\local_dev.py" --check-ai --enable-copilot --confirm-copilot-policy
```

The first command reports `server_disabled`; the second requires credential
rotation. Neither starts the SDK runtime. `configured_unverified` means only
that local prerequisites exist, not that authentication or generation works.
The authenticated local `GET /api/copilot-status` has the same no-network behavior.

Before live use, revoke any exposed credential and replace it in the existing
private `.local/copilot.env` outside chat. Do not overwrite that file with a
template. Use the metadata-only model-list command above with the replacement,
then select an exact permitted model. A successful catalog listing alone is not
a generation test. No billable calls are currently approved or have been made.

Only after an explicit generation allowance is approved, start the local Word
server with the following options. These prompts do not ask for a credential:

```powershell
$ApprovedModel = Read-Host "Exact allowed Copilot model ID"
$ApprovedCredits = Read-Host "Approved per-review AI credit allowance"
& $Python "$App\local_dev.py" --enable-copilot --confirm-copilot-policy --confirm-token-rotated --copilot-model "$ApprovedModel" --copilot-max-ai-credits "$ApprovedCredits" --copilot-max-findings 10
```

The existing process on port 3000 must be stopped/restarted by its owner to load
new code and options. Source edits are not hot-reloaded. The LOCAL Word manifest
still points to port 3000; the separate AI-disabled browser verification instance
on port 3001 does not change that manifest or replace the existing service.

The server permits at most 10 findings, one review at a time, 30 seconds per
finding and 60 seconds of AI work plus bounded SDK cleanup. The approved credit
allowance is divided into SDK session thresholds, not a hard account spending
cap. Account billing controls remain separate. No automatic retry or budget
increase is performed. A cleanup failure blocks further Copilot reviews until
the local server is restarted; deterministic review remains available.

Each review also requires the unchecked-by-default task-pane control. All
deterministic findings remain visible, and both ERROR and FORMATTING start
highlighted for Copilot. Limits and failures do not discard findings. The pane
shows requested/reported model identity, actual model classifications and request
counts, observed token/cache/reasoning usage, and unknown measurements explicitly.
The credit allowance is not actual consumption; dollar cost remains unknown.

The backend call runs outside the Word context. Before adding markers, the pane
re-reads table values and source lines; a changed snapshot pauses cell actions
and requires a new review. The browser request has a 180-second deadline.
Aborting that request is not proof that server inference was cancelled; the
server's own deadline and abort/cleanup controls are authoritative.

Return to deterministic-only mode by unchecking the control, or restart the
server without Copilot options to disable it for every request. No credentials
need to be deleted to disable the feature.

Actual Word-host upload, navigation and highlighting still need a synthetic
end-to-end check. The standalone browser loads the task pane but has no Word
runtime; the mock browser harness did not complete startup. Offline workflow
and rendered-component tests are not a substitute for this host check. Fresh
credential verification, a future approved generation smoke test, and reviewed
accuracy evaluation also remain pending.
