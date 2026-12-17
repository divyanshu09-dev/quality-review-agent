const AI_REASONS = {
  server_disabled: "Disabled on server",
  not_requested: "Not requested",
  policy_confirmation_required: "Policy confirmation required",
  fresh_credential_required: "Credential rotation required",
  model_required: "Model selection required",
  credit_approval_required: "Credit approval required",
  configuration_error: "Local configuration unavailable",
  configured_unverified: "Configured; authentication unverified",
  authentication_error: "Authentication failed",
  policy_denied: "Access denied by policy",
  rate_limited: "Rate limit reached",
  budget_exceeded: "Credit or quota limit reached",
  finding_limit: "Finding limit reached",
  input_limit: "Input limit reached",
  timeout: "AI deadline reached",
  not_attempted: "Remaining findings not classified",
  tool_blocked: "Tool request blocked",
  model_mismatch: "Unexpected model blocked",
  invalid_response: "Invalid classification response",
  truncated: "Incomplete classification response",
  cleanup_error: "Runtime cleanup failed",
  request_error: "Copilot request failed",
  busy: "Another AI review is running",
  no_findings: "No findings to classify",
  no_eligible_findings: "No findings require AI interpretation",
  completed: "Classification completed",
};

export const aiReason = (reason) => AI_REASONS[reason] || "Copilot unavailable";

export const formatUsage = (usage) => {
  if (usage?.observed_total == null) return "Unknown";
  const total = usage.observed_total.toLocaleString();
  return usage.unknown_requests > 0 ? `${total} observed; ${usage.unknown_requests} request(s) unknown` : total;
};

export async function runReview({ runWord, readTables, analyze, prepareMarkers, highlight, aiRequested = false, classifications, signal }) {
  const checkAborted = () => {
    if (signal?.aborted) {
      const error = new Error("Review request timed out");
      error.name = "AbortError";
      throw error;
    }
  };
  checkAborted();
  const payload = await runWord(async (context) => (await readTables(context)).payload);
  if (!payload.length) throw new Error("No tables found in this document.");
  const snapshot = JSON.stringify(payload);
  checkAborted();
  const result = await analyze({ tables: payload, max_findings_per_object: 0, ai_requested: aiRequested === true }, signal);
  checkAborted();
  const nextClassifications = result.ai_layer_details?.provider === "copilot"
    ? ["ERROR", "FORMATTING"] : classifications;
  const markers = await runWord(async (context) => {
    const current = await readTables(context);
    checkAborted();
    if (JSON.stringify(current.payload) !== snapshot) return { stale: true, highlighted: 0 };
    await prepareMarkers(context);
    const highlighted = await highlight(context, current.tables, result.findings || [], nextClassifications);
    return { stale: false, highlighted };
  });
  return { result: { ...result, document_stale: markers.stale }, classifications: nextClassifications, highlighted: markers.highlighted };
}

export async function uploadSourceBatches(files, upload, onProgress = () => {}) {
  const sources = Array.from(files).filter((file) => /\.pdf$/i.test(file.name));
  if (!sources.length) throw new Error("No PDF source files selected.");
  const names = sources.map((file) => file.name.toLowerCase().replace(/[^a-z0-9._-]/g, "_"));
  if (new Set(names).size !== names.length) throw new Error("Duplicate source filenames detected. Select one study folder.");
  if (sources.some((file) => file.size > 40 * 1024 * 1024)) throw new Error("A source PDF exceeds the 40MB file limit.");
  const saved = [];
  const rejected = [];
  let result = {};
  for (let offset = 0; offset < sources.length; offset += 10) {
    const body = new FormData();
    sources.slice(offset, offset + 10).forEach((file) => body.append("files", file));
    result = await upload(body);
    saved.push(...(result.saved || []));
    rejected.push(...(result.rejected || []));
    onProgress(Math.min(offset + 10, sources.length), sources.length);
  }
  return { ...result, saved, rejected };
}

export async function runUploadedReview({ document, analyze, aiRequested = false, signal }) {
  if (!document || !/\.docx$/i.test(document.name)) throw new Error("Select an accepted CSR DOCX file.");
  if (document.size > 40 * 1024 * 1024) throw new Error("CSR exceeds the 40MB file limit.");
  const body = new FormData();
  body.append("document", document);
  body.append("ai_requested", String(aiRequested === true));
  return analyze(body, signal);
}

export function findingsCsv(results, decisions = {}) {
  const headers = ["Finding ID", "Table", "Category", "Severity", "Review decision", "AI classification", "CSR row", "CSR column", "CSR value", "Source reference", "Source file", "Source row", "Source column", "Source value", "Message", "Evidence"];
  const coordinate = (value) => value == null ? "" : value + 1;
  const rows = (results.findings || []).map((finding) => [
    finding.finding_id, finding.object_id, finding.category, finding.severity,
    decisions[finding.finding_id] || "pending", finding.ai_classification || "Not classified",
    coordinate(finding.target_location?.row), coordinate(finding.target_location?.col), finding.target_value_original,
    finding.source_reference, finding.source_location?.description,
    coordinate(finding.source_location?.row), coordinate(finding.source_location?.col), finding.source_value_original,
    finding.message, finding.explanation,
  ]);
  const quote = (value) => {
    const text = String(value ?? "");
    const safe = /^[\s]*[=+\-@]/.test(text) ? `'${text}` : text;
    return `"${safe.replace(/"/g, '""')}"`;
  };
  return [headers, ...rows].map((row) => row.map(quote).join(",")).join("\r\n");
}