import React from "react";

const CLASSIFICATION_STYLES = {
  ERROR: { bg: "#fef2f2", color: "#dc2626", label: "Error" },
  FORMATTING: { bg: "#f5f5f5", color: "#737373", label: "Formatting" },
};

// Build a concise one-liner for the sidebar (no duplication with Word comment)
const buildSidebarMessage = (finding) => {
  if (finding.target_value_original && finding.source_value_original) {
    const t = finding.target_value_original.slice(0, 40);
    const s = finding.source_value_original.slice(0, 40);
    return `"${t}" → "${s}"`;
  }
  if (finding.source_value_original) {
    return `Expected: "${finding.source_value_original.slice(0, 60)}"`;
  }
  if (finding.target_value_original) {
    return `"${finding.target_value_original.slice(0, 60)}" — not in source`;
  }
  // Fallback to message but trim the redundant prefix
  const msg = (finding.message || "").replace(/^(Numeric|Text|Percentage)\s+mismatch:\s*/i, "");
  return msg.slice(0, 80);
};

const FindingRow = ({ finding, decision = "pending", onDecision, decisionsDisabled, sourceFile, wordActionsDisabled }) => {
  const loc = finding.target_location || {};
  const isClickable = !wordActionsDisabled && loc.table_index != null && loc.row != null && loc.col != null;

  const handleClick = async () => {
    if (!isClickable) return;

    try {
      await Word.run(async (context) => {
        const tables = context.document.body.tables;
        tables.load("items");
        await context.sync();

        if (loc.table_index >= tables.items.length) return;

        const table = tables.items[loc.table_index];
        const cell = table.getCell(loc.row, loc.col);
        cell.body.getRange().select();
        await context.sync();
      });
    } catch (error) {
      console.error("Navigation failed:", error);
    }
  };

  const locator = loc.row != null && loc.col != null ? `Row ${loc.row + 1}, column ${loc.col + 1}` : "";

  const classification = finding.ai_classification;
  const classStyle = classification ? CLASSIFICATION_STYLES[classification] : null;

  return (
    <article className={`finding-row decision-${decision}`}>
      <div className="finding-row-top">
        {classStyle && (
          <span
            className="ai-badge"
            style={{ background: classStyle.bg, color: classStyle.color }}
          >
            {classStyle.label}
          </span>
        )}
        <span className="finding-cat">{finding.category.replace(/_/g, " ")}</span>
        {locator && <span className="finding-loc">{locator}</span>}
      </div>
      <div className="finding-message">{finding.message || buildSidebarMessage(finding)}</div>
      <dl className="finding-values">
        <div><dt>CSR value</dt><dd>{finding.target_value_original ?? "Not available"}</dd></div>
        <div><dt>Source value</dt><dd>{finding.source_value_original ?? "Not available"}</dd></div>
      </dl>
      {finding.explanation && <details className="finding-evidence"><summary>Evidence</summary><p>{finding.explanation}</p></details>}
      {sourceFile && /\.pdf$/i.test(sourceFile) && (
        <a className="source-link" href={`/quality_review_agent/api/source-file?name=${encodeURIComponent(sourceFile)}`} target="_blank" rel="noreferrer">
          {sourceFile}{finding.source_location?.row != null ? ` | extracted row ${finding.source_location.row + 1}, column ${finding.source_location.col + 1}` : ""}
        </a>
      )}
      <div className="finding-row-actions">
        <label>Review decision
          <select aria-label={`Review decision ${finding.finding_id}`} value={decision} disabled={decisionsDisabled}
            onChange={(event) => onDecision?.(finding, event.target.value)}>
            <option value="pending">Pending review</option>
            <option value="confirmed">Confirmed discrepancy</option>
            <option value="acceptable">Acceptable difference</option>
          </select>
        </label>
        {isClickable && <button className="review-command" onClick={handleClick}>Go to Word cell</button>}
      </div>
    </article>
  );
};

export default FindingRow;
