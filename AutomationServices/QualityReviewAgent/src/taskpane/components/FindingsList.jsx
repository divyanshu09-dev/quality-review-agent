import React from "react";
import FindingRow from "./FindingRow";

const FindingsList = ({ findings, severityOrder, activeClassifications, wordActionsDisabled, decisions = {}, onDecision, decisionsDisabled, sourceFiles = {} }) => {

  // Group findings by object_id
  const byObject = new Map();
  for (const f of findings) {
    const key = f.object_id || "document";
    if (!byObject.has(key)) byObject.set(key, []);
    byObject.get(key).push(f);
  }

  return (
    <>
      {Array.from(byObject.entries()).map(([objectId, objectFindings]) => {
        // Sort by severity within group
        objectFindings.sort((a, b) => (severityOrder[a.severity] ?? 9) - (severityOrder[b.severity] ?? 9));

        const ref = objectFindings.find((f) => f.source_reference)?.source_reference;
        const sectionTitle = ref ? `${objectId} — ${ref}` : objectId;

        return (
          <div key={objectId}>
            <div className="results-section-title">{sectionTitle}</div>
            {objectFindings.map((finding, idx) => (
              <FindingRow
                key={finding.finding_id || idx}
                finding={finding}
                decision={decisions[finding.finding_id] || "pending"}
                onDecision={onDecision}
                decisionsDisabled={decisionsDisabled}
                sourceFile={sourceFiles[finding.source_reference] || finding.source_location?.description}
                isHighlighted={activeClassifications.includes(finding.ai_classification || "ERROR")}
                wordActionsDisabled={wordActionsDisabled}
              />
            ))}
          </div>
        );
      })}
    </>
  );
};

export default FindingsList;
