"use strict";
/* Evactis Station kiosk UI.
 * Security: drive vendor/model/serial come from USB descriptors that an
 * attacker controls. They are ONLY ever inserted with textContent (el()).
 * Passwords live in form fields until submitted, then fields are cleared.
 */

const S = { csrf: null, drives: [], selected: null, panelSig: null, testMode: false };

// ------------------------------------------------------------------ helpers
function el(tag, attrs, ...kids) {
  const n = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v === null || v === undefined || v === false) continue;
    if (k === "class") n.className = v;
    else if (k.startsWith("on")) n.addEventListener(k.slice(2), v);
    else n.setAttribute(k, v === true ? "" : v);
  }
  for (const k of kids.flat()) if (k !== null && k !== undefined && k !== false)
    n.append(k instanceof Node ? k : document.createTextNode(String(k)));
  return n;
}
const $ = (id) => document.getElementById(id);
const gb = (b) => b >= 1e9 ? (b / 1e9).toFixed(b >= 1e10 ? 0 : 1) + " GB"
                           : b >= 1e6 ? Math.round(b / 1e6) + " MB" : Math.max(1, Math.round(b / 1e3)) + " KB";
const plural = (n, one, many) => n + " " + (n === 1 ? one : many);
const driveName = (d) => [d.vendor, d.model].filter(Boolean).join(" ") || "USB drive";
const last4 = (d) => (d.serial || d.model || d.kname || "").slice(-4);

async function api(method, url, body) {
  const opts = { method, headers: {} };
  if (method !== "GET") { opts.headers["X-Evactis-CSRF"] = S.csrf; opts.headers["Content-Type"] = "application/json"; }
  if (body) opts.body = JSON.stringify(body);
  const r = await fetch(url, opts);
  let data = null;
  try { data = await r.json(); } catch (e) { data = null; }
  if (!r.ok) {
    const d = data && data.detail;
    if (r.status === 401 && url !== "/api/login") showSignedOut();
    const err = new Error((d && (d.message || (d.problems && d.problems.join(" ")))) ||
                          (d && d.code === "invalid_input" ? "Check these fields: " + d.fields.join(", ") : "") ||
                          (typeof d === "string" ? d : "The Station could not do that."));
    err.detail = d;
    throw err;
  }
  return data;
}

const KIND = {
  "blank": ["Empty drive", "blank"],
  "partitioned": ["Not encrypted, unrecognised contents", "plain"],
  "evactis_b": ["Encrypted with Evactis", "encrypted"],
  "evactis_a?": ["Encrypted with Evactis (whole device), or unreadable data", "encrypted"],
  "evactis_unlocked": ["Unlocked", "unlocked"],
  "unreadable": ["Cannot be read", "blocked"],
};
function kindOf(d) {
  if (d.staging) return ["Staging drive for decryption", "plain"];
  if (!d.eligible && !d.unlocked) return ["Not available: " + d.blocked_reason, "blocked"];
  if (d.kind && d.kind.startsWith("plain:")) return ["Not encrypted (" + d.kind.slice(6) + ")", "plain"];
  return KIND[d.kind] || [d.kind, "plain"];
}

const STAGE = {
  starting: "Starting", encrypting: "Encrypting every sector of the drive",
  backing_up_header: "Saving the recovery header", setting_password: "Setting your password",
  proving_recovery: "Testing the recovery key", verifying: "Checking that the drive reads back correctly",
  deriving_key: "Checking the password", mounting: "Opening the files", changing: "Changing the password",
  restoring_embedded_backup: "Restoring the backup header", confirmed: "Starting the conversion",
  PREFLIGHT: "Checking the drive and the staging space", STAGING: "Copying your files to the staging drive",
  STAGED: "Checking the staged copy file by file", STAGED_VERIFIED: "Staged copy verified",
  REFORMATTING: "Removing encryption from the drive", RESTORING: "Copying your files back",
  VERIFYING: "Checking every file on the decrypted drive", CLEANUP: "Destroying the staging copy",
  COMPLETE: "Done",
  destroying_keys: "Destroying the encryption keys", wiping: "Overwriting every byte with zeros",
  verifying_wipe: "Reading every byte back to check it",
};
const stageText = (s) => STAGE[s] || (s && s.startsWith("restoring:") ? "Restoring access with the recovery key" : s);

// ------------------------------------------------------------------- views
function showView(name) {
  document.querySelectorAll(".views button").forEach((b) => {
    if (b.dataset.view === name) b.setAttribute("aria-current", "page"); else b.removeAttribute("aria-current");
  });
  $("view-drives").hidden = name !== "drives";
  $("view-history").hidden = name !== "history";
  if (name === "history") loadHistory();
}

async function loadHistory() {
  const rows = await api("GET", "/api/history?limit=300");
  const body = $("history-rows");
  body.replaceChildren(...rows.map((r) => el("tr", {},
    el("td", {}, new Date(r.ts * 1000).toLocaleString()),
    el("td", {}, r.action.replace(/_/g, " ")),
    el("td", { class: "outcome-" + r.outcome }, r.outcome + (r.detail && r.detail.error ? ": " + r.detail.error : "")),
    el("td", { class: "mono" }, r.serial || r.path || ""))));
  if (!rows.length) body.replaceChildren(el("tr", {}, el("td", { colspan: 4 }, "Nothing has happened yet.")));
}

// ------------------------------------------------------------------ drives
async function refresh() {
  try {
    S.drives = await api("GET", "/api/drives");
    $("health").textContent = "Ready" + (S.testMode ? " (TEST MODE)" : "");
    $("health").classList.remove("bad");
  } catch (e) {
    $("health").textContent = "Station service unavailable: " + e.message;
    $("health").classList.add("bad");
    return;
  }
  renderDrives();
  const d = S.drives.find((x) => x.path === S.selected);
  const sig = d ? JSON.stringify([d.kind, d.eligible, d.busy, d.unlocked]) : "none";
  if (sig !== S.panelSig && !document.querySelector("form.task")) { S.panelSig = sig; renderPanel(d); }
  else if (!d && S.selected) { S.selected = null; S.panelSig = null; renderPanel(null); }
}

function renderDrives() {
  const list = $("drive-list");
  $("drive-empty").hidden = S.drives.length > 0;
  list.replaceChildren(...S.drives.map((d) => {
    const [label, cls] = kindOf(d);
    return el("li", {}, el("button", {
      type: "button", class: "plate k-" + cls, "aria-pressed": String(d.path === S.selected),
      onclick: () => { S.selected = d.path; S.panelSig = null; renderDrives(); renderPanel(d); },
    },
    el("span", { class: "who" }, driveName(d) + ", " + gb(d.size_bytes)),
    el("span", { class: "serial" }, d.serial || "no serial"),
    el("span", { class: "state" }, d.busy ? "Working…" : label)));
  }));
}

function identityOf(d) {
  return { vendor: d.vendor, model: d.model, serial: d.serial, size_bytes: d.size_bytes, transport: d.transport };
}

function renderPanel(d) {
  const p = $("panel");
  if (!d) { p.replaceChildren(el("p", { class: "empty" }, "Select a drive to see what you can do with it.")); return; }
  const [label, cls] = kindOf(d);
  const head = [
    el("h2", {}, driveName(d)),
    el("div", { class: "identity" },
      el("span", { class: "big-serial" }, d.serial || "no serial number"),
      el("span", {}, gb(d.size_bytes)), el("span", {}, d.path)),
  ];
  const statusCls = { encrypted: "locked", unlocked: "unlocked", blocked: "blocked" }[cls] || "";
  let status = label;
  if (d.unlocked) status = "Unlocked. Files are open at " + d.unlocked.mountpoint + (d.unlocked.readonly ? " (read-only)" : "") + ". Lock it before unplugging.";
  if (d.busy) status = "An operation is running on this drive.";
  head.push(el("p", { class: "status-line " + statusCls }, status));
  const area = el("div", { id: "task-area" });
  const groups = [];
  const btn = (text, fn, extra) => el("button", { type: "button", class: "btn " + (extra || ""), onclick: fn, disabled: d.busy }, text);

  if (d.unlocked) {
    groups.push(group("Use", btn("Lock drive", () => doLock(d), "primary")));
  } else if (d.eligible) {
    if (cls === "encrypted") {
      groups.push(group("Use",
        btn("Unlock", () => taskUnlock(area, d), "primary"),
        btn("Safely remove", () => doEject(d))));
      groups.push(group("Security",
        btn("Check drive", () => taskPassword(area, d, "verify", "Check drive",
          "Writes a test file, reads it back and removes it, to confirm encryption works.")),
        btn("Change password", () => taskChangePassword(area, d)),
        btn("Forgot password", () => taskRecover(area, d)),
        btn("Repair after accidental format", () => taskPassword(area, d, "repair-header", "Repair drive header",
          "Use this if Windows was allowed to format or initialise the drive. It restores the header from the backup kept at the end of the drive."))));
      groups.push(group("Remove encryption", btn("Decrypt drive permanently…", () => taskDecrypt(area, d), "danger")));
      groups.push(group("Erase",
        btn("Erase: destroy the key…", () => taskErase(area, d, "crypto"), "danger"),
        btn("Wipe every byte…", () => taskErase(area, d, "wipe"), "danger")));
    } else {
      groups.push(group("Protect",
        btn("Encrypt this drive…", () => taskEncrypt(area, d), "primary"),
        btn("Safely remove", () => doEject(d))));
      if (cls === "plain") groups.push(group("Staging",
        btn("Use as staging drive", () => doStaging(d, "mount"))));
      if (d.kind !== "blank") groups.push(group("Erase", btn("Wipe every byte…", () => taskErase(area, d, "wipe"), "danger")));
    }
  } else if (d.staging) {
    head.push(el("p", { class: "note" }, "In use as a staging drive for decryption. Free space here holds an encrypted temporary copy."));
    groups.push(group("Staging", btn("Stop using as staging drive", () => doStaging(d, "unmount"))));
  } else {
    head.push(el("p", { class: "note" }, "Evactis never touches the Station's own system storage or drives that are in use."));
  }
  p.replaceChildren(...head, el("div", { class: "actions" }, ...groups), area);
}

function group(title, ...buttons) { return el("div", { class: "group" }, el("h3", {}, title), el("div", { class: "buttons" }, ...buttons)); }

// -------------------------------------------------------------- task forms
function taskForm(area, title, intro, fields, submitText, onsubmit, danger) {
  const errBox = el("div", { role: "alert" });
  const form = el("form", { class: "task", novalidate: true },
    el("h3", {}, title), intro ? (intro instanceof Node ? intro : el("p", {}, intro)) : null,
    ...fields, errBox,
    el("div", { class: "buttons" },
      el("button", { type: "submit", class: "btn primary" + (danger ? " danger" : "") }, submitText),
      el("button", { type: "button", class: "btn", onclick: () => { area.replaceChildren(); S.panelSig = null; } }, "Cancel")));
  form.addEventListener("submit", async (ev) => {
    ev.preventDefault();
    errBox.replaceChildren();
    try { await onsubmit(form); }
    catch (e) {
      const probs = e.detail && e.detail.problems;
      errBox.replaceChildren(probs ? el("ul", { class: "problems" }, probs.map((x) => el("li", {}, x)))
                                   : el("p", { class: "error" }, e.message));
    } finally {
      form.querySelectorAll("input[type=password]").forEach((i) => { i.value = ""; });
    }
  });
  area.replaceChildren(form);
  const first = form.querySelector("input,select");
  if (first) first.focus();
}
const pwField = (name, text, hint) => el("label", {}, text, hint ? el("span", { class: "hint" }, hint) : null,
  el("input", { type: "password", name, autocomplete: "off", required: true, maxlength: 128 }));
const val = (f, n) => f.elements[n].value;

function taskUnlock(area, d) {
  taskForm(area, "Unlock drive", null,
    [pwField("password", "Password"),
     el("label", { class: "choice" }, el("input", { type: "checkbox", name: "readonly" }), "Open read-only (nothing can be changed)")],
    "Unlock", async (f) => {
      const r = await api("POST", "/api/drives/unlock", { path: d.path, password: val(f, "password"), readonly: f.elements.readonly.checked });
      area.replaceChildren(); await runOperation(r.op_id, "Unlocking");
    });
}

function taskPassword(area, d, endpoint, title, intro) {
  taskForm(area, title, intro, [pwField("password", "Password")], title, async (f) => {
    const r = await api("POST", "/api/drives/" + endpoint, { path: d.path, password: val(f, "password") });
    area.replaceChildren(); await runOperation(r.op_id, title);
  });
}

function taskChangePassword(area, d) {
  taskForm(area, "Change password",
    "Note: on USB flash drives, an old password cannot be fully revoked by changing it. If an old password was exposed, decrypt and re-encrypt the drive instead.",
    [pwField("password", "Current password"),
     pwField("new_password", "New password", "At least 14 characters mixing letters, digits and symbols, or 5+ words."),
     pwField("new_password_confirm", "New password again")],
    "Change password", async (f) => {
      const r = await api("POST", "/api/drives/change-password", { path: d.path, password: val(f, "password"),
        new_password: val(f, "new_password"), new_password_confirm: val(f, "new_password_confirm") });
      area.replaceChildren(); await runOperation(r.op_id, "Changing password");
    });
}

function taskRecover(area, d) {
  taskForm(area, "Restore access with your recovery key",
    "Enter the recovery key that was shown when this drive was encrypted on this Station, then choose a new password.",
    [el("label", {}, "Recovery key", el("span", { class: "hint" }, "32 characters. Dashes and spaces are optional."),
       el("input", { type: "text", name: "recovery_key", class: "code", autocomplete: "off", spellcheck: "false", maxlength: 64 })),
     pwField("new_password", "New password", "At least 14 characters mixing letters, digits and symbols, or 5+ words."),
     pwField("new_password_confirm", "New password again")],
    "Restore access", async (f) => {
      const r = await api("POST", "/api/drives/recover", { path: d.path, recovery_key: val(f, "recovery_key"),
        new_password: val(f, "new_password"), new_password_confirm: val(f, "new_password_confirm") });
      f.elements.recovery_key.value = "";
      area.replaceChildren(); await runOperation(r.op_id, "Restoring access");
    });
}

function taskEncrypt(area, d) {
  const plain = d.kind && d.kind.startsWith("plain:");
  taskForm(area, "Encrypt this drive",
    el("p", { class: "warn" }, "Everything on this drive will be erased" + (plain ? ", including the files on it now" : "") +
      ". Every sector is overwritten with encrypted data, which can take hours on large drives."),
    [el("label", {}, "Layout",
       el("select", { name: "layout" },
         el("option", { value: "B" }, "Standard: one protected partition (recommended)"),
         el("option", { value: "A" }, "Whole device: no partition table at all"))),
     pwField("password", "Password for this drive", "At least 14 characters mixing letters, digits and symbols, or 5+ words."),
     pwField("password_confirm", "Password again"),
     el("label", {}, "Type the last 4 characters of the serial number to confirm",
       el("span", { class: "hint" }, "Serial: " + (d.serial || d.model || d.kname)),
       el("input", { type: "text", name: "confirm", class: "code", maxlength: 4, autocomplete: "off", spellcheck: "false" }))],
    "Erase and encrypt", async (f) => {
      if (val(f, "confirm") !== last4(d)) throw new Error("The confirmation does not match this drive's serial number. Nothing was erased.");
      const r = await api("POST", "/api/drives/encrypt", { path: d.path, identity: identityOf(d),
        password: val(f, "password"), password_confirm: val(f, "password_confirm"), layout: val(f, "layout") });
      area.replaceChildren(); await runOperation(r.op_id, "Encrypting drive");
    }, true);
}

// Crypto-erase destroys the key headers (seconds); a wipe also zeroes and
// reads back every byte (about as long as filling the drive twice).
async function taskErase(area, d, method) {
  let backups = [];
  try { backups = await api("GET", "/api/drives/header-backups?path=" + encodeURIComponent(d.path)); } catch (e) { backups = []; }
  const crypto = method === "crypto";
  const n = backups.length;
  const intro = el("div", {},
    el("p", { class: "warn" }, crypto
      ? "This destroys the drive's encryption key. Everything on it becomes permanently unreadable, even with the password or recovery key. Takes a few seconds."
      : "This destroys any encryption key, then overwrites every byte of the drive with zeros and reads it all back to check. Everything on it is lost. On a " +
        gb(d.size_bytes) + " drive this can take " + wipeEstimate(d.size_bytes) + "."),
    n ? el("p", {}, !d.serial && n > 1
          ? "This drive has no serial number, so the Station cannot tell which of " + plural(n, "header backup", "header backups") +
            " is this drive's. They will be kept; remove them by hand if they belong to this drive."
          : "The Station's " + plural(n, "header backup", "header backups") + " for this drive will also be deleted, so the recovery key cannot bring it back.")
      : null,
    el("p", { class: "note" }, "Flash drives keep spare memory that no software can reach, so traces of data written before encryption may survive. " +
      "For drives that held highly sensitive data, physically destroy them after erasing. Header backups you exported elsewhere still work with the recovery key: delete them too."));
  taskForm(area, crypto ? "Erase: destroy the key" : "Wipe every byte", intro,
    [el("label", {}, "Type the last 4 characters of the serial number",
       el("span", { class: "hint" }, "Serial: " + (d.serial || d.model || d.kname)),
       el("input", { type: "text", name: "confirm", class: "code", maxlength: 4, autocomplete: "off", spellcheck: "false" })),
     el("label", {}, "Type ERASE to continue",
       el("input", { type: "text", name: "word", class: "code", maxlength: 5, autocomplete: "off", spellcheck: "false" }))],
    crypto ? "Destroy the key" : "Wipe the drive", async (f) => {
      if (val(f, "confirm") !== last4(d)) throw new Error("The confirmation does not match this drive's serial number. Nothing was erased.");
      if (val(f, "word") !== "ERASE") throw new Error("Type ERASE in capitals to continue. Nothing was erased.");
      const r = await api("POST", "/api/drives/erase", { path: d.path, identity: identityOf(d), method, confirm: "ERASE" });
      area.replaceChildren();
      await runOperation(r.op_id, crypto ? "Erasing drive" : "Wiping drive", !crypto);
    }, true);
}
function wipeEstimate(bytes) {               // write ~20 MB/s and read ~60 MB/s: a typical USB 2/3 stick
  const mins = Math.max(1, Math.round((bytes / 20e6 + bytes / 60e6) / 60));
  return mins < 90 ? "about " + plural(mins, "minute", "minutes") : "about " + plural(Math.round(mins / 60), "hour", "hours");
}

async function taskDecrypt(area, d) {
  let staging = [];
  try { staging = await api("GET", "/api/staging"); } catch (e) { staging = []; }
  const options = staging.map((s) => el("option", { value: s.path },
    (s.local ? "This Station's own storage" : s.path) + " (" + gb(s.free_bytes) + " free)"));
  taskForm(area, "Decrypt drive permanently",
    el("div", {},
      el("p", {}, "This removes password protection for good. Afterwards anyone who has the drive can read its files, on any computer, without Evactis."),
      el("p", {}, "Your files are first copied to a staging location, which is itself encrypted, and checked file by file. Nothing on this drive changes until you confirm again after that check.")),
    [el("label", {}, "Staging location", el("span", { class: "hint" }, "Needs free space for all files on the drive. Plug in a second drive for large amounts."),
       options.length ? el("select", { name: "staging" }, ...options) : el("p", { class: "error" }, "No staging location is available.")),
     pwField("password", "Drive password")],
    "Copy and check files", async (f) => {
      if (!f.elements.staging) throw new Error("Connect a staging drive first.");
      const r = await api("POST", "/api/decrypt/start", { path: d.path, identity: identityOf(d),
        password: val(f, "password"), staging_dir: val(f, "staging") });
      area.replaceChildren(); await runOperation(r.op_id, "Preparing to decrypt");
    }, true);
}

async function doLock(d) {
  try { await api("POST", "/api/drives/lock", { path: d.path }); S.panelSig = null; refresh(); }
  catch (e) { alertSheet("Could not lock the drive", e.message + " Close any open files and try again."); }
}

async function doStaging(d, action) {
  try {
    await api("POST", "/api/staging/" + action, { path: d.path });
    alertSheet(action === "mount" ? "Staging drive ready" : "Staging drive released",
      action === "mount" ? "It now appears as a staging location when you decrypt a drive."
                         : "You can encrypt, remove or unplug it now.");
  } catch (e) { alertSheet("Could not change the staging drive", e.message); }
}

async function doEject(d) {
  try { await api("POST", "/api/drives/eject", { path: d.path }); alertSheet("Safe to remove", "You can unplug the drive now."); refresh(); }
  catch (e) { alertSheet("Could not remove the drive safely", e.message); }
}

// ------------------------------------------------------------- operations
function openSheet(title, ...content) {
  $("sheet-title").textContent = title;
  $("sheet-content").replaceChildren(...content.filter((c) => c !== null && c !== undefined));
  $("sheet").hidden = false;
}
function closeSheet() { $("sheet-content").replaceChildren(); $("sheet").hidden = true; S.panelSig = null; refresh(); }
function alertSheet(title, text) {
  openSheet(title, el("p", {}, text), el("div", { class: "buttons" }, el("button", { type: "button", class: "btn primary", onclick: closeSheet }, "Close")));
}

async function runOperation(opId, title, stoppable) {
  const bar = el("span");
  const stage = el("p", { class: "stage" }, "Starting");
  const pct = el("p", {}, "");
  const stop = stoppable ? el("div", { class: "buttons" }, el("button", { type: "button", class: "btn", onclick: async (ev) => {
    ev.target.disabled = true; ev.target.textContent = "Stopping…";
    try { await api("POST", "/api/ops/" + opId + "/cancel"); } catch (e) { ev.target.textContent = e.message; }
  } }, "Stop wiping")) : null;
  openSheet(title, el("div", { class: "meter", role: "progressbar", "aria-valuemin": 0, "aria-valuemax": 100 }, bar), pct, stage,
    el("p", { class: "note" }, "Keep the drive connected until this finishes."), stop);
  for (;;) {
    let op;
    try { op = await api("GET", "/api/ops/" + opId); }
    catch (e) { stage.textContent = "Lost contact with the Station service. Retrying…"; await sleep(2000); continue; }
    if (op.progress !== null && op.progress !== undefined) { bar.style.width = op.progress + "%"; pct.textContent = Math.floor(op.progress) + "%"; }
    stage.textContent = stageText(op.stage);
    if (op.state === "running") { await sleep(1000); continue; }
    if (op.state === "failed") return showFailure(title, op);
    if (op.state === "cancelled") return showStopped(op);
    if (op.state === "awaiting_confirmation") return confirmDecrypt(op);
    if (op.state === "succeeded" && op.recovery_key_available) return showRecoveryKey(op);
    return showSuccess(op);
  }
}
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

function erasedFacts(r) {
  if (!r || !r.keys_destroyed) return null;
  return el("p", {}, "The encryption keys were destroyed and checked" +
    (r.header_backups_deleted ? ", and " + plural(r.header_backups_deleted, "header backup was", "header backups were") + " deleted" : "") + ".");
}

function showStopped(op) {
  openSheet("Wipe stopped", el("p", {}, "The wipe was stopped before every byte was overwritten."), erasedFacts(op.result),
    el("div", { class: "buttons" }, el("button", { type: "button", class: "btn primary", onclick: closeSheet }, "Close")));
}

function showFailure(title, op) {
  openSheet(title + " did not complete",
    el("p", { class: "error" }, op.error.message),
    op.error.recovery ? el("p", {}, op.error.recovery) : null,
    erasedFacts(op.result),
    el("div", { class: "buttons" }, el("button", { type: "button", class: "btn primary", onclick: closeSheet }, "Close")));
}

function showSuccess(op) {
  const msg = {
    unlock: "Unlocked. Your files are open at " + (op.result && op.result.mountpoint) + ".",
    verify: "Encryption checked: a test file was written, read back and matched.",
    change_password: "Password changed and checked.",
    recover: "Access restored. The drive now opens with your new password.",
    repair_header: "Header repaired. The drive opens with your password again.",
    decrypt: "Decryption finished and every file was checked. The drive now works on any computer without a password.",
    erase_crypto: "The encryption key was destroyed and checked. The drive's contents can no longer be decrypted. It is now blank.",
    erase_wipe: "Every byte was overwritten with zeros and read back. The drive is now blank.",
  }[op.kind] || "Done.";
  const r = op.result || {};
  const extra = (op.kind || "").startsWith("erase_") ? [
    el("p", {}, r.header_backups_deleted ? plural(r.header_backups_deleted, "header backup was", "header backups were") + " deleted from the Station."
                                         : "The Station held no header backups for this drive."),
    r.header_backups_kept_ambiguous ? el("p", { class: "warn" }, plural(r.header_backups_kept_ambiguous, "header backup was", "header backups were") +
      " kept: this drive has no serial number, so the Station cannot tell which are its own.") : null,
    r.write_mb_per_s ? el("p", { class: "note" }, "Write speed: " + r.write_mb_per_s + " MB/s.") : null] : [];
  openSheet("Done", el("p", {}, msg), ...extra, el("div", { class: "buttons" }, el("button", { type: "button", class: "btn primary", onclick: closeSheet }, "Close")));
}

async function showRecoveryKey(op) {
  let key;
  try { key = (await api("POST", "/api/ops/" + op.op_id + "/recovery-key")).recovery_key; }
  catch (e) { return alertSheet("Recovery key unavailable", e.message); }
  const groups = key.split("-").map((g) => el("span", {}, g));
  const done = el("button", { type: "button", class: "btn primary", disabled: true, onclick: () => { groups.forEach((g) => { g.textContent = ""; }); closeSheet(); } }, "Done");
  const check = el("input", { type: "checkbox", onchange: (e) => { done.disabled = !e.target.checked; } });
  key = null;
  openSheet("Drive encrypted. Write down your recovery key",
    el("p", {}, "If the password is ever forgotten, this key restores access, on this Station only. It is shown once and is not stored anywhere."),
    el("div", { class: "recovery-key", "aria-label": "Recovery key" }, ...groups),
    el("p", { class: "note" }, "Keep it somewhere safe and separate from the drive. Anyone with this key can open the drive."),
    el("label", { class: "choice" }, check, "I have written down this recovery key"),
    el("div", { class: "buttons" }, done));
}

function confirmDecrypt(op) {
  const r = op.result || {};
  const err = el("div", { role: "alert" });
  const pw = el("input", { type: "password", autocomplete: "off", maxlength: 128 });
  const word = el("input", { type: "text", class: "code", autocomplete: "off", spellcheck: "false", maxlength: 16 });
  openSheet("Files copied and checked",
    el("p", {}, plural(r.files, "file", "files") + " in " + plural(r.dirs, "folder", "folders") + " (" + gb(r.bytes) + ") are copied to the staging location and checked."),
    el("p", { class: "warn" }, "Next, encryption is removed permanently. Anyone with the drive will be able to read these files."),
    el("label", {}, "Drive password", pw),
    el("label", {}, "Type DECRYPT to continue", word),
    err,
    el("div", { class: "buttons" },
      el("button", { type: "button", class: "btn primary danger", onclick: async () => {
        try {
          const res = await api("POST", "/api/decrypt/confirm", { op_id: op.op_id, password: pw.value, confirm: word.value });
          pw.value = ""; await runOperation(res.op_id, "Decrypting drive");
        } catch (e) { pw.value = ""; err.replaceChildren(el("p", { class: "error" }, e.message)); }
      } }, "Remove encryption permanently"),
      el("button", { type: "button", class: "btn", onclick: async () => {
        try { await api("POST", "/api/decrypt/cancel", { op_id: op.op_id });
              alertSheet("Decryption stopped", "Nothing on the drive was changed. It is still encrypted, and the staging copy has been destroyed."); }
        catch (e) { err.replaceChildren(el("p", { class: "error" }, e.message)); }
      } }, "Stop, keep the drive encrypted")));
  pw.focus();
}

// ------------------------------------------------ interrupted decryptions
async function checkPending() {
  let pending = [];
  try { pending = await api("GET", "/api/decrypt/pending"); } catch (e) { return; }
  const b = $("banner");
  if (!pending.length) { b.hidden = true; b.replaceChildren(); return; }
  if (!b.hidden) return;
  const j = pending[0];
  const serial = (j.identity && j.identity.serial) || "unknown";
  const drive = S.drives.find((d) => d.serial && d.serial === serial);
  const pw = el("input", { type: "password", autocomplete: "off", maxlength: 128, "aria-label": "Drive password" });
  const parts = [
    el("p", {}, "A decryption of drive " + serial + " was interrupted (" + stageText(j.state) + "). " +
      (drive ? "Enter the drive password to continue it." : "Connect that drive and its staging drive to continue.")),
    drive ? el("div", { class: "buttons" }, pw, el("button", { type: "button", class: "btn primary", onclick: async () => {
      try { const r = await api("POST", "/api/decrypt/resume", { journal: j.journal, path: drive.path, password: pw.value });
            pw.value = ""; b.hidden = true; await runOperation(r.op_id, "Resuming decryption"); }
      catch (e) { pw.value = ""; alertSheet("Could not resume", e.message); }
    } }, "Resume")) : null];
  b.replaceChildren(...parts.filter(Boolean));
  b.hidden = false;
}

// ------------------------------------------------------------------- start
function showSignedOut() {
  S.signedOut = true;
  $("sheet").hidden = true;
  $("signed-out").hidden = false;
  $("health").textContent = "Signed out";
}

// The launcher opens  http://127.0.0.1:8730/#launch=<token>. The token is read
// once, exchanged for an HttpOnly session cookie, and removed from the address
// bar and history so it is never shown or reused.
function takeLaunchToken() {
  const m = /^#launch=([A-Za-z0-9_-]{16,128})$/.exec(location.hash);
  history.replaceState(null, "", location.pathname);
  return m ? m[1] : null;
}

async function start() {
  document.querySelectorAll(".views button").forEach((b) => b.addEventListener("click", () => showView(b.dataset.view)));
  const launch = takeLaunchToken();
  for (;;) {
    try {
      if (launch && !S.csrf) {
        try { await api("POST", "/api/login", { token: launch }); }
        catch (e) { if (e.detail && e.detail.code === "bad_token") { showSignedOut(); return; } throw e; }
      }
      const s = await api("GET", "/api/session");
      S.csrf = s.csrf; S.testMode = !!s.test_mode;
      break;
    } catch (e) {
      if (S.signedOut) return;
      $("health").textContent = "Waiting for the Station service…"; await sleep(2000);
    }
  }
  await refresh();
  await checkPending();
  setInterval(() => { if (!S.signedOut) refresh(); }, 3000);
  setInterval(() => { if (!S.signedOut) checkPending(); }, 10000);
}
document.addEventListener("DOMContentLoaded", start);
