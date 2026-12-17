import { useEffect, useRef, useState } from "react";
import { ArrowLeft, ArrowRight, Eye, FileSearch, Highlighter, Link, MessageSquarePlus, Pause, Play, RefreshCw, Square, Trash2, X } from "lucide-react";
import ConfigPanel from "./ConfigPanel";
import { aiReason } from "../review.js";
import { annotateWordFindings, captureWordSnapshot, createReviewClient, emptyFindingsMessage, REVIEW_BUILD, selectWordEvidence, snapshotMatches, wordCapabilities } from "../wordReview.js";

const ACTIVE = new Set(["queued", "running", "pausing", "cancelling"]);
const TABS = ["Sources", "Review", "Findings", "Coverage", "History"];
const humanize = (value) => String(value || "Unknown").replaceAll("_", " ");
const evidenceUrl = (jobId, source, full = false) => `/quality_review_agent/api/review-jobs/${encodeURIComponent(jobId)}/evidence?${new URLSearchParams({
  asset_id: source.asset_id, page: source.page_index, ...(full ? { format: "pdf" } : { span_id: source.span_id }),
})}`;

function readinessReason(reason) {
  return {
    budget_not_initialized: "Testing allowance not initialized",
    usage_unknown: "Usage reconciliation required",
    allowance_exhausted: "Insufficient reserved testing allowance",
    worker_unavailable: "Local review worker unavailable",
    review_exceeds_allowance: "The remaining allowance cannot cover this review's planned scope",
  }[reason] || aiReason(reason);
}

export function AIReviewFinding({ finding, decision, disabled, navigable, markable, annotation, onNavigate, onAnnotate, onEvidence, onDecision }) {
  const [disposition, setDisposition] = useState(decision?.decision || "pending");
  const [rationale, setRationale] = useState(decision?.rationale || "");
  const changed = disposition !== (decision?.decision || "pending") || rationale !== (decision?.rationale || "");
  return <article className={`finding-row pilot-finding decision-${decision?.decision || "pending"}`}>
    <div className="pilot-finding-heading"><strong>{humanize(finding.severity)}: {finding.message}</strong>
      <button className="review-command icon-command" title="Locate reviewed text in Word" aria-label="Locate reviewed text in Word"
        disabled={disabled || !navigable || !finding.anchor?.navigable} onClick={() => onNavigate(finding)}><Eye size={16} aria-hidden="true" /></button>
      <button className="review-command icon-command" title="Add Word comment and highlight" aria-label="Add Word comment and highlight"
        disabled={disabled || !markable || !finding.anchor?.navigable || decision?.decision === "acceptable"}
        onClick={() => onAnnotate(finding)}><MessageSquarePlus size={16} aria-hidden="true" /></button>
    </div>
    <div className="config-hint">{finding.basis === "visual" ? "Visual comparison | " : ""}{humanize(finding.category)} | {finding.target_id}</div>
    {annotation && <p className="config-hint">{annotation.status === "unverified" ? annotation.reason : `Word comment ${annotation.comment_id}`}</p>}
    <dl className="finding-values"><div><dt>{finding.basis === "visual" ? "CSR figure" : "CSR evidence"}</dt><dd>{finding.target_quote || "(empty)"}</dd></div>
      <div><dt>{finding.basis === "visual" ? "Reference locator" : "TFL evidence"}</dt><dd>{finding.source_evidence.map((source) => <div key={`${source.span_id}:${source.quote}`}>
        <blockquote>{source.quote}</blockquote>
        <button className="pilot-evidence-link" onClick={() => onEvidence(source)}>
          <FileSearch size={14} aria-hidden="true" />{source.file_name}, page {source.page_number}
        </button>
      </div>)}</dd></div></dl>
    <p className="finding-message">{finding.explanation}</p>
    <div className="pilot-decision">
      <label>Reviewer decision<select value={disposition} disabled={disabled} onChange={(event) => setDisposition(event.target.value)}>
        <option value="pending">Pending</option><option value="confirmed">Confirmed discrepancy</option><option value="acceptable">Acceptable difference</option>
      </select></label>
      <label>Rationale<textarea value={rationale} maxLength={4000} rows={2} disabled={disabled} onChange={(event) => setRationale(event.target.value)} /></label>
      <button className="review-command" disabled={disabled || !changed} onClick={() => onDecision(finding, disposition, rationale, decision?.version || 0)}>Save decision</button>
    </div>
  </article>;
}

export function ReviewConfirmation({ kind, onConfirm, onCancel }) {
  const dialog = useRef(null);
  const deleting = kind === "delete";
  const title = deleting ? "Delete saved review?" : "Link active document?";
  useEffect(() => { dialog.current.showModal(); }, []);
  return <dialog ref={dialog} className="pilot-source-preview" aria-label={title}
    onCancel={(event) => { event.preventDefault(); onCancel(); }} onClose={onCancel}>
    <strong>{title}</strong>
    <p>{deleting
      ? "Delete this review, its findings, decisions, and unshared retained evidence? Original documents and usage accounting are kept."
      : "Associate this active Word document with the selected review? Identical copies cannot be distinguished by text alone."}</p>
    <div className="review-toolbar">
      <button className="review-command" autoFocus onClick={onCancel}>Cancel</button>
      <button className="review-command" onClick={onConfirm}>
        {deleting ? <Trash2 size={16} aria-hidden="true" /> : <Link size={16} aria-hidden="true" />}
        {deleting ? "Delete review" : "Link document"}
      </button>
    </div>
  </dialog>;
}

export default function WordReviewPanel({ api, files = [], locked = false, authenticated, officeReady, onUpload, onDeleteSource, onClearSources }) {
  const client = useRef(null);
  if (!client.current) client.current = createReviewClient(api, { operationId: () => operation.current?.id });
  const request = client.current;
  const [tab, setTab] = useState("Review");
  const [readiness, setReadiness] = useState(null);
  const [readinessLoading, setReadinessLoading] = useState(true);
  const [readinessError, setReadinessError] = useState("");
  const [historyError, setHistoryError] = useState("");
  const [selectedNames, setSelectedNames] = useState([]);
  const [snapshot, setSnapshot] = useState(null);
  const [scope, setScope] = useState("all");
  const [job, setJob] = useState(null);
  const [history, setHistory] = useState({ reviews: [], total: 0 });
  const [historyOffset, setHistoryOffset] = useState(0);
  const [offset, setOffset] = useState(0);
  const [decisionFilter, setDecisionFilter] = useState("all");
  const [authorized, setAuthorized] = useState(false);
  const [allowPartial, setAllowPartial] = useState(false);
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState("");
  const [trace, setTrace] = useState(null);
  const operation = useRef(null);
  const [preview, setPreview] = useState(null);
  const [previewFailed, setPreviewFailed] = useState(false);
  const [confirmation, setConfirmation] = useState(null);
  const [linked, setLinked] = useState(false);
  const [annotations, setAnnotations] = useState({});
  const capture = useRef(null);
  const creation = useRef(null);
  const previewDialog = useRef(null);
  const capabilities = wordCapabilities();
  const disabled = locked || busy || !authenticated;
  const canRead = officeReady && capabilities.supported;

  async function loadReadiness() {
    setReadinessLoading(true);
    setReadinessError("");
    try {
      const value = await request("/api/review-status");
      setReadiness(value);
      return value;
    } catch (error) {
      setReadiness(null);
      setReadinessError(error.message);
      throw error;
    } finally { setReadinessLoading(false); }
  }

  async function loadHistory(page = historyOffset) {
    setHistoryError("");
    try { setHistory(await request(`/api/review-jobs?offset=${page}`)); }
    catch (error) { setHistoryError(error.message); }
  }

  async function loadJob(id, page = offset, filter = decisionFilter) {
    const value = await request(`/api/review-jobs/${id}?offset=${page}&decision=${filter}`);
    if (page > 0 && page >= value.findings_total) {
      const lastPage = Math.max(0, Math.floor((value.findings_total - 1) / 50) * 50);
      setOffset(lastPage);
      return loadJob(id, lastPage, filter);
    }
    setJob((current) => current?.id === value.id && current.version > value.version ? current : value);
    return value;
  }

  useEffect(() => {
    setSelectedNames((previous) => previous.filter((name) => files.some((file) => file.name === name)));
  }, [files]);

  useEffect(() => {
    if (!authenticated) return;
    let active = true;
    setReadinessLoading(true);
    setReadinessError("");
    request("/api/review-status")
      .then((status) => { if (active) setReadiness(status); })
      .catch((error) => { if (active) { setReadiness(null); setReadinessError(error.message); } })
      .finally(() => { if (active) setReadinessLoading(false); });
    return () => { active = false; };
  }, [authenticated, request]);

  useEffect(() => {
    if (!authenticated) return;
    let active = true;
    setHistoryError("");
    request(`/api/review-jobs?offset=${historyOffset}`)
      .then((reviews) => { if (active) setHistory(reviews); })
      .catch((error) => { if (active) setHistoryError(error.message); });
    return () => { active = false; };
  }, [authenticated, historyOffset, request]);

  useEffect(() => {
    if (preview && tab === "Findings" && previewDialog.current && !previewDialog.current.open) previewDialog.current.showModal();
  }, [preview, tab]);

  useEffect(() => {
    if (!job || !ACTIVE.has(job.status)) return;
    let active = true;
    let timer;
    const poll = async () => {
      try {
        const value = await request(`/api/review-jobs/${job.id}?offset=${offset}&decision=${decisionFilter}`);
        if (active) setJob((current) => current?.id === value.id && current.version > value.version ? current : value);
      } catch (error) { if (active) setNotice(error.message); }
      if (active) timer = window.setTimeout(poll, 2000);
    };
    timer = window.setTimeout(poll, 1000);
    return () => { active = false; window.clearTimeout(timer); };
  }, [job?.id, job?.status, offset, decisionFilter, request]);

  function recordStage(progress) {
    if (!operation.current) return;
    const current = operation.current;
    const step = { stage: progress.stage, milliseconds: Date.now() - current.started_at };
    for (const name of ["tables", "paragraphs", "notes", "pictures", "characters", "pass"]) {
      if (Number.isFinite(progress[name])) step[name] = progress[name];
    }
    operation.current = { ...current, stage: step.stage, steps: [...current.steps, step].slice(-30) };
    setTrace(operation.current);
  }

  async function perform(action) {
    if (disabled || operation.current) return;
    operation.current = { id: crypto.randomUUID(), started_at: Date.now(), stage: "starting_operation", status: "running", steps: [] };
    setTrace(operation.current);
    setBusy(true);
    setNotice("");
    try {
      await action();
      setTrace({ ...operation.current, status: "completed" });
    } catch (error) {
      const stage = error.stage || operation.current.stage;
      setTrace({ ...operation.current, stage, status: "failed", code: error.code || "operation_failed",
        request_id: error.requestId, endpoint: error.endpoint, http_status: error.status });
      setNotice(`${humanize(stage)}: ${error.message || "The review operation failed."}`);
    } finally { operation.current = null; setBusy(false); }
  }

  async function readActive() {
    return captureWordSnapshot({ runWord: (callback) => Word.run(callback), onProgress: recordStage });
  }

  async function prepareCapture({ keepAuthorization = false } = {}) {
    const current = await readActive();
    recordStage({ stage: "validating_capture" });
    const prepared = await request("/api/review-snapshot", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(current) });
    capture.current = current;
    creation.current = null;
    setSnapshot(prepared);
    setScope("all");
    setJob(null);
    setAnnotations({});
    setLinked(true);
    if (!keepAuthorization) { setAuthorized(false); setAllowPartial(false); }
    setPreview(null);
    setOffset(0);
    setDecisionFilter("all");
    setTab("Review");
    if (!prepared.units.some((unit) => unit.status === "captured" && unit.text.trim())) {
      setLinked(false);
      throw Object.assign(new Error("No supported text, tables, notes, or inline figures were captured. Check the extraction issues before review."),
        { code: "no_reviewable_content", stage: "validating_capture" });
    }
    return prepared;
  }

  async function prepareJob(prepared = snapshot, reviewScope = scope) {
    recordStage({ stage: "preparing_references" });
    const key = JSON.stringify([prepared.snapshot_id, reviewScope, [...selectedNames].sort()]);
    if (creation.current?.key !== key) creation.current = { key, id: crypto.randomUUID() };
    const result = await request("/api/review-jobs", { method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ capture: capture.current, source_names: selectedNames, scope: reviewScope, idempotency_key: creation.current.id }) });
    const createdJob = await loadJob(result.id, 0, "all");
    await loadHistory();
    return createdJob;
  }

  async function control(action, targetJob = job, newlyLinked = false) {
    if (action === "start" || action === "resume") {
      if ((!linked && !newlyLinked) || !capture.current || !snapshotMatches(capture.current, await readActive())) {
        setLinked(false);
        throw new Error("Link and recheck the active Word document before starting AI review.");
      }
      const status = await loadReadiness();
      if (!status.available) throw new Error(readinessReason(status.reason));
    }
    recordStage({ stage: action === "start" || action === "resume" ? "starting_ai_review" : `${action}_review` });
    try {
      await request(`/api/review-jobs/${targetJob.id}/control`, { method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ action, version: targetJob.version, ai_requested: authorized, allow_partial: allowPartial }) });
    } finally { await loadJob(targetJob.id); }
    await loadReadiness();
  }

  async function submitReview() {
    if (!authorized) throw new Error("Authorize remote AI review before submitting.");
    if (job) {
      await control(job.status === "prepared" ? "start" : "resume");
      setTab("Findings");
      return;
    }
    if (!selectedNames.length) throw new Error("Select at least one reference PDF.");
    recordStage({ stage: "checking_ai_configuration" });
    const status = await loadReadiness();
    if (!status.available) throw new Error(readinessReason(status.reason));
    const prepared = snapshot || await prepareCapture({ keepAuthorization: true });
    const createdJob = await prepareJob(prepared, snapshot ? scope : "all");
    await control("start", createdJob, true);
    setTab("Findings");
  }

  async function linkDocument() {
    const current = await readActive();
    const prepared = await request("/api/review-snapshot", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(current) });
    if (job.annotation_hash ? prepared.annotation_hash !== job.annotation_hash : prepared.snapshot_id !== job.snapshot_id) {
      setLinked(false);
      throw new Error("The active document differs from this review. Capture a new review snapshot.");
    }
    capture.current = current;
    setLinked(true);
  }

  async function validateCapture(current) {
    const prepared = await request("/api/review-snapshot", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(current) });
    return job.annotation_hash ? prepared.annotation_hash === job.annotation_hash : prepared.snapshot_id === job.snapshot_id;
  }

  async function markFindings(finding) {
    const targets = [];
    if (finding) targets.push(finding);
    else {
      let page = 0;
      let total;
      do {
        const result = await request(`/api/review-jobs/${job.id}?offset=${page}&decision=all`);
        targets.push(...result.findings.filter((item) => result.decisions?.[item.finding_id]?.decision !== "acceptable"));
        total = result.findings_total;
        page += 50;
      } while (page < total);
    }
    try {
      const result = await annotateWordFindings({ runWord: (callback) => Word.run(callback), capture: capture.current,
        reviewId: job.id, findings: targets, validateCapture });
      capture.current = result.capture;
      setAnnotations((previous) => ({ ...previous, ...Object.fromEntries(result.results.map((item) => [item.finding_id, item])) }));
      const count = (status) => result.results.filter((item) => item.status === status).length;
      setNotice(`${count("marked")} comments added; ${count("existing")} already present; ${count("unverified")} locations not marked.`);
    } catch (error) { setLinked(false); throw error; }
  }

  async function openReview(id) {
    capture.current = null;
    setLinked(false);
    setAuthorized(false);
    setAllowPartial(false);
    setSnapshot(null);
    setAnnotations({});
    setPreview(null);
    setOffset(0);
    setDecisionFilter("all");
    await loadJob(id, 0, "all");
    setTab("Findings");
  }

  async function removeReview() {
    await request(`/api/review-jobs/${job.id}`, { method: "DELETE" });
    setJob(null);
    setSnapshot(null);
    capture.current = null;
    setLinked(false);
    setPreview(null);
    await loadHistory();
    setTab("History");
  }

  const budget = readiness?.budget;
  const tableUnits = snapshot?.units.filter((unit) => unit.kind === "table") || [];
  const figureUnits = snapshot?.units.filter((unit) => unit.kind === "figure") || [];
  const counts = job?.coverage?.counts;
  const findingTotal = job?.findings_total || 0;
  const hasCapturedEvidence = !snapshot || snapshot.units.some((unit) => unit.status === "captured" && unit.text.trim());
  const readyToStart = !job || ["prepared", "paused", "budget_paused"].includes(job.status);
  const startBlocker = !canRead ? "Word connection required" : !readyToStart ? "Capture a new review to submit again" :
    !hasCapturedEvidence ? "No supported evidence captured" :
    !job && !selectedNames.length ? "Select reference PDFs" : job && !linked ? "Link the active document" :
      readinessLoading ? "Checking AI connection" : readinessError ? "AI connection failed" :
        !readiness?.available ? readinessReason(readiness?.reason) : !authorized ? "Remote AI authorization required" : "";
  const reportedModels = [...new Set((job?.work || []).flatMap((item) => item.provenance?.reported_models || []))];

  return <section className="word-review" aria-label="AI-primary Word review">
    <div className="pilot-banner"><strong>Unvalidated pilot</strong><span>AI findings require reviewer judgment</span></div>
    <nav className="review-tabs" aria-label="Review views">{TABS.map((name) => <button key={name} type="button"
      aria-current={tab === name ? "page" : undefined} aria-selected={tab === name} onClick={() => {
        setTab(name); if (name === "History" && authenticated) perform(() => loadHistory());
      }}>{name}{name === "Findings" && job ? ` (${job.findings_all ?? findingTotal})` : ""}</button>)}</nav>
    {notice && <p className="pilot-notice" role="alert">{notice}</p>}
    {busy && trace && <p className="pilot-readiness" role="status">{humanize(trace.stage)}...</p>}
    {!officeReady && <p className="config-required">Word is not connected. Capture and document navigation are unavailable.</p>}
    {officeReady && !capabilities.supported && <p className="config-required">WordApi 1.5 is required. This Word host cannot provide complete review evidence.</p>}
    <details className="pilot-accounting"><summary>Connection and capture details</summary>
      <dl className="ai-details"><dt>Server</dt><dd>{globalThis.location?.origin || "Not connected"}</dd>
        <dt>Task-pane build</dt><dd>{REVIEW_BUILD}</dd><dt>Backend build</dt><dd>{readiness?.build || "Unknown"}</dd>
        <dt>Word</dt><dd>{officeReady ? capabilities.supported ? "Connected" : "Unsupported Word API" : "Not connected"}</dd>
        <dt>AI authentication</dt><dd>{readiness?.authentication || "Unverified"}</dd>
        <dt>Last validated AI request</dt><dd>{readiness?.last_successful_request_at ? new Date(readiness.last_successful_request_at).toLocaleString() : "None reported"}</dd>
        {trace && <><dt>Operation</dt><dd>{trace.id}</dd><dt>Last stage</dt><dd>{humanize(trace.stage)} | {trace.status}</dd>
          {trace.code && <><dt>Error</dt><dd>{trace.code}</dd></>}
          {trace.request_id && <><dt>Request</dt><dd>{trace.request_id}</dd></>}
          {trace.endpoint && <><dt>Endpoint</dt><dd>{trace.endpoint}</dd></>}
          {trace.http_status && <><dt>HTTP status</dt><dd>{trace.http_status}</dd></>}</>}
      </dl>
      {trace?.steps.map((step, index) => <p className="config-hint" key={index}>{humanize(step.stage)} | {(step.milliseconds / 1000).toFixed(1)}s
        {step.tables != null && ` | ${step.tables} tables, ${step.paragraphs} paragraphs, ${step.notes} notes, ${step.pictures} pictures`}</p>)}
    </details>

    {tab === "Sources" && <section aria-label="Source selection">
      <label className="pilot-select-all"><input type="checkbox" disabled={disabled || !files.length}
        checked={files.length > 0 && selectedNames.length === files.length}
        onChange={(event) => setSelectedNames(event.target.checked ? files.map((file) => file.name) : [])} />All uploaded PDFs</label>
      <p className="config-hint">{selectedNames.length} selected for the next review</p>
      <ConfigPanel files={files} disabled={disabled} authenticated={authenticated} onUpload={onUpload}
        onDelete={onDeleteSource} onClearAll={onClearSources} selectedNames={selectedNames}
        onSelect={(name, selected) => setSelectedNames((previous) => selected ? [...new Set([...previous, name])] : previous.filter((item) => item !== name))} />
    </section>}

    {tab === "Review" && <section className="pilot-section" aria-label="Review setup">
      <label className="pilot-authorization"><input type="checkbox" checked={authorized} disabled={disabled || !readyToStart}
        onChange={(event) => setAuthorized(event.target.checked)} />Authorize remote AI review of this document and selected references</label>
      <label className="pilot-authorization"><input type="checkbox" checked={allowPartial} disabled={disabled || !readyToStart}
        onChange={(event) => setAllowPartial(event.target.checked)} />Allow partial coverage within the remaining allowance</label>
      <div className="review-toolbar"><button className="primary-btn" disabled={disabled || !!startBlocker}
        title={startBlocker || "Review with AI"} onClick={() => perform(submitReview)}><Play size={16} aria-hidden="true" />
        {busy ? "Working..." : job && ["paused", "budget_paused"].includes(job.status) ? "Resume AI review" : "Review with AI"}</button></div>
      {startBlocker && <p className="config-required">{startBlocker}</p>}
      <div className="review-toolbar"><button className="review-command" disabled={disabled || !canRead}
        onClick={() => perform(prepareCapture)}><RefreshCw size={16} aria-hidden="true" />{job ? "Capture new review" : "Capture active document"}</button>
        <span className="config-hint">Proposed final text</span></div>
      <div className="review-toolbar"><span className="config-hint">{selectedNames.length} of {files.length} reference PDF(s) selected</span>
        <button className="review-command" disabled={disabled} onClick={() => setTab("Sources")}><FileSearch size={16} aria-hidden="true" />Select references</button></div>
      {snapshot && !job && <>
        <dl className="ai-details"><dt>Tables</dt><dd>{tableUnits.length}</dd><dt>Evidence units</dt><dd>{snapshot.units.length}</dd>
          <dt>Extraction issues</dt><dd>{snapshot.issues.length}</dd></dl>
        {snapshot.issues.length > 0 && <p className="pilot-notice">{snapshot.issues.map(humanize).join("; ")}</p>}
        <label className="pilot-field">Scope<select value={scope} disabled={disabled} onChange={(event) => setScope(event.target.value)}>
          <option value="all">Whole document</option>{tableUnits.map((unit, index) => <option key={unit.unit_id} value={unit.unit_id} disabled={unit.status !== "captured"}>
            Table {index + 1}: {unit.text.slice(0, 100)}</option>)}
          {figureUnits.map((unit, index) => <option key={unit.unit_id} value={unit.unit_id} disabled={unit.status !== "captured"}>
            Figure {index + 1}: {unit.text.slice(0, 100)}</option>)}
        </select></label>
      </>}
      <div className="pilot-readiness" role="status">{readinessLoading ? "Checking AI connection" : readinessError ? "Unable to retrieve AI configuration" : readinessReason(readiness?.reason)}</div>
      {readinessError && <p className="pilot-notice" role="alert">{readinessError}</p>}
      <dl className="ai-details"><dt>Model</dt><dd>{readiness?.model || (readiness ? "Not configured" : "Unknown")}</dd>
        <dt>Reserved / allowance</dt><dd>{budget?.allowance_credits != null ? `${budget.reserved_credits} / ${budget.allowance_credits} credits` : readiness ? "Not initialized" : "Unknown"}</dd>
        <dt>Per-call soft threshold</dt><dd>{readiness?.session_allowance_credits != null ? `${readiness.session_allowance_credits} credits` : "Unknown"}</dd>
        <dt>Actual billed cost</dt><dd>Unknown</dd></dl>
      <button className="review-command icon-command" title="Refresh AI readiness" aria-label="Refresh AI readiness" disabled={disabled}
        onClick={() => perform(loadReadiness)}><RefreshCw size={16} aria-hidden="true" /></button>
    </section>}

    {job && tab !== "Sources" && tab !== "History" && <section className="pilot-job" aria-label="Current review">
      <div className="pilot-job-heading"><strong>{humanize(job.status)}</strong><span>{job.id.slice(0, 8)}</span></div>
      <p className="pilot-readiness" role="status">{humanize(job.stage || job.status)}</p>
      {job.capture_inventory && <div className="config-hint">Captured: {Object.entries(job.capture_inventory).map(([kind, count]) => `${count} ${kind}`).join(" | ")}</div>}
      {job.preparation && <p className="config-hint">Reference PDFs prepared: {job.preparation.completed} / {job.preparation.total}
        {job.preparation.failed > 0 && ` | ${job.preparation.failed} failed`}</p>}
      {job.plan?.calls_upper_bound != null && <dl className="ai-details"><dt>Planned AI calls</dt><dd>Up to {job.plan.calls_upper_bound}</dd>
        <dt>Remaining reservation estimate</dt><dd>Up to {job.plan.remaining_reservation_upper_bound} credits</dd>
        <dt>Review groups</dt><dd>{job.plan.groups}</dd><dt>Partial coverage</dt><dd>{job.plan.allow_partial ? "Authorized" : "Not authorized"}</dd></dl>}
      <div className="config-hint">{job.work_completed} / {job.work_total} stages complete | Evidence retained until deletion</div>
      <details className="pilot-accounting"><summary>Model and accounting</summary>
        <dl className="ai-details"><dt>Requested model</dt><dd>{job.model || "Not configured"}</dd>
          <dt>Reported model</dt><dd>{reportedModels.join(", ") || "Not reported"}</dd><dt>Actual billed cost</dt><dd>Unknown</dd></dl>
        {job.usage?.map((entry, index) => <div className="config-hint" key={index}>
          Request {index + 1}: {humanize(entry.state)} | {entry.reserved_credits} credits reserved |
          {" "}{entry.reported.input_tokens ?? "Unknown"} input / {entry.reported.output_tokens ?? "Unknown"} output tokens
        </div>)}
        {job.sources?.map((source) => <div className="config-hint" key={source.asset_id} title={source.asset_id}>
          {source.file_name} | retained version {source.asset_id.slice(0, 12)}
        </div>)}
      </details>
      <progress value={job.work_completed} max={Math.max(1, job.work_total)} aria-label="Review stages completed" />
      {job.reason && <p className="pilot-notice" role="alert">{job.reason === "review_exceeds_allowance"
        ? "No further AI calls were started: this scope exceeds the remaining allowance. Select a smaller scope in a new review, or explicitly authorize partial coverage before resuming."
        : humanize(job.reason)}</p>}
      {job.work?.filter((item) => item.reason).map((item) => <p className="pilot-notice" key={item.id}>
        {humanize(item.stage)}: {humanize(item.reason)}{item.validation_error && `: ${item.validation_error}`}</p>)}
      {counts && <div className="pilot-counts">{Object.entries(counts).map(([name, count]) => <span key={name}><strong>{count}</strong> {humanize(name)}</span>)}</div>}
      {!linked && <button className="review-command" disabled={disabled || !canRead} onClick={() => setConfirmation({ kind: "link", reviewId: job.id })}><Link size={16} aria-hidden="true" />Link active document</button>}
      {tab !== "Review" && ["prepared", "paused", "budget_paused"].includes(job.status) && <label className="pilot-authorization"><input type="checkbox" checked={authorized}
        disabled={disabled} onChange={(event) => setAuthorized(event.target.checked)} />Authorize remote AI review of this snapshot and selected TFL evidence</label>}
      {tab !== "Review" && ["prepared", "paused", "budget_paused"].includes(job.status) && <label className="pilot-authorization"><input type="checkbox" checked={allowPartial}
        disabled={disabled} onChange={(event) => setAllowPartial(event.target.checked)} />Allow partial coverage within the remaining allowance</label>}
      <div className="review-toolbar">
        {tab !== "Review" && ["prepared", "paused", "budget_paused"].includes(job.status) && <button className="primary-btn" disabled={disabled || !authorized || !readiness?.available || !linked || !canRead}
          onClick={() => perform(() => control(job.status === "prepared" ? "start" : "resume"))}><Play size={16} aria-hidden="true" />{job.status === "prepared" ? "Start AI review" : "Resume AI review"}</button>}
        {["queued", "running"].includes(job.status) && <button className="review-command" disabled={disabled} onClick={() => perform(() => control("pause"))}><Pause size={16} aria-hidden="true" />Pause</button>}
        {!["completed", "partial", "cancelled", "cancelling"].includes(job.status) && <button className="review-command" disabled={disabled} onClick={() => perform(() => control("cancel"))}><Square size={16} aria-hidden="true" />Cancel</button>}
        <button className="review-command icon-command" disabled={disabled} title="Refresh review" aria-label="Refresh review" onClick={() => perform(() => loadJob(job.id))}><RefreshCw size={16} aria-hidden="true" /></button>
        <button className="review-command icon-command" disabled={disabled || ACTIVE.has(job.status)} title="Delete review" aria-label="Delete review" onClick={() => setConfirmation({ kind: "delete", reviewId: job.id })}><Trash2 size={16} aria-hidden="true" /></button>
      </div>
      {ACTIVE.has(job.status) && <p className="config-hint">The review continues if this pane closes.</p>}
    </section>}

    {tab === "Findings" && <section aria-label="AI findings">
      {!job ? <p className="config-hint">No review selected.</p> : <>
        <div className="review-toolbar"><button className="review-command" disabled={disabled || !linked || !canRead || !capabilities.comments || ACTIVE.has(job.status) || !job.findings_all}
          onClick={() => perform(() => markFindings())}><Highlighter size={16} aria-hidden="true" />Mark all findings in Word</button></div>
        {canRead && !capabilities.comments && <p className="config-required">Word comments are unavailable in this host.</p>}
        <label className="object-filter">Decision<select value={decisionFilter} disabled={disabled} onChange={(event) => {
          const filter = event.target.value;
          perform(async () => { setDecisionFilter(filter); setOffset(0); await loadJob(job.id, 0, filter); });
        }}><option value="all">All findings</option><option value="pending">Pending</option>
          <option value="confirmed">Confirmed discrepancy</option><option value="acceptable">Acceptable difference</option></select></label>
        {!job.findings?.length && <p className="config-hint" role="status">{emptyFindingsMessage(job, decisionFilter)}</p>}
        {job.findings?.map((finding) => <AIReviewFinding key={`${job.id}:${finding.finding_id}:${job.decisions?.[finding.finding_id]?.version || 0}`}
          finding={finding} decision={job.decisions?.[finding.finding_id]} disabled={disabled} navigable={linked && canRead}
          markable={linked && canRead && capabilities.comments && !ACTIVE.has(job.status)} annotation={annotations[finding.finding_id]}
          onAnnotate={(target) => perform(() => markFindings(target))}
          onNavigate={(target) => perform(async () => {
            try {
              const result = await selectWordEvidence({ runWord: (callback) => Word.run(callback), capture: capture.current,
                anchor: target.anchor, quote: target.target_quote, validateCapture });
              capture.current = result.capture;
            }
            catch (error) { setLinked(false); throw error; }
          })}
          onEvidence={(source) => { setPreview(source); setPreviewFailed(false); }}
          onDecision={(target, decision, rationale, version) => perform(async () => {
            await request(`/api/review-jobs/${job.id}/decisions`, { method: "POST", headers: { "Content-Type": "application/json" },
              body: JSON.stringify({ finding_id: target.finding_id, decision, rationale, version }) });
            await loadJob(job.id);
          })} />)}
        {findingTotal > 50 && <div className="review-pagination">
          <button className="review-command icon-command" aria-label="Previous findings" title="Previous findings" disabled={disabled || !offset}
            onClick={() => perform(async () => { setOffset(offset - 50); await loadJob(job.id, offset - 50); })}><ArrowLeft size={16} aria-hidden="true" /></button>
          <span>{offset + 1}-{Math.min(offset + 50, findingTotal)} of {findingTotal}</span>
          <button className="review-command icon-command" aria-label="Next findings" title="Next findings" disabled={disabled || offset + 50 >= findingTotal}
            onClick={() => perform(async () => { setOffset(offset + 50); await loadJob(job.id, offset + 50); })}><ArrowRight size={16} aria-hidden="true" /></button>
        </div>}
      </>}
    </section>}

    {confirmation && confirmation.reviewId === job?.id && <ReviewConfirmation kind={confirmation.kind}
      onCancel={() => setConfirmation(null)} onConfirm={() => {
        setConfirmation(null);
        perform(confirmation.kind === "link" ? linkDocument : removeReview);
      }} />}

    {preview && job && tab === "Findings" && <dialog ref={previewDialog} className="pilot-source-preview" aria-label="Source evidence preview" onClose={() => setPreview(null)}>
      <div className="pilot-job-heading"><strong>{preview.file_name}, page {preview.page_number}</strong>
        <button className="review-command icon-command" title="Close source preview" aria-label="Close source preview" onClick={() => previewDialog.current.close()}><X size={16} aria-hidden="true" /></button></div>
      <blockquote>{preview.quote}</blockquote>
      {previewFailed ? <p role="alert">Page preview unavailable. The exact source quote remains above.</p> :
        <img src={evidenceUrl(job.id, preview)} style={{ aspectRatio: `${preview.page_width || 612} / ${preview.page_height || 792}` }}
          alt={`${preview.file_name}, page ${preview.page_number}, cited evidence outlined`} onError={() => setPreviewFailed(true)} />}
      <a className="source-link" href={evidenceUrl(job.id, preview, true)} target="_blank" rel="noreferrer">Open retained source PDF</a>
    </dialog>}

    {tab === "Coverage" && <section aria-label="Review coverage">
      <p className="config-hint">AI-assessed units are not clinically verified.</p>
      {job?.issues?.length > 0 && <p className="pilot-notice">{job.issues.map(humanize).join("; ")}</p>}
      <div className="coverage-scroll"><table className="coverage-table"><thead><tr><th>Evidence</th><th>Status</th><th>Reason</th></tr></thead>
        <tbody>{job?.coverage?.units?.map((unit) => <tr key={unit.unit_id}><td>{unit.unit_id}<br />{humanize(unit.kind)}</td>
          <td>{humanize(unit.status)}</td><td>{humanize(unit.reason || "") === "Unknown" ? "" : humanize(unit.reason)}</td></tr>)}</tbody></table></div>
      {job?.work?.filter((item) => item.reason).map((item) => <p className="pilot-notice" key={item.id}>{humanize(item.stage)}: {humanize(item.reason)}
        {item.validation_error && `: ${item.validation_error}`}</p>)}
      {job?.work?.filter((item) => item.mapping).map((item) => <details className="pilot-mapping" key={item.id}>
        <summary>Source mapping: {humanize(item.mapping.status)}</summary><p>{item.mapping.explanation}</p>
        {item.mapping.selections.map((selection) => <p key={selection.asset_id}>
          {job.sources.find((source) => source.asset_id === selection.asset_id)?.file_name || selection.asset_id}
          {": pages "}{selection.page_indices.map((index) => index + 1).join(", ")}
        </p>)}
      </details>)}
    </section>}

    {tab === "History" && <section aria-label="Saved reviews">
      {historyError && <p className="pilot-notice" role="alert">{historyError}</p>}
      <button className="review-command icon-command" title="Refresh saved reviews" aria-label="Refresh saved reviews" disabled={disabled}
        onClick={() => perform(() => loadHistory())}><RefreshCw size={16} aria-hidden="true" /></button>
      {!historyError && !history.reviews.length && <p className="config-hint">No saved reviews.</p>}
      <ul className="pilot-history">{history.reviews.map((review) => <li key={review.id}>
        <button className="pilot-history-link" disabled={disabled} onClick={() => perform(() => openReview(review.id))}>{review.title}</button>
        <div className="config-hint">{humanize(review.status)} | {new Date(review.created_at).toLocaleString()} | {review.id.slice(0, 8)}</div>
      </li>)}</ul>
      {history.total > 50 && <div className="review-pagination">
        <button className="review-command icon-command" title="Previous reviews" aria-label="Previous reviews" disabled={disabled || !historyOffset}
          onClick={() => setHistoryOffset(historyOffset - 50)}><ArrowLeft size={16} aria-hidden="true" /></button>
        <span>{historyOffset + 1}-{Math.min(historyOffset + 50, history.total)} of {history.total}</span>
        <button className="review-command icon-command" title="Next reviews" aria-label="Next reviews" disabled={disabled || historyOffset + 50 >= history.total}
          onClick={() => setHistoryOffset(historyOffset + 50)}><ArrowRight size={16} aria-hidden="true" /></button>
      </div>}
    </section>}
  </section>;
}