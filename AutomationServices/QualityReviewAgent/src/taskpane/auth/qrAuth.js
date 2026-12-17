/*
 * SSO gate for the CSR Quality Review add-in.
 *
 * Identity comes from the AutomationServices Django session. The task pane is a
 * third-party context in Word, so the session cookie is not always visible on
 * the first request. The flow is:
 *
 *   1. GET /quality_review_agent/api/get-current-user (credentials: include)
 *   2. If unauthenticated, the user clicks Sign In, which opens
 *      /quality_review_agent/sso-return/ in a popup. That endpoint redirects to
 *      SAML when there is no session, and serves a bridge page once there is.
 *   3. The bridge reports the username back via Office dialog messageParent,
 *      BroadcastChannel and window.opener.postMessage, then closes.
 *   4. The server stamps an encrypted HttpOnly qr_review_u cookie so later API
 *      calls keep working even if the session cookie is blocked.
 */

export const API_BASE = "/quality_review_agent";

const POLL_INTERVAL_MS = 800;
const POLL_TIMEOUT_MS = 3 * 60 * 1000;
const CHANNEL_NAME = "qr_review_sso";
const MESSAGE_TYPE = "qr_review_username";

let state = { status: "checking", username: null, error: null };
const listeners = new Set();

let pollTimer = null;
let pollStartedAt = 0;
let popupRef = null;
let officeDialog = null;
let inFlightCheck = null;
let autoSignInStarted = false;

function log(...args) {
  console.log(`[QR-SSO ${new Date().toISOString()}]`, ...args);
}

function emit() {
  listeners.forEach((listener) => {
    try {
      listener(state);
    } catch (e) {
      console.warn("QRAuth listener failed:", e.message);
    }
  });
}

function setState(status, username = null, error = null) {
  const changed = state.status !== status || state.username !== username;
  state = { status, username, error };
  if (changed || error) {
    log("state ->", status, username || "");
    emit();
  }
}

export function getState() {
  return state;
}

export function subscribe(listener) {
  listeners.add(listener);
  return () => listeners.delete(listener);
}

export function isAuthenticated() {
  return state.status === "authenticated";
}

export function hostKind() {
  try {
    if (window.Office?.context?.platform) {
      return Office.context.platform === Office.PlatformType.OfficeOnline ? "online" : "desktop";
    }
  } catch (e) {
    // Office.js is not ready yet.
  }
  return "desktop";
}

/** One in-flight identity request at a time: Word retries aggressively and
 *  stacking these saturates the server's connection pool. */
function checkSession() {
  if (inFlightCheck) return inFlightCheck;

  inFlightCheck = fetch(
    `${API_BASE}/api/get-current-user?host=${encodeURIComponent(hostKind())}`,
    {
      method: "GET",
      credentials: "include",
      cache: "no-cache",
      headers: { "X-QR-Host": hostKind() },
    }
  )
    .then((response) => response.json().catch(() => ({})))
    .then((data) =>
      data?.success && data.username && data.username !== "unknown" ? data.username : null
    )
    .catch((err) => {
      log("identity request failed:", err?.message);
      return null;
    })
    .then((username) => {
      inFlightCheck = null;
      return username;
    });

  return inFlightCheck;
}

export function refresh() {
  return checkSession().then((username) => {
    if (username) {
      stopPolling();
      setState("authenticated", username);
    } else if (state.status !== "signing-in") {
      setState("unauthenticated");
    }
    return username;
  });
}

/** Check the existing session and, on Desktop only, open the FD-style SSO
 *  popup automatically. Word Online never auto-pops: enterprise "security
 *  zone" policy blocks both window.open and displayDialogAsync there when
 *  triggered without a click, so it just shows the Sign In button instead. */
export function ensureAuthenticated() {
  if (hostKind() !== "desktop") {
    return refresh();
  }

  // Open before awaiting refresh so the browser keeps the popup user gesture.
  const earlyPopup = openBrowserWindow(signInUrl(), "GileadSSO_QR", popupFeatures());
  return refresh().then((username) => {
    if (username) {
      closePopup(earlyPopup);
      return username;
    }
    if (autoSignInStarted || state.status === "signing-in") {
      return username;
    }
    autoSignInStarted = true;
    return signIn(earlyPopup).then(() => state.username);
  });
}

function signInUrl() {
  return `${window.location.origin}${API_BASE}/sso-popup/?host=${encodeURIComponent(hostKind())}`;
}

function popupFeatures() {
  const width = 250;
  const height = 300;
  const screenWidth = window.screen?.width || 1920;
  const screenHeight = window.screen?.height || 1080;
  const left = Math.max(0, screenWidth - width - 50);
  const top = Math.max(0, screenHeight - height - 50);
  return `width=${width},height=${height},left=${left},top=${top},toolbar=no,location=no,status=no,menubar=no,scrollbars=yes,resizable=yes`;
}

function openBrowserWindow(url, name, features) {
  try {
    if (window.top && window.top !== window && typeof window.top.open === "function") {
      const topWindow = window.top.open(url, name, features);
      if (topWindow) return topWindow;
    }
  } catch (e) {
    // Cross-frame access can be denied by the host WebView.
  }
  try {
    return window.open(url, name, features);
  } catch (e) {
    return null;
  }
}

function closePopup(target = null) {
  try {
    if (target && !target.closed) target.close();
    if (popupRef && !popupRef.closed) popupRef.close();
  } catch (e) {
    // Cross-origin popups cannot always be closed from here.
  }
  popupRef = null;
  try {
    officeDialog?.close();
  } catch (e) {
    // Dialog may already be gone.
  }
  officeDialog = null;
}

function stopPolling() {
  if (pollTimer) {
    clearInterval(pollTimer);
    pollTimer = null;
  }
  closePopup();
}

function startPolling() {
  if (pollTimer) return;
  pollStartedAt = Date.now();
  pollTimer = setInterval(() => {
    if (Date.now() - pollStartedAt > POLL_TIMEOUT_MS) {
      stopPolling();
      setState("unauthenticated", null, "Sign-in timed out. Please try again.");
      return;
    }
    checkSession().then((username) => {
      if (username) {
        stopPolling();
        setState("authenticated", username);
      }
    });
  }, POLL_INTERVAL_MS);
}

function acceptUsername(username) {
  if (!username || username === "unknown") return;
  stopPolling();
  setState("authenticated", username);
}

function handleMessage(event) {
  let data = event?.data;
  if (typeof data === "string") {
    try {
      data = JSON.parse(data);
    } catch (e) {
      return;
    }
  }
  if (data?.type === MESSAGE_TYPE) acceptUsername(data.username);
}

/** Office dialogs are a fallback popup surface for Word Desktop; plain
 *  window.open is silently blocked in the task pane WebView.
 *
 *  displayInIframe is deliberately never retried here: identity providers
 *  (Okta) universally send X-Frame-Options: DENY on their login pages, so an
 *  iframe-mode dialog can never complete an SSO redirect - it would just fail
 *  a second time with the same "can't create a dialog box" error. */
function openOfficeDialog(url) {
  return new Promise((resolve, reject) => {
    if (typeof Office?.context?.ui?.displayDialogAsync !== "function") {
      reject(new Error("Office dialog API unavailable"));
      return;
    }
    Office.context.ui.displayDialogAsync(
      url,
      { height: 50, width: 40, displayInIframe: false, promptBeforeOpen: false },
      (result) => {
        if (result.status !== Office.AsyncResultStatus.Succeeded) {
          reject(result.error || new Error("Dialog failed to open"));
          return;
        }
        officeDialog = result.value;
        officeDialog.addEventHandler(Office.EventType.DialogMessageReceived, (arg) =>
          handleMessage({ data: arg.message })
        );
        officeDialog.addEventHandler(Office.EventType.DialogEventReceived, () => {
          officeDialog = null;
        });
        resolve(officeDialog);
      }
    );
  });
}

export function signIn(preOpenedPopup = null) {
  if (isAuthenticated()) return Promise.resolve(state.username);

  setState("signing-in");
  const url = signInUrl();
  startPolling();

  if (preOpenedPopup && !preOpenedPopup.closed) {
    popupRef = preOpenedPopup;
    return Promise.resolve(null);
  }

  // Try a real popup window first, synchronously with the caller's click, so
  // the browser still treats it as user-gesture-triggered (Word Online blocks
  // window.open from any later async callback). A real window survives the
  // eventual redirect to the SSO identity provider; the Office dialog fallback
  // below only reaches that redirect in iframe mode, which the IdP refuses.
  popupRef = openBrowserWindow(url, "GileadSSO_QR", popupFeatures());
  if (popupRef) {
    return Promise.resolve(popupRef);
  }

  return openOfficeDialog(url).catch((err) => {
    log("Office dialog fallback failed:", err?.message);
    stopPolling();
    setState(
      "unauthenticated",
      null,
      "Could not open the sign-in window. Allow pop-ups for this site, then click Sign In again."
    );
  });
}

export function cancelSignIn() {
  stopPolling();
  setState("unauthenticated");
}

/** Desktop's Office dialog can silently swallow window.open in some tenants;
 *  Word Online only ever uses a real popup window (Office dialogs there
 *  cannot survive the redirect to the SSO identity provider, which refuses
 *  to be framed). Same small, bottom-right window on both hosts. */
export function trySignInPopup() {
  if (isAuthenticated()) return;
  setState("signing-in");
  startPolling();
  popupRef = openBrowserWindow(signInUrl(), "GileadSSO_QR", popupFeatures());
}

/** Shared fetch wrapper: always sends credentials and surfaces server errors
 *  as rejected promises so callers can just .catch(). */
export function api(path, options = {}) {
  return fetch(`${API_BASE}${path}`, {
    ...options,
    credentials: "include",
    cache: "no-cache",
    headers: { ...(options.headers || {}), "X-QR-Host": hostKind() },
  }).then((response) =>
    response
      .json()
      .catch(() => { throw Object.assign(new Error("The server returned an invalid response. Refresh the add-in connection."),
        { status: response.status, code: "invalid_server_response" }); })
      .then((data) => {
        if (!response.ok || data.success === false) {
          if (response.status === 401) refresh();
          throw Object.assign(new Error(data.error || `Request failed (${response.status})`), {
            status: response.status, code: data.code || data.reason || "request_failed", reason: data.reason,
            requestId: data.request_id || response.headers.get("X-QR-Request-ID"),
          });
        }
        return data;
      })
  );
}

window.addEventListener("message", handleMessage, false);
try {
  if (typeof BroadcastChannel !== "undefined") {
    new BroadcastChannel(CHANNEL_NAME).onmessage = handleMessage;
  }
} catch (e) {
  // BroadcastChannel is blocked by Edge tracking prevention in some panes.
}
