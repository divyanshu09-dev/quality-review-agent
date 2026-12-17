import React, { useState } from "react";

const CoverageGapBanner = ({ gaps }) => {
  const [expanded, setExpanded] = useState(false);
  const tablesWithGaps = [...new Set(gaps.map((f) => f.object_id).filter(Boolean))];

  return (
    <div className="coverage-banner">
      <div
        className="coverage-header"
        onClick={() => setExpanded(!expanded)}
        role="button"
        tabIndex={0}
      >
        <span className="coverage-toggle">{expanded ? "▾" : "▸"}</span>
        <strong>{tablesWithGaps.length} table(s)</strong>
        <span> — no Source: reference found</span>
      </div>
      {expanded && (
        <ul className="coverage-list-expanded">
          {tablesWithGaps.map((t) => (
            <li key={t}>{t}</li>
          ))}
        </ul>
      )}
    </div>
  );
};

export default CoverageGapBanner;
