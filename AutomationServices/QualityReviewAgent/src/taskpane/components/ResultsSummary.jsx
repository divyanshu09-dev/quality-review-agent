import React from "react";

const ResultsSummary = ({ summary = {} }) => {
  return (
    <div className="results-summary">
      <div className="summary-metric">
        <span className="summary-value">{summary.findings_total}</span>
        <span className="summary-label">findings</span>
      </div>
      <div className="summary-metric">
        <span className="summary-value">{summary.objects_discovered}</span>
        <span className="summary-label">table structures</span>
      </div>
      <div className="summary-metric">
        <span className="summary-value">{summary.cells_compared ?? 0} / {summary.cells_total ?? 0}</span>
        <span className="summary-label">cells compared</span>
      </div>
      <div className="summary-metric">
        <span className="summary-value">{summary.objects_unverified ?? 0}</span>
        <span className="summary-label">unverified tables</span>
      </div>
    </div>
  );
};

export default ResultsSummary;
