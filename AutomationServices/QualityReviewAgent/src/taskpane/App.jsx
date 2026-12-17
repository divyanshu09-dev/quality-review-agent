import { useCallback, useEffect, useRef, useState } from "react";
import StatusBar from "./components/StatusBar";
import ConfigPanel from "./components/ConfigPanel";
import ResultsPanel from "./components/ResultsPanel";
import AuthFooter from "./components/AuthFooter";
import WordReviewPanel from "./components/WordReviewPanel";
import useQrAuth from "./auth/useQrAuth";
import { api, refresh } from "./auth/qrAuth";
import { aiReason, runReview, runUploadedReview, uploadSourceBatches } from "./review";

const COMMENT_TAG = "CSR-QR";
const HIGHLIGHT_SHADING = "#F4A340";
const HIGHLIGHT_FALLBACK = "DarkYellow";
const LEGACY_COMMENT_RE = /^\[(CRITICAL|ERROR|WARNING|INFO)\]/;
const SEVERITY_ORDER = { critical: 0, error: 1, warning: 2, info: 3 };
const MAX_SOURCE_SCAN_PARAGRAPHS = 6;

const App = () => {
  const compatibilityMode = new URLSearchParams(window.location.search).get("workflow") === "compatibility";
  const auth = useQrAuth();
  const [status, setStatus] = useState({ message: "", type: "" });
  const [busy, setBusy] = useState(false);
  const [officeReady, setOfficeReady] = useState(false);
  const [sourceFiles, setSourceFiles] = useState([]);
  const [results, setResults] = useState(null);
  const [activeClassifications, setActiveClassifications] = useState(["ERROR"]);
  const [aiRequested, setAiRequested] = useState(false);
  const [copilotStatus, setCopilotStatus] = useState(null);
  const [csrFile, setCsrFile] = useState(null);
  const reviewController = useRef(null);
  const sourceRequest = useRef(0);

  const say = (message, type = "info") => setStatus({ message, type });

  // ---------------------------------------------------------------------
  // Office bootstrap
  // ---------------------------------------------------------------------

  useEffect(() => {
    refresh().catch((error) => say(error.message, "error"));
    if (!window.Office?.onReady) return;
    Office.onReady((info) => {
      const inWord = info.host === Office.HostType.Word;
      setOfficeReady(inWord);
      if (!inWord) return;
      applyOfficeTheme();
      auth.ensureAuthenticated().catch((error) => {
        console.warn("Automatic SSO startup failed:", error.message);
      });
    });
    // Office.onReady must fire exactly once, on mount.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const applyOfficeTheme = () => {
    try {
      const hex = String(Office.context.officeTheme?.bodyBackgroundColor || "").replace("#", "");
      if (hex.length !== 6) return;
      const luminance =
        parseInt(hex.substr(0, 2), 16) * 0.299 +
        parseInt(hex.substr(2, 2), 16) * 0.587 +
        parseInt(hex.substr(4, 2), 16) * 0.114;
      const dark = luminance < 128;
      document.body.classList.toggle("qr-dark", dark);
      document.documentElement.classList.toggle("qr-boot-dark", dark);
      localStorage.setItem("qr_review_office_dark", dark ? "1" : "0");
    } catch (e) {
      // officeTheme is unavailable on some hosts; the CSS media query covers it.
    }
  };

  // ---------------------------------------------------------------------
  // Source TFL files
  // ---------------------------------------------------------------------

  const loadSourceFiles = useCallback(() => {
    const requestId = ++sourceRequest.current;
    if (!auth.authenticated) {
      setSourceFiles([]);
      return Promise.resolve();
    }
    return api("/api/list-source-files")
      .then((data) => { if (sourceRequest.current === requestId) setSourceFiles(data.files || []); })
      .catch((error) => { if (sourceRequest.current === requestId) say(error.message, "error"); });
  }, [auth.authenticated]);

  useEffect(() => {
    loadSourceFiles();
    return () => { sourceRequest.current++; };
  }, [loadSourceFiles, officeReady]);

  useEffect(() => {
    let current = true;
    setAiRequested(false);
    setCopilotStatus(null);
    if (auth.authenticated && compatibilityMode) {
      api("/api/copilot-status")
        .then((data) => { if (current) setCopilotStatus(data); })
        .catch(() => { if (current) setCopilotStatus({ available: false, reason: "unavailable" }); });
    }
    return () => { current = false; };
  }, [auth.authenticated, compatibilityMode]);

  useEffect(() => () => reviewController.current?.abort(), []);

  const handleUploadSources = async (fileList) => {
    if (!fileList || fileList.length === 0) return;

    setBusy(true);
    setResults(null);
    say(`Uploading ${fileList.length} file(s)…`);
    try {
      const data = await uploadSourceBatches(fileList,
        (body) => api("/api/upload-source-files", { method: "POST", body }),
        (done, total) => say(`Uploading source PDFs: ${done} / ${total}`));
      setSourceFiles(data.files || []);
      const rejected = data.rejected || [];
      say(
        `Uploaded ${(data.saved || []).length} file(s).` +
          (rejected.length ? ` Skipped: ${rejected.join("; ")}` : ""),
        rejected.length ? "error" : "success"
      );
    } catch (error) {
      say(error.message, "error");
    } finally {
      await loadSourceFiles();
      setBusy(false);
    }
  };

  const handleDeleteSource = async (name) => {
    setBusy(true);
    setResults(null);
    try {
      const data = await api("/api/delete-source-file", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ name }),
      });
      setSourceFiles(data.files || []);
      say(`Removed ${name}.`);
    } catch (error) {
      say(error.message, "error");
    } finally {
      setBusy(false);
    }
  };

  const handleClearSources = async () => {
    if (!window.confirm("Remove all uploaded source files from this review set?")) return;
    setBusy(true);
    setResults(null);
    try {
      const data = await api("/api/clear-source-files", { method: "POST" });
      setSourceFiles(data.files || []);
      say(`Removed ${data.removed} file(s).`);
    } catch (error) {
      say(error.message, "error");
    } finally {
      setBusy(false);
    }
  };

  // ---------------------------------------------------------------------
  // Word helpers
  // ---------------------------------------------------------------------

  const commentsSupported = () => {
    try {
      return Office.context.requirements.isSetSupported("WordApi", "1.4");
    } catch (e) {
      return false;
    }
  };

  /** Track changes turns every shading edit into a revision; pause it around
   *  our highlighting and restore whatever the author had set. */
  const withoutTracking = async (context, fn) => {
    let original = null;
    try {
      context.document.load("changeTrackingMode");
      await context.sync();
      original = context.document.changeTrackingMode;
      context.document.changeTrackingMode = "Off";
      await context.sync();
    } catch (e) {
      console.warn("Could not disable change tracking:", e.message);
    }
    try {
      return await fn();
    } finally {
      if (original != null) {
        try {
          context.document.changeTrackingMode = original;
          await context.sync();
        } catch (e) {
          /* best effort restore */
        }
      }
    }
  };

  const clearAddinComments = async (context) => {
    if (!commentsSupported()) return;
    try {
      const comments = context.document.body.getComments();
      comments.load("items/content");
      await context.sync();

      let removed = 0;
      for (const comment of comments.items) {
        const content = comment.content || "";
        if (content.startsWith(COMMENT_TAG) || LEGACY_COMMENT_RE.test(content)) {
          comment.delete();
          removed++;
        }
      }
      if (removed > 0) await context.sync();
    } catch (e) {
      console.warn("Could not clear previous add-in comments:", e.message);
    }
  };

  const tryInsertComment = (range, text) => {
    try {
      if (commentsSupported()) range.insertComment(text);
    } catch (e) {
      console.warn("Comment insertion not available:", e.message);
    }
  };

  /** The "Source: ..." caption sits in a paragraph just after the table. */
  const findSourceLine = async (context, table) => {
    try {
      const paragraphs = table.getRange("After").paragraphs;
      paragraphs.load("items/text");
      await context.sync();

      const limit = Math.min(paragraphs.items.length, MAX_SOURCE_SCAN_PARAGRAPHS);
      for (let i = 0; i < limit; i++) {
        const text = paragraphs.items[i].text || "";
        if (/\bSources?\s*:/i.test(text)) return text.trim();
      }
    } catch (e) {
      console.warn("Could not scan for source line:", e.message);
    }
    return "";
  };

  const readTables = async (context) => {
    const tables = context.document.body.tables;
    tables.load("items");
    await context.sync();
    const payload = [];
    for (let index = 0; index < tables.items.length; index++) {
      const table = tables.items[index];
      table.load("values");
      await context.sync();
      payload.push({ tableIndex: index, values: table.values, sourceLine: await findSourceLine(context, table) });
    }
    return { tables, payload };
  };

  const buildComment = (finding) => {
    const category = String(finding.category || "")
      .replace(/_/g, " ")
      .replace(/\b\w/g, (c) => c.toUpperCase());

    const lines = [COMMENT_TAG, `Type: ${category}`];
    if (finding.target_value_original) lines.push(`Target: ${finding.target_value_original}`);
    if (finding.source_value_original) lines.push(`Source: ${finding.source_value_original}`);
    if (finding.source_reference) lines.push(`Table: ${finding.source_reference}`);
    return lines.join("\n");
  };

  const highlightCell = async (context, table, row, col, comment) => {
    try {
      const cell = table.getCell(row, col);
      cell.load("body");
      await context.sync();
      cell.shadingColor = HIGHLIGHT_SHADING;
      tryInsertComment(cell.body.getRange(), comment);
      await context.sync();
      return true;
    } catch (e) {
      console.warn(`Cell highlight failed at (${row},${col}):`, e.message);
      return false;
    }
  };

  const highlightBySearch = async (context, table, text, comment) => {
    try {
      const matches = table.getRange().search(String(text).slice(0, 120), { matchCase: true });
      matches.load("items");
      await context.sync();
      if (matches.items.length === 0) return false;

      const match = matches.items[0];
      const parentCell = match.parentTableCellOrNullObject;
      parentCell.load("isNullObject");
      await context.sync();

      if (!parentCell.isNullObject) {
        parentCell.shadingColor = HIGHLIGHT_SHADING;
      } else {
        match.font.highlightColor = HIGHLIGHT_FALLBACK;
      }
      tryInsertComment(match, comment);
      await context.sync();
      return true;
    } catch (e) {
      console.warn("Search highlight failed:", e.message);
      return false;
    }
  };

  const highlightFindings = async (context, tables, findings, classFilter) => {
    let highlighted = 0;

    await withoutTracking(context, async () => {
      for (const finding of findings) {
        if (!classFilter.includes(finding.ai_classification || "ERROR")) continue;

        const loc = finding.target_location;
        if (!loc || loc.table_index == null || loc.table_index >= tables.items.length) continue;

        const table = tables.items[loc.table_index];
        const comment = buildComment(finding);

        let done = false;
        if (loc.row != null && loc.col != null) {
          done = await highlightCell(context, table, loc.row, loc.col, comment);
        }
        if (!done && finding.target_value_original) {
          done = await highlightBySearch(context, table, finding.target_value_original, comment);
        }
        if (done) highlighted++;
      }
    });

    return highlighted;
  };

  const clearFindingHighlights = async (context, tables, findings) => {
    await withoutTracking(context, async () => {
      for (const finding of findings) {
        const loc = finding.target_location;
        if (!loc || loc.table_index == null || loc.table_index >= tables.items.length) continue;
        if (loc.row == null || loc.col == null) continue;
        try {
          tables.items[loc.table_index].getCell(loc.row, loc.col).shadingColor = "";
          await context.sync();
        } catch (e) {
          /* cell may not exist */
        }
      }
    });
  };

  // ---------------------------------------------------------------------
  // Actions
  // ---------------------------------------------------------------------

  const handleDismissInWord = async (finding) => {
    if (busy || results?.document_stale || !officeReady) return;
    const loc = finding.target_location;
    if (!loc || loc.table_index == null) return;

    try {
      await Word.run(async (context) => {
        const tables = context.document.body.tables;
        tables.load("items");
        await context.sync();

        await clearFindingHighlights(context, tables, [finding]);

        if (commentsSupported() && finding.target_value_original) {
          try {
            const comments = context.document.body.getComments();
            comments.load("items/content");
            await context.sync();
            const needle = finding.target_value_original.slice(0, 30);
            for (const comment of comments.items) {
              const content = comment.content || "";
              if (content.startsWith(COMMENT_TAG) && content.includes(needle)) {
                comment.delete();
                break;
              }
            }
            await context.sync();
          } catch (e) {
            /* comments not available */
          }
        }
      });
    } catch (e) {
      console.warn("Dismiss in Word failed:", e.message);
    }
  };

  const handleClassificationToggle = async (classification) => {
    if (busy || results?.document_stale || !officeReady) return;
    const isActive = activeClassifications.includes(classification);
    const next = isActive
      ? activeClassifications.filter((c) => c !== classification)
      : [...activeClassifications, classification];
    setActiveClassifications(next);

    const affected = (results?.findings || []).filter(
      (f) => (f.ai_classification || "ERROR") === classification && f.category !== "source_resolution"
    );
    if (affected.length === 0) return;

    setBusy(true);
    try {
      await Word.run(async (context) => {
        const tables = context.document.body.tables;
        tables.load("items");
        await context.sync();

        if (isActive) {
          await clearFindingHighlights(context, tables, affected);
        } else {
          await highlightFindings(context, tables, affected, [classification]);
        }
      });
    } catch (e) {
      console.warn("Classification toggle failed:", e.message);
    } finally {
      setBusy(false);
    }
  };

  const handleValidate = async () => {
    if (reviewController.current || !officeReady) return;
    if (!auth.authenticated) {
      say("Please sign in first.", "error");
      return;
    }

    const controller = new AbortController();
    reviewController.current = controller;
    const deadline = window.setTimeout(() => controller.abort(), 180000);
    setBusy(true);
    setResults(null);
    say("Reading document tables...");

    try {
      const review = await runReview({
        runWord: (callback) => Word.run(callback),
        readTables,
        analyze: (payload, signal) => {
          say(`Reviewing ${payload.tables.length} table(s)${payload.ai_requested ? " with Copilot requested" : ""}...`);
          return api("/api/analyze-tables", {
            method: "POST", headers: { "Content-Type": "application/json" },
            body: JSON.stringify(payload), signal,
          });
        },
        prepareMarkers: clearAddinComments,
        highlight: highlightFindings,
        aiRequested: aiRequested && copilotStatus?.available === true,
        classifications: activeClassifications,
        signal: controller.signal,
      });
      setActiveClassifications(review.classifications);
      setResults(review.result);
      const total = review.result.summary?.findings_total ?? 0;
      if (review.result.document_stale) {
        say("Document changed during review. Results retained; rerun validation before marking cells.", "error");
      } else {
        say(`Done. ${total} finding(s); ${review.highlighted} highlighted in the document.`, total === 0 ? "success" : "info");
      }
    } catch (error) {
      say(error.name === "AbortError"
        ? "Review request timed out. Server AI work may still be finishing within its own deadline."
        : error.message || "Validation failed.", "error");
    } finally {
      window.clearTimeout(deadline);
      reviewController.current = null;
      setBusy(false);
    }
  };

  const handleReviewUpload = async () => {
    if (reviewController.current || !auth.authenticated || !csrFile) return;
    const controller = new AbortController();
    reviewController.current = controller;
    const deadline = window.setTimeout(() => controller.abort(), 180000);
    setBusy(true);
    setResults(null);
    say(`Reviewing ${csrFile.name}...`);
    try {
      const result = await runUploadedReview({
        document: csrFile, aiRequested: aiRequested && copilotStatus?.available === true,
        signal: controller.signal,
        analyze: (body, signal) => api("/api/analyze-document", { method: "POST", body, signal }),
      });
      setActiveClassifications(["ERROR", "FORMATTING"]);
      setResults(result);
      say(`${result.summary?.findings_total || 0} findings. ${result.summary?.cells_compared || 0} / ${result.summary?.cells_total || 0} cells compared.`, "info");
    } catch (error) {
      say(error.name === "AbortError" ? "Review request timed out. Server work may still be finishing." : error.message, "error");
    } finally {
      window.clearTimeout(deadline);
      reviewController.current = null;
      setBusy(false);
    }
  };

  const locked = busy || !auth.authenticated;

  if (!compatibilityMode) {
    return <div id="app">
      <header><h1>CSR Quality Reviewer</h1><p className="subtitle">AI-primary Word review</p></header>
      <WordReviewPanel api={api} files={sourceFiles} locked={locked} authenticated={auth.authenticated} officeReady={officeReady}
        onUpload={handleUploadSources} onDeleteSource={handleDeleteSource} onClearSources={handleClearSources} />
      <StatusBar status={status} /><AuthFooter auth={auth} />
      <footer className="addin-footer"><img src="/quality_review_agent/assets/RSQ_Innovation_Logo.png" alt="RSQ Innovation" className="footer-logo" />
      </footer>
    </div>;
  }

  return (
    <div id="app">
      <header>
        <h1>CSR Quality Reviewer</h1>
        <p className="subtitle">{officeReady ? "Word document review" : "CSR / TFL review"}</p>
      </header>

      <ConfigPanel
        files={sourceFiles}
        disabled={locked}
        onUpload={handleUploadSources}
        onDelete={handleDeleteSource}
        onClearAll={handleClearSources}
        authenticated={auth.authenticated}
      />

      <section className="document-control" aria-label="CSR document">
        <label htmlFor="csr-document">Accepted CSR document</label>
        <input id="csr-document" type="file" accept=".docx" disabled={locked}
          onChange={(event) => { setCsrFile(event.target.files?.[0] || null); setResults(null); }} />
        {csrFile && <span className="config-hint">{csrFile.name}</span>}
      </section>

      <section className="copilot-control" aria-label="Copilot options">
        <label className="toggle-option">
          <input type="checkbox" checked={aiRequested}
            disabled={locked || !copilotStatus?.available}
            onChange={(event) => setAiRequested(event.target.checked)}
            aria-describedby="copilot-readiness" />
          <span>Copilot classification</span>
        </label>
        <div id="copilot-readiness" className="config-hint" role="status">
          {copilotStatus ? aiReason(copilotStatus.reason) : auth.authenticated ? "Checking local configuration..." : "Sign-in required"}
        </div>
        {copilotStatus?.available && (
          <div className="config-hint">
            {copilotStatus.model} | {copilotStatus.max_findings} findings maximum | {copilotStatus.max_ai_credits} credit allowance
          </div>
        )}
      </section>

      <div className="action-row">
        <button className="primary-btn" onClick={handleReviewUpload}
          disabled={locked || sourceFiles.length === 0 || !csrFile}>
          {busy ? "Working..." : "Review uploaded CSR"}
        </button>
      </div>

      <StatusBar status={status} />

      {results && (
        <ResultsPanel
          results={results}
          severityOrder={SEVERITY_ORDER}
          onDismissInWord={handleDismissInWord}
          activeClassifications={activeClassifications}
          onClassificationToggle={handleClassificationToggle}
          wordActionsDisabled={busy || results.document_stale || !officeReady || results.review_origin === "uploaded_docx"}
        />
      )}

      <AuthFooter auth={auth} />

      <footer className="addin-footer">
        <img
          src="/quality_review_agent/assets/RSQ_Innovation_Logo.png"
          alt="RSQ Innovation"
          className="footer-logo"
        />
      </footer>
    </div>
  );
};

export default App;
