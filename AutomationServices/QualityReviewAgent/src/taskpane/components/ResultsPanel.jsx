import React, { useState } from "react";
import ResultsSummary from "./ResultsSummary";
import FindingsList from "./FindingsList";
import { aiReason, findingsCsv, formatUsage } from "../review";

const CLASSIFICATION_OPTIONS = [
  { key: "ERROR", label: "Errors", color: "#dc2626" },
  { key: "FORMATTING", label: "Formatting", color: "#737373" },
];

const ResultsPanel = ({ results, severityOrder, onDismissInWord, activeClassifications, onClassificationToggle, wordActionsDisabled }) => {
  const [decisions, setDecisions] = useState({});
  const [view, setView] = useState("differences");
  const [objectFilter, setObjectFilter] = useState("");
  const [page, setPage] = useState(0);
  const unverified = new Set(["source_resolution", "alignment_issue", "extraction"]);
  const omissions = new Set(["missing_row", "missing_column"]);
  const groupFor = (finding) => unverified.has(finding.category) ? "unverified" : omissions.has(finding.category) ? "omissions" : "differences";
  const allFindings = results.findings || [];
  const filtered = allFindings.filter((finding) => groupFor(finding) === view && (!objectFilter || finding.object_id === objectFilter));
  const realFindings = filtered.slice(page * 50, page * 50 + 50);
  const sourceFiles = Object.fromEntries((results.source_map || []).map((entry) => [entry.reference, entry.file_name]));
  const details = results.ai_layer_details || {};
  const state = results.ai_layer_status || "disabled";
  const decide = (finding, decision) => {
    setDecisions((current) => ({ ...current, [finding.finding_id]: decision }));
    if (decision === "acceptable" && !wordActionsDisabled) onDismissInWord?.(finding);
  };
  const download = (format) => {
    const content = format === "csv" ? findingsCsv(results, decisions) : JSON.stringify({ ...results, review_decisions: decisions }, null, 2);
    const url = URL.createObjectURL(new Blob([content], { type: format === "csv" ? "text/csv;charset=utf-8" : "application/json" }));
    const link = document.createElement("a");
    link.href = url;
    link.download = `csr-review.${format}`;
    link.click();
    window.setTimeout(() => URL.revokeObjectURL(url), 1000);
  };

  return (
    <div id="results" className="visible">
      <h2>Results</h2>
      <div className="review-toolbar">
        <strong className="review-document-name">{results.document_id}</strong>
        <button type="button" className="review-command" onClick={() => download("csv")}>Export CSV</button>
        <button type="button" className="review-command" onClick={() => download("json")}>Export JSON</button>
      </div>
      <ResultsSummary summary={results.summary} />
      <details className="coverage-details">
        <summary>Table coverage ({results.objects?.length || 0})</summary>
        <div className="coverage-scroll"><table className="coverage-table">
          <thead><tr><th>CSR table</th><th>Comparison</th><th>Cells</th><th>Source</th></tr></thead>
          <tbody>{(results.objects || []).map((object, index) => <tr key={`${object.object_id}-${index}`}>
            <td>{object.title || object.object_id}</td><td>{object.comparison_status || "unverified"}</td>
            <td>{object.cells_compared || 0} / {object.cells_total || 0}</td>
            <td>{object.source_references?.join(", ") || "No citation"}</td>
          </tr>)}</tbody>
        </table></div>
      </details>
      <div className="ai-review-status" role="status">
        <strong>{details.provider === "copilot" ? "Copilot" : "AI"}: {state}</strong>
        {details.reason && <span>{aiReason(details.reason)}</span>}
        {details.provider === "copilot" && (
          <details><summary>AI usage and limits</summary>
          <dl className="ai-details">
            <dt>Requested model</dt><dd>{details.model || "Not selected"}</dd>
            <dt>Reported model</dt><dd>{details.reported_models?.length ? details.reported_models.join(", ") : "Unknown"}</dd>
            <dt>Model classified</dt><dd>{results.ai_layer_counts?.model_classified || 0} / {results.findings?.length || 0}</dd>
            <dt>Finding requests</dt><dd>{results.ai_layer_counts?.requests ?? 0}</dd>
            <dt>Eligible findings</dt><dd>{details.eligible_findings ?? "Unknown"}</dd>
            <dt>No AI needed</dt><dd>{details.skipped_findings ?? "Unknown"}</dd>
            <dt>Input tokens</dt><dd>{formatUsage(details.usage?.input_tokens)}</dd>
            <dt>Output tokens</dt><dd>{formatUsage(details.usage?.output_tokens)}</dd>
            <dt>Cache read tokens</dt><dd>{formatUsage(details.usage?.cache_read_tokens)}</dd>
            <dt>Cache write tokens</dt><dd>{formatUsage(details.usage?.cache_write_tokens)}</dd>
            <dt>Reasoning tokens</dt><dd>{formatUsage(details.usage?.reasoning_tokens)}</dd>
            <dt>API calls</dt><dd>{formatUsage(details.usage?.api_calls)}</dd>
            <dt>Reported nano-AIU</dt><dd>{formatUsage(details.usage?.reported_nano_aiu)}</dd>
            <dt>Credit allowance</dt><dd>{details.max_ai_credits ?? "Not approved"}</dd>
            <dt>Actual cost</dt><dd>Unknown</dd>
            <dt>AI elapsed time</dt><dd>{details.elapsed_seconds == null ? "Unknown" : `${details.elapsed_seconds.toFixed(1)} s`}</dd>
          </dl>
          </details>
        )}
      </div>
      {results.document_stale && <div className="config-required" role="alert">Document changed during review. Cell actions paused until validation is rerun.</div>}
      {results.ai_layer_active && (
        <>
          <div className="classification-toggles">
            <span className="toggles-label">Highlight:</span>
            {CLASSIFICATION_OPTIONS.map(({ key, label, color }) => (
              <label key={key} className="toggle-option">
                <input
                  type="checkbox"
                  checked={activeClassifications.includes(key)}
                  disabled={wordActionsDisabled}
                  onChange={() => onClassificationToggle(key)}
                />
                <span className="toggle-dot" style={{ background: color }}></span>
                <span className="toggle-text">{label}</span>
              </label>
            ))}
          </div>
        </>
      )}
      <div id="results-list">
        <div className="review-tabs" role="tablist" aria-label="Finding type">
          {[["differences", "Discrepancies"], ["unverified", "Not verified"], ["omissions", "Source omissions"]].map(([key, label]) => (
            <button key={key} type="button" role="tab" aria-selected={view === key}
              onClick={() => { setView(key); setPage(0); }}>
              {label} ({allFindings.filter((finding) => groupFor(finding) === key).length})
            </button>
          ))}
        </div>
        <label className="object-filter">CSR table
          <select value={objectFilter} onChange={(event) => { setObjectFilter(event.target.value); setPage(0); }}>
            <option value="">All tables</option>
            {[...new Set(allFindings.map((finding) => finding.object_id))].map((object) => <option key={object} value={object}>{object || "Document"}</option>)}
          </select>
        </label>
        <div className="findings-counter">{filtered.length} findings; {Object.values(decisions).filter((decision) => decision !== "pending").length} reviewed</div>

        {realFindings.length === 0 ? (
          <p className="message">No findings in this view. Unverified cells are not a clean result.</p>
        ) : (
          <>
            <FindingsList
              findings={realFindings}
              severityOrder={severityOrder}
              onDismissInWord={onDismissInWord}
              activeClassifications={activeClassifications}
              wordActionsDisabled={wordActionsDisabled}
              decisions={decisions}
              onDecision={decide}
              decisionsDisabled={results.document_stale}
              sourceFiles={sourceFiles}
            />
          </>
        )}
        {filtered.length > 50 && <div className="review-pagination">
          <button type="button" className="review-command" disabled={page === 0} onClick={() => setPage(page - 1)}>Previous</button>
          <span>Page {page + 1} of {Math.ceil(filtered.length / 50)}</span>
          <button type="button" className="review-command" disabled={(page + 1) * 50 >= filtered.length} onClick={() => setPage(page + 1)}>Next</button>
        </div>}
      </div>
    </div>
  );
};

export default ResultsPanel;
