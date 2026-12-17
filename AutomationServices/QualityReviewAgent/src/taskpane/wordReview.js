export function wordCapabilities(requirements = globalThis.Office?.context?.requirements) {
  const supports = (version) => {
    try { return requirements?.isSetSupported("WordApi", version) === true; }
    catch { return false; }
  };
  return { supported: supports("1.5"), comments: supports("1.4"), temporary_highlight: supports("1.8") };
}

export const REVIEW_API_VERSION = 2;
export const REVIEW_BUILD = "2026-12-15.6";

export function createReviewClient(api, { timeoutMs = 60000, preparationTimeoutMs = 900000, operationId = () => null } = {}) {
  let csrfToken = "";
  let readinessRequest = null;
  const send = async (path, options = {}) => {
    const requestId = crypto.randomUUID();
    const controller = new AbortController();
    const endpoint = path.split("?")[0];
    const deadlineMs = endpoint === "/api/review-jobs" && (options.method || "GET").toUpperCase() === "POST"
      ? Math.max(timeoutMs, preparationTimeoutMs) : timeoutMs;
    const operation = operationId();
    let timer;
    const abort = () => controller.abort();
    options.signal?.addEventListener("abort", abort, { once: true });
    if (options.signal?.aborted) controller.abort();
    try {
      const deadline = new Promise((resolve, reject) => {
        timer = setTimeout(() => {
          reject(Object.assign(new Error("The server request timed out. A submitted review may still exist; check History before retrying."), { code: "request_timeout" }));
          controller.abort();
        }, deadlineMs);
      });
      const response = await Promise.race([Promise.resolve().then(() => api(path, { ...options, signal: controller.signal,
        headers: { ...options.headers, "X-QR-Request-ID": requestId, "X-QR-Client-Build": REVIEW_BUILD,
          ...(operation ? { "X-QR-Operation-ID": operation } : {}) } })), deadline]);
      if (path === "/api/review-status" && (response.api_version !== REVIEW_API_VERSION || response.build !== REVIEW_BUILD)) {
        throw Object.assign(new Error("The add-in and backend builds do not match. Start the updated local server and reopen its LOCAL add-in."), { code: "incompatible_server" });
      }
      return response;
    }
    catch (error) {
      const address = `${globalThis.location?.origin || "the add-in server"}/quality_review_agent${path}`;
      const recovery = error.status === 404 || /404/.test(error.message) ? " The add-in and backend versions may differ. Reload the add-in using the manifest served by your active review server." : "";
      throw Object.assign(new Error(`${error.message || "Request failed"} (${address}).${recovery}`), {
        code: error.code || "request_failed", status: error.status, reason: error.reason, endpoint,
        requestId: error.requestId || requestId,
      });
    } finally {
      clearTimeout(timer);
      options.signal?.removeEventListener("abort", abort);
    }
  };
  return async function request(path, options = {}) {
    const method = (options.method || "GET").toUpperCase();
    if (!["GET", "HEAD"].includes(method) && !csrfToken) {
      readinessRequest ||= send("/api/review-status").finally(() => { readinessRequest = null; });
      csrfToken = (await readinessRequest).csrf_token || "";
      if (!csrfToken) throw new Error("Review security token is unavailable. Refresh the task pane.");
    }
    const response = await send(path, {
      ...options,
      headers: { ...options.headers, ...(!["GET", "HEAD"].includes(method) ? { "X-CSRFToken": csrfToken } : {}) },
    });
    if (path === "/api/review-status") csrfToken = response.csrf_token || "";
    return response;
  };
}

function ooxmlIdentity(xml) {
  if (typeof xml !== "string" || !xml.trimStart().startsWith("<") ||
      !globalThis.DOMParser || !globalThis.XMLSerializer) return xml;
  try {
    const document = new DOMParser().parseFromString(xml, "application/xml");
    if (document.doctype || document.getElementsByTagName("parsererror").length) return xml;
    const word = "http://schemas.openxmlformats.org/wordprocessingml/2006/main";
    const paragraph = "http://schemas.microsoft.com/office/word/2010/wordml";
    const commentNamespaces = ["http://schemas.microsoft.com/office/word/2012/wordml",
      "http://schemas.microsoft.com/office/word/2016/wordml/cid"];
    const elements = Array.from(document.getElementsByTagName("*"));
    let prefix = "qr-generated-";
    while (elements.some((element) => Array.from(element.attributes).some((attribute) => attribute.value.startsWith(prefix)))) prefix = `_${prefix}`;
    const paragraphIds = new Map();
    const glossaryIds = new Map();
    for (const element of elements) {
      const identity = element.getAttributeNS(paragraph, "paraId");
      if (identity && !paragraphIds.has(identity)) paragraphIds.set(identity, `${prefix}paragraph-${paragraphIds.size}`);
      if (element.namespaceURI !== word || element.localName !== "docPartPr") continue;
      const children = Array.from(element.childNodes).filter((child) => child.namespaceURI === word);
      const name = children.find((child) => child.localName === "name")?.getAttributeNS(word, "val");
      if (!/^[0-9a-f]{32}$/i.test(name || "")) continue;
      const token = `${prefix}glossary-${glossaryIds.size}`;
      glossaryIds.set(name, token);
      const guid = children.find((child) => child.localName === "guid")?.getAttributeNS(word, "val");
      if (guid) glossaryIds.set(guid, `${token}-guid`);
    }
    const metadata = [
      [word, ["rsidR", "rsidRDefault", "rsidP", "rsidSect"]],
      [paragraph, ["textId"]],
      ["http://schemas.microsoft.com/office/word/2010/wordprocessingDrawing", ["anchorId", "editId"]],
    ];
    for (const element of elements) {
      if (element.namespaceURI === word && ["rsids", "rsid", "rsidRoot"].includes(element.localName)) {
        element.parentNode?.removeChild(element);
        continue;
      }
      for (const [namespace, names] of metadata) {
        for (const name of names) element.removeAttributeNS(namespace, name);
      }
      const replaceIdentity = (namespace, name, identities) => {
        const attribute = element.getAttributeNodeNS(namespace, name);
        if (attribute && identities.has(attribute.value)) element.setAttributeNS(namespace, attribute.name, identities.get(attribute.value));
      };
      for (const namespace of [paragraph, ...commentNamespaces]) replaceIdentity(namespace, "paraId", paragraphIds);
      if (element.namespaceURI !== word) continue;
      if (element.localName === "style") replaceIdentity(word, "styleId", glossaryIds);
      if (["docPart", "name", "guid", "pStyle", "rStyle", "tblStyle", "basedOn", "next", "link"].includes(element.localName)) {
        replaceIdentity(word, "val", glossaryIds);
      }
    }
    return new XMLSerializer().serializeToString(document);
  } catch { return xml; }
}

export function snapshotMatches(first, second) {
  if (!first || !second) return false;
  const content = (snapshot) => JSON.stringify([
    snapshot.revision_policy, snapshot.current_text, snapshot.tables, snapshot.paragraphs,
    Array.isArray(snapshot.notes) ? snapshot.notes.map(({ ooxml, ...note }) => note) : snapshot.notes,
    snapshot.pictures || [],
  ]);
  if (content(first) !== content(second)) return false;
  const sameXml = (before, after) => before === after || ooxmlIdentity(before) === ooxmlIdentity(after);
  return sameXml(first.body_ooxml, second.body_ooxml) &&
    (!Array.isArray(first.notes) || first.notes.every((note, index) => sameXml(note.ooxml, second.notes[index].ooxml)));
}

export function snapshotDifferences(first, second) {
  if (!first || !second) return [{ field: "snapshot" }];
  const differences = [];
  const equal = (before, after) => before === after || JSON.stringify(before) === JSON.stringify(after);
  const itemFields = ["index", "kind", "current_text", "ooxml", "image_base64", "alt_title", "alt_description", "width", "height"];
  for (const field of ["revision_policy", "body_ooxml", "current_text", "tables", "paragraphs", "notes", "pictures"]) {
    const before = field === "pictures" ? first[field] || [] : first[field];
    const after = field === "pictures" ? second[field] || [] : second[field];
    if (equal(before, after)) continue;
    const difference = { field };
    if (typeof before === "string" && typeof after === "string") {
      difference.before_length = before.length;
      difference.after_length = after.length;
    } else if (Array.isArray(before) && Array.isArray(after)) {
      difference.before_count = before.length;
      difference.after_count = after.length;
      difference.changed_count = 0;
      difference.items = [];
      for (let index = 0; index < Math.max(before.length, after.length); index++) {
        if (equal(before[index], after[index])) continue;
        difference.changed_count++;
        if (difference.items.length < 8) difference.items.push({ index,
          fields: itemFields.filter((name) => !equal(before[index]?.[name], after[index]?.[name])) });
      }
    }
    differences.push(difference);
  }
  return differences;
}

export async function readWordEvidence(context, onProgress = () => {}) {
  onProgress({ stage: "reading_structure" });
  const body = context.document.body;
  const range = body.getRange();
  const tables = body.tables;
  const paragraphs = body.paragraphs;
  const footnotes = range.footnotes;
  const endnotes = range.endnotes;
  const pictures = body.inlinePictures;
  tables.load("items");
  paragraphs.load("items");
  footnotes.load("items");
  endnotes.load("items");
  pictures?.load("items/altTextTitle,items/altTextDescription,items/width,items/height");
  await context.sync();

  onProgress({ stage: "reading_content", tables: tables.items.length, paragraphs: paragraphs.items.length,
    notes: footnotes.items.length + endnotes.items.length, pictures: pictures?.items.length || 0 });
  const bodyOoxml = range.getOoxml();
  const bodyText = range.getReviewedText("Current");
  const tableTexts = tables.items.map((table) => table.getRange().getReviewedText("Current"));
  const paragraphTexts = paragraphs.items.map((paragraph) => paragraph.getRange().getReviewedText("Current"));
  const pictureData = (pictures?.items || []).map((picture, index) => ({ picture, index,
    image: picture.getBase64ImageSrc(), text: picture.getRange().getReviewedText("Current") }));
  const notes = [
    ...footnotes.items.map((note, index) => ({ kind: "footnote", index, range: note.body.getRange() })),
    ...endnotes.items.map((note, index) => ({ kind: "endnote", index, range: note.body.getRange() })),
  ].map((note) => ({ ...note, text: note.range.getReviewedText("Current"), ooxml: note.range.getOoxml() }));
  await context.sync();

  return {
    schema_version: 1,
    revision_policy: "proposed_final",
    body_ooxml: bodyOoxml.value,
    current_text: bodyText.value,
    tables: tableTexts.map((text, index) => ({ index, current_text: text.value })),
    paragraphs: paragraphTexts.map((text, index) => ({ index, current_text: text.value })),
    notes: notes.map((note) => ({ kind: note.kind, index: note.index, current_text: note.text.value, ooxml: note.ooxml.value })),
    pictures: pictureData.map(({ picture, index, image, text }) => ({ index, current_text: text.value,
      image_base64: image.value, alt_title: picture.altTextTitle || "", alt_description: picture.altTextDescription || "",
      width: picture.width, height: picture.height })),
  };
}

export async function captureWordSnapshot({ runWord, requirements, read = readWordEvidence, onProgress = () => {}, timeoutMs = 120000 }) {
  const capabilities = wordCapabilities(requirements);
  const failure = (code, message, stage) => Object.assign(new Error(message), { code, stage });
  if (!capabilities.supported) throw failure("word_api_unsupported", "This review requires WordApi 1.5, including current text and footnotes.", "connecting_word");
  let active = true;
  let stage = "connecting_word";
  let timer;
  const report = (progress) => {
    if (!active) return;
    stage = progress.stage;
    onProgress(progress);
  };
  const checkActive = () => {
    if (!active) throw failure("capture_expired", "The previous Word capture has expired.", stage);
  };
  try {
    const deadline = new Promise((resolve, reject) => {
      timer = setTimeout(() => {
        active = false;
        reject(failure("word_capture_timeout", "Word capture timed out. No AI review was started. Reopen the task pane before trying again.", stage));
      }, timeoutMs);
    });
    const operation = Promise.resolve().then(() => runWord(async (context) => {
      checkActive();
      report({ stage: "reading_word", pass: 1 });
      const first = await read(context, (progress) => report({ ...progress, pass: 1 }));
      checkActive();
      report({ stage: "checking_document", pass: 2 });
      const second = await read(context, (progress) => report({ ...progress, pass: 2 }));
      checkActive();
      if (!snapshotMatches(first, second)) {
        const differences = snapshotDifferences(first, second);
        throw Object.assign(failure("document_changed", `The document changed during capture. Changed fields: ${differences.map((item) => item.field).join(", ")}. Capture it again before review.`, "checking_document"), { differences });
      }
      report({ stage: "captured", tables: first.tables.length, paragraphs: first.paragraphs.length,
        notes: first.notes.length, pictures: first.pictures?.length || 0, characters: first.current_text.length });
      return { ...first, capabilities, captured_at: new Date().toISOString() };
    }));
    return await Promise.race([operation, deadline]);
  } catch (error) {
    if (error.stage) throw error;
    const code = /^[a-zA-Z0-9_]{1,80}$/.test(error.code || "") ? error.code : "word_read_failed";
    const location = error.debugInfo?.errorLocation;
    const knownLocations = ["Range.getOoxml", "Range.getReviewedText", "InlinePicture.getBase64ImageSrc", "context.sync"];
    const officeLocation = knownLocations.includes(location) ? location : null;
    throw Object.assign(failure(code, `Word could not capture the document (${code}${officeLocation ? ` at ${officeLocation}` : ""}). No AI review was started.`, stage), { officeLocation });
  } finally {
    active = false;
    clearTimeout(timer);
  }
}

export function emptyFindingsMessage(job, filter = "all") {
  if (!job) return "No review has been started.";
  if (filter !== "all") return "No findings match this decision.";
  if (["prepared", "preparing"].includes(job.status)) return "Reference preparation is not complete. AI findings are not available yet.";
  if (["queued", "running", "pausing", "cancelling"].includes(job.status)) return "The review is still processing. Findings will appear as comparisons finish.";
  if (["paused", "budget_paused"].includes(job.status)) return "The review is paused. No discrepancies have been published; the document is not verified.";
  if (["failed", "interrupted", "cancelled"].includes(job.status)) return "The review did not finish. No discrepancies have been published; the document is not verified.";
  const counts = job.coverage?.counts;
  if (job.status === "partial" || !counts || counts.unverified > 0 || counts.pending > 0 || job.work_completed === 0) {
    return "No discrepancies were published, but coverage is incomplete. Check the unverified items and review errors.";
  }
  if (!counts.assessed && !counts.finding) return "No factual evidence was assessed. Check the not-applicable dispositions in Coverage.";
  return "No discrepancies were identified in the assessed evidence. This is an AI assessment, not clinical verification.";
}

const textKey = (value) => String(value).replace(/\u0005/g, "").replace(/\u0007/g, " ").trim().split(/\s+/).join(" ");

async function resolveWordRange(context, anchor, quote) {
  if (!anchor?.navigable) throw new Error("This evidence cannot be located safely in the current Word host.");
  const body = context.document.body;
  let range;
  if (anchor.kind === "table" || anchor.kind === "cell") {
    const table = body.tables.items[anchor.table_index];
    if (!table) throw new Error("The reviewed table is no longer available.");
    if (anchor.kind === "table") range = table.getRange();
    else {
      table.rows.load("items");
      await context.sync();
      const row = table.rows.items[anchor.row];
      if (!row) throw new Error("The reviewed row is no longer available.");
      row.cells.load("items");
      await context.sync();
      const cell = row.cells.items[anchor.physical_cell];
      if (!cell) throw new Error("The reviewed cell is no longer available.");
      range = cell.body.getRange();
    }
  } else if (anchor.kind === "paragraph") {
    range = body.paragraphs.items[anchor.paragraph_index]?.getRange();
  } else if (anchor.kind === "figure") {
    range = body.inlinePictures.items[anchor.picture_index]?.getRange();
  } else if (anchor.kind === "footnote" || anchor.kind === "endnote") {
    const notes = anchor.kind === "footnote" ? body.getRange().footnotes : body.getRange().endnotes;
    range = notes.items[anchor.note_index]?.body.getRange();
  }
  if (!range) throw new Error("The reviewed passage is no longer available.");
  const text = range.getReviewedText("Current");
  await context.sync();
  if (textKey(text.value) !== textKey(anchor.expected_text)) throw new Error("The Word location does not match the reviewed evidence.");
  if (anchor.kind === "figure" || quote == null || !quote.trim() || textKey(text.value) === textKey(quote)) return range;
  const matches = range.search(quote, { matchCase: true, matchWildcards: false, ignoreSpace: false, ignorePunct: false });
  matches.load("items");
  await context.sync();
  if (matches.items.length !== 1) throw new Error("The quoted text is missing or ambiguous within its reviewed passage.");
  const match = matches.items[0];
  const matchedText = match.getReviewedText("Current");
  await context.sync();
  if (textKey(matchedText.value) !== textKey(quote)) throw new Error("The quoted Word text does not match the finding.");
  return match;
}

async function verifiedWordCapture({ runWord, requirements, capture, validateCapture, read }) {
  const current = await captureWordSnapshot({ runWord, requirements, read });
  if (!snapshotMatches(capture, current) && !(validateCapture && await validateCapture(current))) {
    throw new Error("The document changed. Recheck before marking or navigating to findings.");
  }
  return current;
}

export async function selectWordEvidence({ runWord, requirements, capture, anchor, quote, validateCapture, read = readWordEvidence }) {
  const capabilities = wordCapabilities(requirements);
  if (!capabilities.supported || !anchor?.navigable) throw new Error("This evidence cannot be located safely in the current Word host.");
  const verified = await verifiedWordCapture({ runWord, requirements, capture, validateCapture, read });
  return runWord(async (context) => {
    if (!snapshotMatches(verified, await read(context))) throw new Error("The document changed. Recheck before navigating to this finding.");
    const range = await resolveWordRange(context, anchor, quote);
    range.select();
    if (capabilities.temporary_highlight) range.highlight();
    await context.sync();
    return { selected: true, temporary_highlight: capabilities.temporary_highlight, capture: verified };
  });
}

export function findingComment(reviewId, finding) {
  const anchor = finding.anchor;
  const location = anchor.kind === "cell" ? `Table ${anchor.table_index + 1}, row ${anchor.row + 1}, cell ${anchor.physical_cell + 1}` :
    anchor.kind === "table" ? `Table ${anchor.table_index + 1}` :
      anchor.kind === "figure" ? `Figure ${anchor.picture_index + 1} (visual comparison)` :
      anchor.kind === "paragraph" ? `Paragraph ${anchor.paragraph_index + 1}` : `${anchor.kind} ${anchor.note_index + 1}`;
  return [`[QualityReview:${reviewId}:${finding.finding_id}]`, "AI finding - reviewer confirmation required",
    `${location}: ${finding.message}`, `Word evidence: ${finding.target_quote || "(empty)"}`,
    ...finding.source_evidence.map((source) => `Reference: ${source.file_name}, page ${source.page_number}: "${source.quote}"`),
    `Reason: ${finding.explanation}`].join("\n");
}

export async function annotateWordFindings({ runWord, requirements, capture, reviewId, findings, validateCapture, read = readWordEvidence }) {
  const capabilities = wordCapabilities(requirements);
  if (!capabilities.supported || !capabilities.comments) throw new Error("This Word host does not support review comments.");
  if (!reviewId || typeof validateCapture !== "function") throw new Error("Review identity and content verification are required before annotation.");
  const verified = await verifiedWordCapture({ runWord, requirements, capture, validateCapture, read });
  const result = await runWord(async (context) => {
    if (!snapshotMatches(verified, await read(context))) throw new Error("The document changed before annotation.");
    const bodies = [context.document.body];
    if (verified.notes?.some((note) => note.kind === "footnote")) bodies.push(context.document.getFootnoteBody());
    if (verified.notes?.some((note) => note.kind === "endnote")) bodies.push(context.document.getEndnoteBody());
    const commentCollections = bodies.map((body) => body.getComments());
    commentCollections.forEach((comments) => comments.load("items/id,items/content"));
    await context.sync();
    const comments = [...new Map(commentCollections.flatMap((collection) => collection.items).map((comment) => [comment.id, comment])).values()];
    const results = [];
    const pending = [];
    for (const finding of new Map(findings.map((item) => [item.finding_id, item])).values()) {
      try {
        const range = await resolveWordRange(context, finding.anchor, finding.target_quote);
        const marker = `[QualityReview:${reviewId}:${finding.finding_id}]\n`;
        const existing = comments.filter((comment) => comment.content.startsWith(marker));
        if (existing.length) {
          if (existing.length !== 1) throw new Error("Multiple existing comments require manual review.");
          const relation = existing[0].getRange().compareLocationWith(range);
          await context.sync();
          if (String(relation.value).toLowerCase() !== "equal") throw new Error("The existing review comment has moved; check it before marking again.");
          results.push({ finding_id: finding.finding_id, status: "existing", comment_id: existing[0].id });
        } else {
          pending.push({ finding, range });
        }
      } catch (error) {
        results.push({ finding_id: finding.finding_id, status: "unverified", reason: error.message });
      }
    }
    if (!snapshotMatches(verified, await read(context))) throw new Error("The document changed while locating findings. No new comments were submitted.");
    for (const item of pending) {
      item.comment = item.range.insertComment(findingComment(reviewId, item.finding));
      item.comment.load("id");
      if (capabilities.temporary_highlight) item.range.highlight();
    }
    try { await context.sync(); }
    catch { throw new Error("Word could not confirm all annotations. Some comments may exist; retry will check them before adding any."); }
    for (const item of pending) results.push({ finding_id: item.finding.finding_id, status: "marked", comment_id: item.comment.id });
    return { results, capture: await read(context), temporary_highlight: capabilities.temporary_highlight };
  });
  if (!await validateCapture(result.capture)) throw new Error("Document content changed during annotation. Comments may have been added; re-review before continuing.");
  return result;
}