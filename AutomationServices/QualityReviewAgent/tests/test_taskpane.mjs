import assert from "node:assert/strict";
import test from "node:test";
import Module, { createRequire } from "node:module";
import { DOMParser, XMLSerializer } from "@xmldom/xmldom";
import { aiReason, findingsCsv, formatUsage, runReview, runUploadedReview, uploadSourceBatches } from "../src/taskpane/review.js";
import { annotateWordFindings, captureWordSnapshot, createReviewClient, emptyFindingsMessage, findingComment, readWordEvidence, REVIEW_API_VERSION, REVIEW_BUILD, selectWordEvidence, snapshotDifferences, snapshotMatches, wordCapabilities } from "../src/taskpane/wordReview.js";

globalThis.DOMParser = DOMParser;
globalThis.XMLSerializer = XMLSerializer;
const require = createRequire(import.meta.url);
const React = require("react");
const { renderToStaticMarkup } = require("react-dom/server");
const { transformFileSync } = require("@babel/core");
const previousJsxLoader = Module._extensions[".jsx"];
let ResultsPanel;
let WordReviewPanel;
let AIReviewFinding;
let ReviewConfirmation;
try {
  Module._extensions[".jsx"] = (componentModule, filename) => {
    const transformed = transformFileSync(filename, {
      babelrc: false, configFile: false,
      presets: [[require.resolve("@babel/preset-env"), { targets: { node: "current" }, modules: "commonjs" }],
        [require.resolve("@babel/preset-react"), { runtime: "automatic" }]],
    });
    componentModule._compile(transformed.code, filename);
  };
  ResultsPanel = require("../src/taskpane/components/ResultsPanel.jsx").default;
  ({ default: WordReviewPanel, AIReviewFinding, ReviewConfirmation } = require("../src/taskpane/components/WordReviewPanel.jsx"));
} finally {
  if (previousJsxLoader) Module._extensions[".jsx"] = previousJsxLoader;
  else delete Module._extensions[".jsx"];
}

const snapshot = [{ tableIndex: 0, values: [["Synthetic", "12"]], sourceLine: "Source: Table 1" }];

test("Word review client acquires CSRF before mutations and never starts AI implicitly", async () => {
  const calls = [];
  const client = createReviewClient(async (path, options) => {
    calls.push({ path, options });
    return path === "/api/review-status" ? { csrf_token: "synthetic-token", api_version: REVIEW_API_VERSION, build: REVIEW_BUILD } : { status: "prepared" };
  });
  await client("/api/review-jobs", { method: "POST", body: "{}" });
  assert.equal(calls.length, 2);
  assert.equal(calls[0].path, "/api/review-status");
  assert.equal(calls[1].options.headers["X-CSRFToken"], "synthetic-token");
  assert.equal(calls[1].options.headers["X-QR-Client-Build"], REVIEW_BUILD);
  assert.equal(calls.some((call) => call.path.includes("/control")), false);
  const unavailable = createReviewClient(async () => ({ api_version: REVIEW_API_VERSION, build: REVIEW_BUILD }));
  await assert.rejects(unavailable("/api/review-jobs", { method: "DELETE" }), /security token/);
});

test("Word pilot has no CSR upload and blocks capture outside a Word host", () => {
  const html = renderToStaticMarkup(React.createElement(WordReviewPanel, { api: async () => ({}), authenticated: true, officeReady: false }));
  assert.ok(html.includes("Unvalidated pilot"));
  assert.ok(html.includes("Word is not connected"));
  assert.ok(html.includes("Capture active document</button>"));
  assert.ok(html.includes("History") && html.includes("Coverage"));
  assert.ok(!html.includes(".docx") && !html.includes("Copilot classification"));
  assert.match(html, /disabled=""[^>]*><svg[^]*?Capture active document/);
  assert.ok(html.includes("Review with AI</button>"));
  assert.ok(html.includes("Select references</button>"));
  assert.ok(!html.includes("Not configured") && !html.includes("Not initialized"));
});

for (const kind of ["link", "delete"]) {
  test(`Word ${kind} confirmation stays inside the pane and requires an explicit choice`, () => {
    const html = renderToStaticMarkup(React.createElement(ReviewConfirmation, {
      kind, onConfirm: () => assert.fail("No implicit confirmation"), onCancel: () => {},
    }));
    assert.match(html, /<dialog[^>]+aria-label=/);
    assert.match(html, /autofocus=""[^>]*>Cancel<\/button>/);
    assert.ok(html.includes(kind === "link" ? "Identical copies cannot be distinguished" : "Original documents and usage accounting are kept"));
    assert.ok(html.includes(kind === "link" ? "Link document" : "Delete review"));
  });
}

test("review connection errors include the endpoint and manifest recovery", async () => {
  const request = createReviewClient(async () => { throw new Error("Request failed (404)"); });
  await assert.rejects(request("/api/review-status"), /review-status.*manifest/);
  await assert.rejects(request("/api/review-jobs"), /review-jobs.*manifest/);
});

test("review client preserves structured errors and rejects incompatible builds before mutation", async () => {
  const calls = [];
  const incompatible = createReviewClient(async (path) => { calls.push(path); return { csrf_token: "never-forwarded" }; });
  await assert.rejects(incompatible("/api/review-jobs", { method: "POST" }), (error) => error.code === "incompatible_server");
  assert.deepEqual(calls, ["/api/review-status"]);
  const failing = createReviewClient(async () => { throw Object.assign(new Error("Not ready"), { status: 409, code: "worker_unavailable", requestId: "safe-id" }); });
  await assert.rejects(failing("/api/review-status"), (error) => error.code === "worker_unavailable" && error.status === 409 && error.requestId === "safe-id");
});

test("review request timeout does not retry or discard uncertain submission status", async () => {
  let calls = 0;
  let signal;
  const request = createReviewClient(async (path, options) => {
    calls++;
    signal = options.signal;
    return new Promise(() => {});
  }, { timeoutMs: 5 });
  await assert.rejects(request("/api/review-jobs"), (error) => error.code === "request_timeout" && /History/.test(error.message) && !!error.requestId);
  assert.equal(calls, 1);
  assert.equal(signal.aborted, true);
});

test("only immutable reference preparation receives the longer bounded deadline", async () => {
  const original = globalThis.setTimeout;
  const deadlines = [];
  globalThis.setTimeout = (callback, milliseconds, ...args) => {
    deadlines.push(milliseconds);
    return original(callback, milliseconds, ...args);
  };
  try {
    const request = createReviewClient(async (path) => path === "/api/review-status"
      ? { csrf_token: "synthetic-token", api_version: REVIEW_API_VERSION, build: REVIEW_BUILD } : {},
    { timeoutMs: 50, preparationTimeoutMs: 500 });
    await request("/api/review-jobs", { method: "POST", body: "{}" });
    await request("/api/review-jobs");
    await request("/api/review-jobs/example/control", { method: "POST", body: "{}" });
    assert.deepEqual(deadlines, [50, 500, 50, 50]);
  } finally { globalThis.setTimeout = original; }
});

test("shared API rejects malformed success responses and preserves structured server errors", async () => {
  const saved = { window: globalThis.window, fetch: globalThis.fetch, BroadcastChannel: globalThis.BroadcastChannel };
  try {
    globalThis.window = { addEventListener: () => {} };
    globalThis.BroadcastChannel = undefined;
    const { api } = await import("../src/taskpane/auth/qrAuth.js");
    globalThis.fetch = async () => ({ status: 200, json: async () => { throw new Error("not JSON"); } });
    await assert.rejects(api("/api/review-status"), (error) => error.code === "invalid_server_response");
    globalThis.fetch = async () => ({ status: 409, ok: false, headers: new Headers(), json: async () =>
      ({ error: "Not ready", code: "allowance_exhausted", request_id: "trace-id" }) });
    await assert.rejects(api("/api/review-status"), (error) => error.status === 409 && error.code === "allowance_exhausted" && error.requestId === "trace-id");
  } finally { Object.assign(globalThis, saved); }
});

test("AI finding shows exact escaped evidence and disables unlinked Word navigation", () => {
  const html = renderToStaticMarkup(React.createElement(AIReviewFinding, {
    finding: { severity: "error", category: "numeric", target_id: "cell-1", target_quote: "12", message: "Mean differs",
      explanation: "Synthetic <script>alert(1)</script>", anchor: { navigable: true },
      source_evidence: [{ span_id: "span-1", quote: "Mean 10", file_name: "Synthetic.pdf", page_number: 2 }] },
    navigable: false, disabled: false,
  }));
  assert.ok(html.includes("Mean 10") && html.includes("page 2") && html.includes("CSR evidence"));
  assert.ok(html.includes("&lt;script&gt;") && !html.includes("<script>"));
  assert.match(html, /aria-label="Locate reviewed text in Word" disabled=""/);
  assert.ok(html.includes("Save decision"));
});

test("visual findings distinguish observed pixels from verbatim reference locators", () => {
  const html = renderToStaticMarkup(React.createElement(AIReviewFinding, {
    finding: { basis: "visual", severity: "error", category: "figure", target_id: "figure-0", target_quote: "Figure 1",
      message: "Series label differs", explanation: "The labelled image panels differ.", source_evidence: [] },
  }));
  assert.ok(html.includes("Visual comparison") && html.includes("CSR figure") && html.includes("Reference locator"));
});

function setup({ changed = snapshot, provider, aiRequested = false, signal } = {}) {
  let depth = 0;
  let reads = 0;
  const events = [];
  const findings = [{ finding_id: "F-0001", ai_classification: "FORMATTING" }];
  const options = {
    aiRequested, signal, classifications: ["ERROR"],
    runWord: async (callback) => {
      depth++;
      try { return await callback({}); } finally { depth--; }
    },
    readTables: async () => ({ payload: reads++ === 0 ? structuredClone(snapshot) : changed, tables: [] }),
    analyze: async (payload) => {
      assert.equal(depth, 0, "Network call must be outside a Word context");
      events.push(payload);
      return { findings, ai_layer_details: { provider } };
    },
    prepareMarkers: async () => { events.push("clear"); },
    highlight: async (context, tables, received, classes) => {
      assert.equal(depth, 1);
      assert.equal(received, findings);
      events.push(classes);
      return 1;
    },
  };
  return { options, events, findings };
}

test("default review is deterministic and reacquires Word after the request", async () => {
  const { options, events } = setup();
  const review = await runReview(options);
  assert.equal(events[0].ai_requested, false);
  assert.equal(events[0].max_findings_per_object, 0);
  assert.equal(events[1], "clear");
  assert.deepEqual(events[2], ["ERROR"]);
  assert.equal(review.result.document_stale, false);
});

test("Copilot requires explicit choice and starts with both classes highlighted", async () => {
  const { options, events } = setup({ provider: "copilot", aiRequested: true });
  const review = await runReview(options);
  assert.equal(events[0].ai_requested, true);
  assert.deepEqual(review.classifications, ["ERROR", "FORMATTING"]);
  assert.deepEqual(events[2], ["ERROR", "FORMATTING"]);
});

for (const changed of [[], [{ ...snapshot[0], values: [["Synthetic", "13"]] }], [{ ...snapshot[0], sourceLine: "Source: Table 2" }]]) {
  test(`changed table snapshot blocks all markers: ${JSON.stringify(changed)}`, async () => {
    const { options, events, findings } = setup({ changed });
    const review = await runReview(options);
    assert.equal(review.result.document_stale, true);
    assert.equal(review.highlighted, 0);
    assert.equal(events.length, 1);
    assert.equal(review.result.findings, findings);
  });
}

test("a request aborted during analysis cannot clear or highlight cells", async () => {
  const controller = new AbortController();
  const { options, events } = setup({ signal: controller.signal });
  options.analyze = async () => { controller.abort(); return { findings: [] }; };
  await assert.rejects(runReview(options), { name: "AbortError" });
  assert.deepEqual(events, []);
});

test("empty documents do not send a backend request", async () => {
  const { options, events } = setup();
  options.readTables = async () => ({ payload: [] });
  await assert.rejects(runReview(options), /No tables/);
  assert.deepEqual(events, []);
});

test("unknown and partial usage are never presented as complete zero consumption", () => {
  assert.equal(formatUsage(), "Unknown");
  assert.equal(formatUsage({ observed_total: null }), "Unknown");
  assert.equal(formatUsage({ observed_total: 0, unknown_requests: 0 }), "0");
  assert.equal(formatUsage({ observed_total: 12, unknown_requests: 2 }), "12 observed; 2 request(s) unknown");
  assert.equal(aiReason("configured_unverified"), "Configured; authentication unverified");
  assert.equal(aiReason("PRIVATE_SERVER_EXCEPTION"), "Copilot unavailable");
});

function renderResults(status, stale = false) {
  const findings = ["ERROR", "FORMATTING"].map((classification, index) => ({
    finding_id: `F-${index}`, object_id: "table-1", severity: "error", category: "text_mismatch",
    target_value_original: `Synthetic target ${index}`, source_value_original: `Synthetic source ${index}`,
    target_location: { table_index: 0, row: index + 1, col: 1 }, ai_classification: classification,
  }));
  return renderToStaticMarkup(React.createElement(ResultsPanel, {
    results: {
      findings, summary: { findings_total: 2, objects_discovered: 1, sources_resolved: 1, sources_required: 1 },
      ai_layer_status: status, ai_layer_active: ["completed", "partial"].includes(status), document_stale: stale,
      ai_layer_counts: { model_classified: status === "completed" ? 2 : 0 },
      ai_layer_details: { provider: "copilot", model: "synthetic-model", reason: "finding_limit",
        max_ai_credits: 1, usage: { input_tokens: { observed_total: 10, unknown_requests: 1 } } },
    },
    severityOrder: { error: 0 }, activeClassifications: ["ERROR", "FORMATTING"],
    wordActionsDisabled: stale,
  }));
}

for (const status of ["disabled", "unavailable", "completed", "partial", "failed"]) {
  test(`result panel renders ${status}, all findings, and honest usage`, () => {
    const html = renderResults(status);
    assert.ok(html.includes(`Copilot: ${status}`));
    assert.ok(html.includes("synthetic-model"));
    assert.ok(html.includes("Synthetic target 0") && html.includes("Synthetic target 1"));
    assert.ok(html.includes("10 observed; 1 request(s) unknown"));
    assert.ok(html.includes("Actual cost</dt><dd>Unknown"));
    assert.ok(!html.includes('class="finding-row suppressed'));
  });
}

test("stale result panel disables cell navigation, dismissals, and highlight toggles", () => {
  const html = renderResults("completed", true);
  assert.ok(html.includes("Document changed during review"));
  assert.ok(!html.includes("finding-row clickable"));
  assert.equal((html.match(/<select[^>]*aria-label="Review decision[^>]*disabled=""/g) || []).length, 2);
  assert.equal((html.match(/<input[^>]*type="checkbox"[^>]*disabled=""/g) || []).length, 2);
});

test("large source folders upload in batches without uploading CSR documents", async () => {
  const files = Array.from({ length: 23 }, (_, index) => new File(["synthetic"], `Table ${index}.pdf`));
  files.push(new File(["not a source"], "accepted.docx"));
  const batches = [];
  const result = await uploadSourceBatches(files, async (body) => {
    const names = body.getAll("files").map((file) => file.name);
    batches.push(names.length);
    return { saved: names, files: names };
  });
  assert.deepEqual(batches, [10, 10, 3]);
  assert.equal(result.saved.length, 23);
});

test("duplicate filenames block mixed-study uploads before any request", async () => {
  const files = [new File(["a"], "Table 1.pdf"), new File(["b"], "Table_1.pdf")];
  await assert.rejects(uploadSourceBatches(files, () => assert.fail("Unexpected upload")), /Duplicate/);
});

test("browser review is independent of Word and requires explicit AI choice", async () => {
  const document = new File(["synthetic"], "accepted.docx");
  const result = await runUploadedReview({ document, analyze: async (body) => {
    assert.equal(body.get("ai_requested"), "false");
    assert.equal(body.get("document").name, "accepted.docx");
    return { success: true };
  } });
  assert.equal(result.success, true);
});

test("CSV preserves evidence and decisions and neutralizes spreadsheet formulas", () => {
  const csv = findingsCsv({ findings: [{
    finding_id: "F-1", target_value_original: '=HYPERLINK("example")', source_value_original: "12,345",
    target_location: { row: 0, col: 1 }, explanation: "line one\nline two",
  }] }, { "F-1": "confirmed" });
  assert.ok(csv.includes('"confirmed"'));
  assert.ok(csv.includes('"\'=HYPERLINK(""example"")"'));
  assert.ok(csv.includes('"12,345"'));
  assert.ok(csv.includes('"line one\nline two"'));
});

test("browser review shows coverage, exports, decisions and full source evidence", () => {
  const html = renderResults("disabled");
  assert.ok(html.includes("cells compared") && html.includes("unverified tables"));
  assert.ok(html.includes("Export CSV") && html.includes("Table coverage"));
  assert.ok(html.includes("Confirmed discrepancy") && html.includes("Acceptable difference"));
  assert.ok(html.includes("CSR value") && html.includes("Source value"));
});

const currentSnapshot = {
  schema_version: 1, revision_policy: "proposed_final", body_ooxml: "<document/>",
  current_text: "Current evidence", tables: [{ index: 0, current_text: "12\t20" }],
  paragraphs: [{ index: 0, current_text: "Related narrative" }],
  notes: [{ kind: "footnote", index: 0, current_text: "Safety population", ooxml: "<note/>" }],
};
const supportedWord = { isSetSupported: (name, version) => name === "WordApi" && Number(version) <= 1.5 };

test("Word evidence requires current-text and note support, not temporary highlighting", () => {
  assert.deepEqual(wordCapabilities(supportedWord), { supported: true, comments: true, temporary_highlight: false });
  assert.equal(wordCapabilities({ isSetSupported: () => { throw new Error("Unavailable"); } }).supported, false);
});

test("read-only Word capture reads Current text, full body OOXML, paragraphs and both note kinds", async () => {
  const requests = [];
  const makeRange = (text) => ({
    getReviewedText: (version) => { requests.push(version); return { value: text }; },
    getOoxml: () => ({ value: `<document>${text}</document>` }),
  });
  const collection = (items) => ({ items, load: () => {} });
  const bodyRange = {
    ...makeRange("Inserted, not deleted"),
    footnotes: collection([{ body: { getRange: () => makeRange("Footnote") } }]),
    endnotes: collection([{ body: { getRange: () => makeRange("Endnote") } }]),
  };
  const context = {
    sync: async () => {},
    document: Object.freeze({ body: {
      getRange: () => bodyRange,
      tables: collection([{ getRange: () => makeRange("12\t20") }]),
      paragraphs: collection([{ getRange: () => makeRange("Related narrative") }]),
    } }),
  };
  const result = await readWordEvidence(context);
  assert.equal(result.current_text, "Inserted, not deleted");
  assert.equal(result.body_ooxml, "<document>Inserted, not deleted</document>");
  assert.equal(result.notes.length, 2);
  assert.equal(result.notes[1].kind, "endnote");
  assert.equal(result.tables[0].index, 0);
  assert.equal(result.paragraphs[0].current_text, "Related narrative");
  assert.deepEqual(requests, ["Current", "Current", "Current", "Current", "Current"]);
});

test("consistent Word snapshots capture outside any AI or document-mutation operation", async () => {
  let reads = 0;
  const result = await captureWordSnapshot({
    requirements: supportedWord, runWord: (callback) => callback(Object.freeze({})),
    read: async () => { reads++; return structuredClone(currentSnapshot); },
  });
  assert.equal(reads, 2);
  assert.equal(result.revision_policy, "proposed_final");
  assert.ok(result.captured_at);
  assert.equal(snapshotMatches(result, currentSnapshot), true);
});

test("Word snapshot identity tolerates regenerated serialization identifiers", () => {
  const xml = (identity) => `<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"
    xmlns:w14="http://schemas.microsoft.com/office/word/2010/wordml"
    xmlns:wp="http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing"
    xmlns:wp14="http://schemas.microsoft.com/office/word/2010/wordprocessingDrawing">
    <w:body><w:p w:rsidR="${identity}" w:rsidRDefault="${identity}" w14:paraId="${identity}" w14:textId="${identity}">
    <w:r><w:t>Current evidence</w:t><w:drawing><wp:inline wp14:anchorId="${identity}"
    wp14:editId="${identity}"/></w:drawing></w:r></w:p></w:body></w:document>`;
  const first = { ...currentSnapshot, body_ooxml: xml("12345678") };
  const second = { ...currentSnapshot, body_ooxml: xml("87654321") };
  assert.equal(snapshotMatches(first, second), true);
  assert.equal(snapshotMatches(first, { ...second, body_ooxml: second.body_ooxml.replace("Current evidence", "Changed evidence") }), false);
  assert.equal(snapshotMatches(first, { ...second, body_ooxml: second.body_ooxml.replace("<w:r>", "<w:r><w:rPr><w:b/></w:rPr>") }), false);
  assert.equal(snapshotMatches(first, { ...second, body_ooxml: second.body_ooxml.replace("<w:r>", '<w:ins w:id="1"><w:r>').replace("</w:r>", "</w:r></w:ins>") }), false);
  for (const attribute of ["paraId", "textId"]) {
    const withForeignId = (snapshot, identity) => ({ ...snapshot,
      body_ooxml: snapshot.body_ooxml.replace("<w:body>", `<w:body xmlns:other="urn:synthetic" other:${attribute}="${identity}">`) });
    assert.equal(snapshotMatches(withForeignId(first, "12345678"), withForeignId(second, "87654321")), false);
  }
  assert.equal(snapshotMatches({ ...first, notes: [{ ...currentSnapshot.notes[0], ooxml: first.body_ooxml }] },
    { ...second, notes: [{ ...currentSnapshot.notes[0], ooxml: second.body_ooxml }] }), true);
  const packageXml = (snapshot, reference) => ({ ...snapshot, body_ooxml:
    `<pkg:package xmlns:pkg="http://schemas.microsoft.com/office/2006/xmlPackage"><pkg:part pkg:name="/word/document.xml"><pkg:xmlData>${snapshot.body_ooxml}</pkg:xmlData></pkg:part><pkg:part pkg:name="/word/_rels/document.xml.rels"><pkg:xmlData><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Target="${reference}"/></Relationships></pkg:xmlData></pkg:part></pkg:package>` });
  assert.equal(snapshotMatches(packageXml(first, "media/image1.png"), packageXml(second, "media/image1.png")), true);
  assert.equal(snapshotMatches(packageXml(first, "media/image1.png"), packageXml(second, "media/image2.png")), false);
});

test("Word package identity preserves glossary definitions and linked comments while metadata regenerates", () => {
  const packageXml = (identity, revisionCount) => `<pkg:package xmlns:pkg="http://schemas.microsoft.com/office/2006/xmlPackage"
    xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"
    xmlns:w14="http://schemas.microsoft.com/office/word/2010/wordml"
    xmlns:w15="http://schemas.microsoft.com/office/word/2012/wordml"
    xmlns:w16cid="http://schemas.microsoft.com/office/word/2016/wordml/cid">
    <pkg:part pkg:name="/word/document.xml"><pkg:xmlData><w:document><w:body>
      <w:p w14:paraId="body-${identity}" w:rsidP="${identity}"><w:r><w:t>Current evidence</w:t></w:r></w:p>
      <w:sdt><w:sdtPr><w:placeholder><w:docPart w:val="${identity}"/></w:placeholder></w:sdtPr></w:sdt>
      <w:sectPr w:rsidSect="${identity}"/></w:body></w:document></pkg:xmlData></pkg:part>
    <pkg:part pkg:name="/word/settings.xml"><pkg:xmlData><w:settings><w:rsids><w:rsidRoot w:val="${identity}"/>
      ${Array.from({ length: revisionCount }, () => `<w:rsid w:val="${identity}"/>`).join("")}</w:rsids></w:settings></pkg:xmlData></pkg:part>
    <pkg:part pkg:name="/word/glossary/document.xml"><pkg:xmlData><w:glossaryDocument><w:docParts><w:docPart>
      <w:docPartPr><w:name w:val="${identity}"/><w:guid w:val="{${identity}}"/></w:docPartPr>
      <w:docPartBody><w:p><w:pPr><w:pStyle w:val="${identity}"/></w:pPr><w:r><w:t>Placeholder evidence</w:t></w:r></w:p></w:docPartBody>
      </w:docPart></w:docParts></w:glossaryDocument></pkg:xmlData></pkg:part>
    <pkg:part pkg:name="/word/glossary/styles.xml"><pkg:xmlData><w:styles><w:style w:styleId="${identity}">
      <w:name w:val="${identity}"/><w:rPr><w:b/></w:rPr></w:style></w:styles></pkg:xmlData></pkg:part>
    <pkg:part pkg:name="/word/comments.xml"><pkg:xmlData><w:comments><w:comment w:id="1">
      <w:p w14:paraId="comment-${identity}"><w:r><w:t>Comment evidence</w:t></w:r></w:p></w:comment></w:comments></pkg:xmlData></pkg:part>
    <pkg:part pkg:name="/word/commentsExtended.xml"><pkg:xmlData><w15:commentsEx><w15:commentEx w15:paraId="comment-${identity}" w15:done="0"/></w15:commentsEx></pkg:xmlData></pkg:part>
    <pkg:part pkg:name="/word/commentsIds.xml"><pkg:xmlData><w16cid:commentsIds><w16cid:commentId w16cid:paraId="comment-${identity}"/></w16cid:commentsIds></pkg:xmlData></pkg:part>
    </pkg:package>`;
  const first = { ...currentSnapshot, body_ooxml: packageXml("12345678123456781234567812345678", 2) };
  const second = { ...currentSnapshot, body_ooxml: packageXml("87654321876543218765432187654321", 5) };
  assert.equal(snapshotMatches(first, second), true);
  for (const [before, after] of [["<w:b/>", "<w:i/>"], ["Placeholder evidence", "Changed placeholder"],
    ["Comment evidence", "Changed comment"], ['w15:done="0"', 'w15:done="1"'],
    ['w15:paraId="comment-', 'w15:paraId="body-'], ['w16cid:paraId="comment-', 'w16cid:paraId="body-']]) {
    assert.equal(snapshotMatches(first, { ...second, body_ooxml: second.body_ooxml.replace(before, after) }), false, before);
  }
});

for (const field of ["body_ooxml", "current_text", "tables", "paragraphs", "notes"]) {
  test(`Word capture rejects a concurrent change in ${field}`, async () => {
    let reads = 0;
    await assert.rejects(captureWordSnapshot({
      requirements: supportedWord, runWord: (callback) => callback({}),
      read: async () => reads++ ? { ...currentSnapshot, [field]: "changed" } : currentSnapshot,
    }), (error) => /changed during capture/.test(error.message) && error.code === "document_changed" &&
      error.differences.length === 1 && error.differences[0].field === field);
  });
}

test("capture mismatch diagnostics identify fields without exposing text or image data", () => {
  const privateText = "PRIVATE-DOCUMENT-TEXT";
  const before = { ...currentSnapshot, pictures: Array.from({ length: 12 }, (_, index) => ({ index, image_base64: "before" })) };
  const after = { ...before, body_ooxml: privateText, pictures: before.pictures.map((item) => ({ ...item, image_base64: privateText })) };
  const differences = snapshotDifferences(before, after);
  assert.deepEqual(differences.map((item) => item.field), ["body_ooxml", "pictures"]);
  assert.equal(differences[1].changed_count, 12);
  assert.equal(differences[1].items.length, 8);
  assert.deepEqual(differences[1].items[0], { index: 0, fields: ["image_base64"] });
  assert.ok(!JSON.stringify(differences).includes(privateText));
  assert.deepEqual(snapshotDifferences(currentSnapshot, { ...currentSnapshot, pictures: [] }), []);
});

test("unsupported Word hosts cannot capture incomplete evidence", async () => {
  await assert.rejects(captureWordSnapshot({
    requirements: { isSetSupported: () => false }, runWord: () => assert.fail("Unsupported host was accessed"),
  }), /requires WordApi 1.5/);
});

test("Word capture reports counts and a safe failure stage without document contents", async () => {
  const progress = [];
  const result = await captureWordSnapshot({ requirements: supportedWord, runWord: (callback) => callback({}),
    read: async () => currentSnapshot, onProgress: (item) => progress.push(item) });
  assert.equal(result.current_text, currentSnapshot.current_text);
  assert.equal(progress.at(-1).stage, "captured");
  assert.equal(progress.at(-1).tables, 1);
  assert.ok(!JSON.stringify(progress).includes(currentSnapshot.current_text));
  await assert.rejects(captureWordSnapshot({ requirements: supportedWord, runWord: (callback) => callback({}),
    read: async () => { throw Object.assign(new Error("Private document text"), { code: "GeneralException" }); },
  }), (error) => error.stage === "reading_word" && error.code === "GeneralException" && !error.message.includes("Private"));
  for (const location of ["InlinePicture.getBase64ImageSrc", "Private document text"]) {
    await assert.rejects(captureWordSnapshot({ requirements: supportedWord, runWord: (callback) => callback({}),
      read: async () => { throw Object.assign(new Error("Private document text"), { code: "GeneralException", debugInfo: { errorLocation: location } }); },
    }), (error) => !error.message.includes("Private") && error.officeLocation === (location.startsWith("InlinePicture.") ? location : null));
  }
});

test("capture timeout prevents a late read from publishing a snapshot or further progress", async () => {
  let finish;
  let reads = 0;
  const progress = [];
  const pending = new Promise((resolve) => { finish = resolve; });
  await assert.rejects(captureWordSnapshot({ requirements: supportedWord, runWord: (callback) => callback({}),
    timeoutMs: 5, read: async () => { reads++; return pending; }, onProgress: (item) => progress.push(item),
  }), (error) => error.code === "word_capture_timeout" && error.stage === "reading_word");
  finish(currentSnapshot);
  await new Promise((resolve) => setImmediate(resolve));
  assert.equal(reads, 1);
  assert.equal(progress.some((item) => item.stage === "captured"), false);
});

test("empty findings distinguish active, blocked, incomplete, filtered and fully assessed reviews", () => {
  assert.match(emptyFindingsMessage(null), /No review has been started/);
  assert.match(emptyFindingsMessage({ status: "preparing" }), /preparation/);
  assert.match(emptyFindingsMessage({ status: "running" }), /still processing/);
  assert.match(emptyFindingsMessage({ status: "budget_paused" }), /paused/);
  assert.match(emptyFindingsMessage({ status: "interrupted" }), /did not finish/);
  assert.match(emptyFindingsMessage({ status: "partial" }), /incomplete/);
  const completed = { status: "completed", work_completed: 2, coverage: { counts: { assessed: 2, pending: 0, unverified: 0 } } };
  assert.match(emptyFindingsMessage(completed), /No discrepancies were identified/);
  assert.match(emptyFindingsMessage(completed, "confirmed"), /match this decision/);
  assert.match(emptyFindingsMessage({ ...completed, coverage: undefined }), /incomplete/);
  assert.match(emptyFindingsMessage({ ...completed, coverage: { counts: { assessed: 0, finding: 0, not_applicable: 2 } } }), /No factual evidence was assessed/);
});

function navigationSetup({ text = "12", changed = false, modern = false } = {}) {
  const actions = [];
  const range = {
    getReviewedText: () => ({ value: text }), select: () => actions.push("select-second-cell"),
    highlight: () => actions.push("temporary-highlight"),
  };
  const context = { sync: async () => {}, document: Object.freeze({ body: {
    tables: { items: [{ rows: { load: () => {}, items: [{ cells: { load: () => {}, items: [
      { body: { getRange: () => { throw new Error("First duplicate cell must not be used"); } } },
      { body: { getRange: () => range } },
    ] } }] } }] },
  } }) };
  return { actions, options: {
    runWord: (callback) => callback(context), capture: currentSnapshot,
    requirements: modern ? { isSetSupported: () => true } : supportedWord,
    read: async () => changed ? { ...currentSnapshot, current_text: "Changed" } : currentSnapshot,
    anchor: { kind: "cell", table_index: 0, row: 0, physical_cell: 1, expected_text: "12", navigable: true },
  } };
}

test("Word navigation selects the anchored duplicate cell without changing formatting", async () => {
  const { options, actions } = navigationSetup();
  await selectWordEvidence(options);
  assert.deepEqual(actions, ["select-second-cell"]);
});

test("Word navigation tolerates hidden comment markers without changing numeric text", async () => {
  const { options, actions } = navigationSetup({ text: "12\u0005" });
  await selectWordEvidence(options);
  assert.deepEqual(actions, ["select-second-cell"]);
  const changed = navigationSetup({ text: "13\u0005" });
  await assert.rejects(selectWordEvidence(changed.options), /does not match/);
  assert.deepEqual(changed.actions, []);
});

test("newer Word hosts use only temporary highlighting", async () => {
  const { options, actions } = navigationSetup({ modern: true });
  await selectWordEvidence(options);
  assert.deepEqual(actions, ["select-second-cell", "temporary-highlight"]);
});

test("Word navigation refuses stale snapshots and incorrect cell text", async () => {
  for (const settings of [{ changed: true }, { text: "13" }]) {
    const { options, actions } = navigationSetup(settings);
    await assert.rejects(selectWordEvidence(options), /changed|does not match/);
    assert.deepEqual(actions, []);
  }
});

test("unverified Word anchors cannot select a range", async () => {
  const { options, actions } = navigationSetup();
  options.anchor.navigable = false;
  await assert.rejects(selectWordEvidence(options), /cannot be located safely/);
  assert.deepEqual(actions, []);
});

function annotationSetup({ ambiguous = false, stale = false, noteKind = null } = {}) {
  const comments = [];
  const actions = [];
  const quoteRange = {
    getReviewedText: () => ({ value: "20" }),
    highlight: () => actions.push("temporary-highlight"),
    insertComment: (content) => {
      const comment = { id: `comment-${comments.length}`, content, load: () => {},
        getRange: () => ({ compareLocationWith: (range) => ({ value: range === quoteRange ? "Equal" : "Unrelated" }) }) };
      comments.push(comment);
      actions.push("comment");
      return comment;
    },
  };
  const paragraphRange = {
    getReviewedText: () => ({ value: "x1 = 20" }),
    search: (quote) => {
      assert.equal(quote, "20");
      return { load: () => {}, items: ambiguous ? [quoteRange, quoteRange] : [quoteRange] };
    },
  };
  const noteBody = { getRange: () => paragraphRange, getComments: () => ({ items: comments, load: () => {} }) };
  const evidence = { ...currentSnapshot, notes: noteKind ? [{ kind: noteKind, index: 0, current_text: "x1 = 20", ooxml: "<note/>" }] : currentSnapshot.notes };
  const context = { sync: async () => {}, document: Object.freeze({
    get comments() { assert.fail("Document.comments is not a WordApi 1.5 member"); },
    body: { paragraphs: { items: [{ getRange: () => paragraphRange }] },
      getComments: () => ({ items: noteKind ? [] : comments, load: () => {} }),
      getRange: () => ({ footnotes: { items: [{ body: noteBody }] }, endnotes: { items: [{ body: noteBody }] } }) },
    getFootnoteBody: () => noteBody,
    getEndnoteBody: () => noteBody,
    get changeTrackingMode() { return "TrackAll"; },
    set changeTrackingMode(value) { assert.fail(`Tracking mode was changed to ${value}`); },
  }) };
  const finding = { finding_id: "finding-1", target_quote: "20", message: "x1 differs", explanation: "Reference reports 23 for the same group.",
    anchor: { kind: noteKind || "paragraph", paragraph_index: 0, note_index: 0, expected_text: "x1 = 20", navigable: true },
    source_evidence: [{ file_name: "Synthetic reference.pdf", page_number: 3, quote: "x1 = 23" }] };
  return { comments, actions, finding, options: {
    reviewId: "review-1", findings: [finding], capture: evidence,
    requirements: { isSetSupported: () => true }, runWord: (callback) => callback(context),
    validateCapture: async () => !stale,
    read: async () => stale ? { ...evidence, body_ooxml: "Changed" } : evidence,
  } };
}

test("Word comments quote target, reference, page and explanation without replacing text", async () => {
  const { options, comments, actions } = annotationSetup();
  const result = await annotateWordFindings(options);
  assert.deepEqual(actions, ["comment", "temporary-highlight"]);
  assert.equal(result.results[0].status, "marked");
  assert.equal(result.results[0].comment_id, "comment-0");
  assert.match(comments[0].content, /Word evidence: 20/);
  assert.match(comments[0].content, /Synthetic reference.pdf, page 3: "x1 = 23"/);
  assert.match(comments[0].content, /reviewer confirmation required/);
});

test("repeating annotations preserves existing comments and does not duplicate findings", async () => {
  const { options, comments } = annotationSetup();
  comments.push({ id: "user-comment", content: "A reviewer's existing comment" });
  await annotateWordFindings(options);
  const result = await annotateWordFindings(options);
  assert.equal(comments.length, 2);
  assert.equal(comments[0].content, "A reviewer's existing comment");
  assert.equal(result.results[0].status, "existing");
});

for (const noteKind of ["footnote", "endnote"]) {
  test(`${noteKind} annotations retrieve their body's comments and avoid duplicates`, async () => {
    const { options, comments } = annotationSetup({ noteKind });
    await annotateWordFindings(options);
    const result = await annotateWordFindings(options);
    assert.equal(comments.length, 1);
    assert.equal(result.results[0].status, "existing");
  });
}

test("ambiguous quotes are not annotated", async () => {
  const { options, actions } = annotationSetup({ ambiguous: true });
  const result = await annotateWordFindings(options);
  assert.equal(result.results[0].status, "unverified");
  assert.match(result.results[0].reason, /ambiguous/);
  assert.deepEqual(actions, []);
});

test("stale document content blocks all new annotations", async () => {
  const { options, actions } = annotationSetup({ stale: true });
  await assert.rejects(annotateWordFindings(options), /document changed/);
  assert.deepEqual(actions, []);
});

test("annotation comments identify physical cells without guessing another numeric occurrence", () => {
  const { finding } = annotationSetup();
  finding.anchor = { kind: "cell", table_index: 1, row: 2, physical_cell: 3 };
  assert.match(findingComment("review", finding), /Table 2, row 3, cell 4/);
  assert.equal(snapshotMatches(null, currentSnapshot), false);
});

test("Word capture reads inline picture pixels and detects changed images", async () => {
  const collection = (items) => ({ items, load: () => {} });
  const range = { getReviewedText: () => ({ value: "" }), getOoxml: () => ({ value: "<document/>" }),
    footnotes: collection([]), endnotes: collection([]) };
  const picture = { altTextTitle: "Figure 1", altTextDescription: "x1", width: 600, height: 300,
    getBase64ImageSrc: () => ({ value: "aW1hZ2U=" }), getRange: () => range };
  const context = { sync: async () => {}, document: { body: { getRange: () => range,
    paragraphs: collection([]), tables: collection([]), inlinePictures: collection([picture]) } } };
  const result = await readWordEvidence(context);
  assert.equal(result.pictures[0].image_base64, "aW1hZ2U=");
  assert.equal(result.pictures[0].alt_title, "Figure 1");
  assert.equal(snapshotMatches(result, { ...result, pictures: [{ ...result.pictures[0], image_base64: "changed" }] }), false);
});