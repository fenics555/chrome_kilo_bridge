"use strict";
// Kilo Bridge MV3 — background service worker: единственный сетевой узел.
// Long-poll 20 с (wait меньше 30-с простоя SW), доставка задач в content.js,
// точечный trusted-click: attach -> Input.dispatchMouseEvent/dispatchDragEvent -> detach,
// MAIN-операции файлов: chrome.scripting.executeScript({world:"MAIN", files:["main_inject.js"]}).

const PULT = "http://127.0.0.1:11520";
const WAIT = 20;
const BASE_DELAY_MS = 5000;
const BACKOFF_CAP_MS = 30000;
const GUARD_STALE_MS = 60000;

let clientId = "";
let loopToken = "";
let loopRunning = false;
let loopRecord = null;
let backoffMs = BASE_DELAY_MS;
let quotaMs = 0;
const POLLS_INFLIGHT = new Set();

async function loadClient() {
  if (clientId) return clientId;
  const st = await chrome.storage.local.get("client_id");
  clientId = st.client_id || crypto.randomUUID();
  if (!st.client_id) await chrome.storage.local.set({ client_id: clientId });
  return clientId;
}

const LEASES = new Map();
const EXT_DEADLINE_MS = 9000;
const LEASE_TTL_MS = 11000;
const ATTACH_TIMEOUT_MS = 2000;
const ATTACH_RETRY_MS = 500;
const DETACH_DEADLINE_MS = 500;

function sleep(ms) {
  return new Promise((r) => setTimeout(r, ms));
}

function callWithTimeout(promise, ms) {
  return Promise.race([
    promise,
    new Promise((resolve, reject) => setTimeout(() => reject(new Error("attach_timeout")), ms))
  ]);
}

function classifyError(e) {
  const m = String((e && e.message) || e || "");
  if (/already attached/i.test(m)) return "debugger_conflict";
  if (/does not exist|no such target/i.test(m)) return "target_gone";
  if (/timeout/i.test(m)) return "attach_timeout";
  return m || "unknown";
}

async function acquireLease(tabId, taskId) {
  const cur = LEASES.get(tabId);
  if (cur && cur.task_id !== taskId) return { error: "debugger_conflict", owner: cur.task_id };
  if (cur) return cur;
  let last = "attach_timeout";
  for (let attempt = 0; attempt < 2; attempt++) {
    try {
      const lease = { tab_id: tabId, task_id: taskId, deadline: Date.now() + EXT_DEADLINE_MS, ttl_ms: LEASE_TTL_MS, attached: false };
      LEASES.set(tabId, lease);
      await callWithTimeout(chrome.debugger.attach({ tabId: tabId }, "1.3"), ATTACH_TIMEOUT_MS);
      lease.attached = true;
      return lease;
    } catch (e) {
      last = classifyError(e);
      LEASES.delete(tabId);
      if (last !== "attach_timeout" || attempt === 1) break;
      await sleep(ATTACH_RETRY_MS);
    }
  }
  return { error: last };
}

async function releaseLease(lease) {
  if (lease.attached) {
    try {
      await callWithTimeout(chrome.debugger.detach({ tabId: lease.tab_id }), DETACH_DEADLINE_MS);
    } catch {
      /* сессия уже закрыта */
    }
  }
  if (LEASES.get(lease.tab_id) === lease) LEASES.delete(lease.tab_id);
}

async function withLease(tabId, taskId, run) {
  const lease = await acquireLease(tabId, taskId);
  if (lease.error) return { ok: false, error: lease.error };
  if (Date.now() >= lease.deadline) {
    await releaseLease(lease);
    return { ok: false, error: "ext_timeout" };
  }
  try {
    return await run({ tabId: tabId });
  } catch (e) {
    return { ok: false, error: classifyError(e) };
  } finally {
    await releaseLease(lease);
  }
}

async function pierceSnapshot(target, selectors, text) {
  const norm = (s) => String(s || "").trim().toLowerCase();
  const words = norm(text).split(/\s+/).filter((w) => w.length > 3).map((w) => w.slice(0, 4));
  const doc = await chrome.debugger.sendCommand(target, "DOM.getDocument", { depth: -1, pierce: true });
  const nodes = [];
  for (const sel of (selectors || [])) {
    const q = await chrome.debugger.sendCommand(target, "DOM.querySelector", { nodeId: doc.root.nodeId, selector: sel, pierce: true });
    if (!q || !q.nodeId) continue;
    const box = await chrome.debugger.sendCommand(target, "DOM.getBoxModel", { nodeId: q.nodeId }).catch(() => null);
    const html = await chrome.debugger.sendCommand(target, "DOM.getOuterHTML", { nodeId: q.nodeId }).catch(() => "");
    const t = norm(html);
    if (words.length && !words.every((w) => t.includes(w))) continue;
    const rect = box && box.model ? [box.model.content[0], box.model.content[1], box.model.content[2] - box.model.content[0], box.model.content[3] - box.model.content[1]] : null;
    nodes.push({ backend_node_id: q.nodeId, rect: rect, text: String(html || "").slice(0, 200) });
  }
  return { ok: true, nodes: nodes };
}

// attach_file по закрытому shadow: document.querySelector не видит input — только CDP-путь.
async function setFilesCdp(target, selectors, paths) {
  const snap = await pierceSnapshot(target, selectors, "");
  const node = snap && snap.nodes && snap.nodes[0];
  if (!node) return { ok: false, error: "NO_FILE_INPUT" };
  const desc = await chrome.debugger.sendCommand(target, "DOM.describeNode", { nodeId: node.backend_node_id }).catch(() => null);
  const backend = desc && desc.node && desc.node.backendNodeId;
  if (!backend) return { ok: false, error: "NO_BACKEND_NODE_ID", node_id: node.backend_node_id };
  await chrome.debugger.sendCommand(target, "DOM.setFileInputFiles", { backendNodeId: backend, files: paths });
  const obj = await chrome.debugger.sendCommand(target, "DOM.resolveNode", { nodeId: node.backend_node_id }).catch(() => null);
  if (obj && obj.objectId) {
    await chrome.debugger.sendCommand(target, "Runtime.enable").catch(() => null);
    await chrome.debugger.sendCommand(target, "Runtime.callFunctionOn", {
      objectId: obj.objectId,
      functionDeclaration: "function() { this.dispatchEvent(new Event('change', { bubbles: true })); }"
    }).catch(() => null);
  }
  return { ok: true, count: paths.length, backend_node_id: backend };
}

async function apiPoll(op, tabId, wait, url) {
  const inflightKey = String(tabId || "");
  if (inflightKey && POLLS_INFLIGHT.has(inflightKey)) return null;
  if (inflightKey) POLLS_INFLIGHT.add(inflightKey);
  try {
    const u = new URL(PULT + "/api/ext/poll");
    u.searchParams.set("wait", String(wait || WAIT));
    u.searchParams.set("client_id", await loadClient());
    if (tabId) u.searchParams.set("tab_id", String(tabId));
    if (op) u.searchParams.set("op", op);
    if (url) u.searchParams.set("url", String(url));
    let r;
    try {
      r = await fetch(u.toString(), { headers: { "X-Ext-Version": chrome.runtime.getManifest().version }, signal: AbortSignal.timeout((WAIT + 6) * 1000) });
    } catch {
      return { error: "network" };
    }
    const backoffSec = Number(r.headers.get("X-KB-Backoff") || 0);
    const build = r.headers.get("X-Ext-Build") || "";
    if (r.status === 204) {
      if (build) await extBuildCheck(build);
      return backoffSec ? { backoff: backoffSec } : null;
    }
    const j = await r.json().catch(() => null);
    if (!j) return null;
    if (backoffSec) j.backoff = backoffSec;
    if (build) j.kb_build = build;
    if (j.target_domain) {
      try { await chrome.storage.local.set({ kb_target_domain: j.target_domain }); } catch (e) { }
    }
    return j;
  } finally {
    if (inflightKey) POLLS_INFLIGHT.delete(inflightKey);
  }
}

async function report(taskId, status, payload) {
  let r;
  try {
    r = await fetch(PULT + "/api/ext/result", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ task_id: taskId, status: status, payload: payload || null,
        trace_id: payload && payload.trace_id, duration_ms: payload && payload.duration_ms })
    });
  } catch {
    return { ok: false, error: "report fetch failed" };
  }
  const out = r.json().catch(() => ({ ok: false, error: "bad json" }));
  await recheckPendingBuild();
  return out;
}

// #3 (клиентская часть auto-reload): baseline kb_last_reloaded_build и счётчик
// kb_reload_attempts — в storage.local, чтобы переживать chrome.runtime.reload(); target
// (baseline+attempts) пишется ДО reload(). kb_reload_pending остаётся в storage.session.
// Защита reload-loop: на тот же build повторно не reload'ить, backoff 1 reload
// на build; повторное несовпадение в тот же цикл — лог BUILD_MISMATCH_PERSISTENT.
// #5/#6: reload только когда нет активной inflight/active read — иначе kb_reload_pending,
// перепроверка после submit_result.
function activeWork() {
  return POLLS_INFLIGHT.size > 0 || LEASES.size > 0;
}

// Fix 3 (§10): attempts[build] = timestamp; при записе прунинг — последние 10 по значению
// (sort desc, slice(0,10)); legacy не-timestamp значения не ломают сравнение (Number(x)).
function pruneAttempts(attempts, key) {
  const fresh = Object.assign({}, attempts, { [key]: Date.now() });
  const out = {};
  for (const k of Object.keys(fresh).sort((a, b) => Number(fresh[b] || 0) - Number(fresh[a] || 0)).slice(0, 10)) out[k] = fresh[k];
  return out;
}

async function extBuildCheck(build) {
  if (!build) return;
  let st;
  try {
    st = await chrome.storage.local.get(["kb_last_reloaded_build", "kb_reload_attempts"]);
  } catch (e) { return; /* local storage недоступна */ }
  const last = st.kb_last_reloaded_build || "";
  if (!last) {
    try { await chrome.storage.local.set({ kb_last_reloaded_build: build, kb_expected_version: manifestVer() }); } catch (e) { }
    return;
  }
  if (last === build) return;
  const attempts = st.kb_reload_attempts || {};
  if (attempts[build]) {
    console.error("[kb] BUILD_MISMATCH_PERSISTENT last=" + last + " build=" + build);
    try { await chrome.storage.session.set({ kb_reload_pending: null }); } catch (e) { }
    return;
  }
  if (activeWork()) {
    try { await chrome.storage.session.set({ kb_reload_pending: { build: build, at: Date.now() } }); } catch (e) { }
    console.log("[kb] build mismatch deferred: " + last + " != " + build);
    return;
  }
  try {
    await chrome.storage.local.set({
      kb_last_reloaded_build: build,
      kb_expected_version: manifestVer(),
      kb_reload_attempts: pruneAttempts(attempts, build)
    });
    try { await chrome.storage.session.set({ kb_reload_pending: null }); } catch (e) { }
  } catch (e) { }
  console.log("[kb] ext_build mismatch " + last + " -> " + build + ": chrome.runtime.reload()");
  try { chrome.runtime.reload(); } catch (e) { console.error("[kb] reload failed", e); }
}

async function recheckPendingBuild() {
  try {
    const st = await chrome.storage.session.get("kb_reload_pending");
    const pend = st && st.kb_reload_pending;
    if (pend && pend.build && !activeWork()) await extBuildCheck(pend.build);
  } catch (e) { /* session storage недоступна */ }
}

// Fix 2: kb_expected_version митигация — при записи baseline пишем ожидаемую manifest-версию;
// Fix 4 (§10): без флага — сверка на каждом mainLoop (функция идемпотентна: ver===exp ->
// return, attempts[build] -> return).
function manifestVer() { try { return chrome.runtime.getManifest().version || ""; } catch (e) { return ""; } }
async function checkExpectedVersion() {
  try {
    const st = await chrome.storage.local.get(["kb_last_reloaded_build", "kb_expected_version", "kb_reload_attempts"]);
    const exp = st.kb_expected_version || "";
    const ver = manifestVer();
    if (!exp || !ver || ver === exp) return;
    const attempts = st.kb_reload_attempts || {};
    const build = st.kb_last_reloaded_build || "";
    if (build && attempts[build]) return;
    console.log("[kb] Fix 2 kb_expected_version drift: expected " + exp + " manifest " + ver);
    try { await chrome.storage.local.set({ kb_reload_attempts: pruneAttempts(attempts, build) }); } catch (e) { }
    try { chrome.runtime.reload(); } catch (e) { console.error("[kb] reload failed", e); }
  } catch (e) { /* local storage недоступна */ }
}

async function deliver(task) {
  const tabId = Number(task.tab_id);
  try {
    const res = await chrome.tabs.sendMessage(tabId, { type: "task", task: task });
    return await report(task.task_id, (res && res.status) || "ok", res && res.payload);
  } catch (e) {
    const key = "kb_injected:" + tabId;
    let injected = false;
    try {
      const st = await chrome.storage.session.get(key);
      injected = !!st[key];
    } catch (e1) { /* session storage недоступна */ }
    if (injected) {
      return await report(task.task_id, "error", { error: "content unreachable: " + String(e && e.message) });
    }
    try {
      await chrome.scripting.executeScript({ target: { tabId: tabId }, files: ["content.js"] });
      try { await chrome.storage.session.set({ [key]: 1 }); } catch (e1) { /* session storage недоступна */ }
      await new Promise((r) => setTimeout(r, 400));
      const res2 = await chrome.tabs.sendMessage(tabId, { type: "task", task: task });
      return await report(task.task_id, (res2 && res2.status) || "ok", res2 && res2.payload);
    } catch (e2) {
      return await report(task.task_id, "error", { error: "content unreachable: " + String(e2 && e2.message) });
    }
  }
}

async function runMain(tabId, action, args) {
  await chrome.scripting.executeScript({ target: { tabId: tabId }, world: "MAIN", files: ["main_inject.js"] });
  const inj = await chrome.scripting.executeScript({
    target: { tabId: tabId },
    world: "MAIN",
    func: (a) => window.__kbMain(a.action, a.args),
    args: [{ action: action, args: args }]
  });
  return (inj && inj[0] && inj[0].result) || null;
}

async function trustedEvent(tabId, kind, params, taskId) {
  const target = { tabId: tabId };
  const lease = await acquireLease(tabId, taskId);
  if (lease.error) return { ok: false, error: lease.error };
  if (Date.now() >= lease.deadline) {
    await releaseLease(lease);
    return { ok: false, error: "ext_timeout" };
  }
  try {
    if (params.intercept_chooser) {
      await chrome.debugger.sendCommand(target, "Page.enable");
      await chrome.debugger.sendCommand(target, "Page.setInterceptFileChooserDialog", { enabled: true });
    }
    if (kind === "hover") {
      await chrome.debugger.sendCommand(target, "Input.dispatchMouseEvent", {
        type: "mouseMoved", x: params.x, y: params.y, button: "none", buttons: 0
      });
    } else     if (kind === "mouse" || kind === "click") {
      for (const type of ["mousePressed", "mouseReleased"]) {
        await chrome.debugger.sendCommand(target, "Input.dispatchMouseEvent", {
          type: type, x: params.x, y: params.y, button: "left", buttons: type === "mousePressed" ? 1 : 0, clickCount: 1
        });
      }
    } else if (kind === "key") {
      const vk = { Enter: 13, Escape: 27, Tab: 9, Backspace: 8, Delete: 46 };
      const key = vk[params.key] ? params.key : "Enter";
      await chrome.debugger.sendCommand(target, "Input.dispatchKeyEvent", {
        type: "keyDown", key: key, code: key, windowsVirtualKeyCode: vk[key], text: key === "Enter" ? "\r" : undefined
      });
      await chrome.debugger.sendCommand(target, "Input.dispatchKeyEvent", {
        type: "keyUp", key: key, code: key, windowsVirtualKeyCode: vk[key]
      });
    } else if (kind === "drag") {
      await chrome.debugger.sendCommand(target, "Input.dispatchDragEvent", {
        type: params.type || "drop", x: params.x, y: params.y
      });
    }
  } finally {
    await releaseLease(lease);
  }
  return { ok: true };
}

async function tabsOp(action, p) {
  try {
    if (action === "list") {
      const tabs = await chrome.tabs.query({});
      return { ok: true, tabs: tabs.map((t) => ({ tab_id: String(t.id), title: t.title || "", url: t.url || "",
                                                  active: !!t.active, window_id: t.windowId })) };
    }
    if (action === "open") {
      const url = p.url || "about:blank";
      const t = await chrome.tabs.create({ url: url, active: p.active !== false });
      return { ok: true, tab_id: String(t.id), url: t.url || url };
    }
    if (action === "switch") {
      const id = Number(p.tab_id);
      if (!id) return { ok: false, error: "NO_TAB_ID" };
      await chrome.tabs.update(id, { active: true });
      const t = await chrome.tabs.get(id);
      if (t && t.windowId) await chrome.windows.update(t.windowId, { focused: true });
      return { ok: true, tab_id: String(id), url: (t && t.url) || "" };
    }
    if (action === "navigate") {
      const id = Number(p.tab_id);
      if (!id) return { ok: false, error: "NO_TAB_ID" };
      if (!p.url) return { ok: false, error: "NO_URL" };
      await chrome.tabs.update(id, { url: p.url });
      return { ok: true, tab_id: String(id), url: p.url };
    }
    return { ok: false, error: "BAD_ACTION", action: action };
  } catch (e) {
    return { ok: false, error: String((e && e.message) || e) };
  }
}


chrome.runtime.onMessage.addListener((msg, sender, sendResponse) => {
  (async () => {
    try {
      if (msg.op === "result") {
        sendResponse(await report(msg.task_id, msg.status, msg.payload));
      } else if (msg.op === "heartbeat" && sender.tab) {
        // §10 2.2.0 (телеметрия А): длинный read/attach будит beat по task.payload.trace_id (30 с троттл)
        beatTab = String(sender.tab.id);
        beatTrace = String(msg.trace_id || beatTrace);
        await sendHeartbeat();
        sendResponse({ ok: true });
      } else if (msg.op === "main" && sender.tab) {
        sendResponse(await runMain(sender.tab.id, msg.action, msg.args));
      } else if (msg.op === "poll" && sender.tab) {
        const resp = await apiPoll(msg.resume ? "resume" : null, sender.tab.id, 1, sender.tab.url);
        sendResponse({ task: resp && resp.task, target_domain: resp && resp.target_domain });
      } else if (msg.op === "activate" && sender.tab) {
        await chrome.tabs.update(sender.tab.id, { active: true });
        if (sender.tab.windowId) await chrome.windows.update(sender.tab.windowId, { focused: true });
        sendResponse({ ok: true });
      } else if (msg.op === "tabs" && sender.tab) {
        sendResponse(await tabsOp(msg.action, { ...(msg.params || {}), tab_id: (msg.params && msg.params.tab_id) || sender.tab.id }));
      } else if ((msg.op === "click" || msg.op === "drag" || msg.op === "key" || msg.op === "hover") && sender.tab) {
        sendResponse(await trustedEvent(sender.tab.id, msg.op, msg.params || {}, msg.task_id));
      } else if (msg.op === "pierce" && sender.tab) {
        sendResponse(await withLease(sender.tab.id, msg.task_id, (target) => pierceSnapshot(target, msg.selectors, msg.text)));
      } else if (msg.op === "setfiles" && sender.tab) {
        sendResponse(await withLease(sender.tab.id, msg.task_id, (target) => setFilesCdp(target, [msg.selector], msg.paths || [])));
      } else {
        sendResponse({ ok: false, error: "unknown op: " + msg.op });
      }
    } catch (e) {
      sendResponse({ ok: false, error: String(e && e.message) });
    }
  })();
  return true;
});

async function pickTab() {
  try {
    const tabs = await chrome.tabs.query({ url: [
      "https://chat.deepseek.com/*", "https://chat.qwen.ai/*", "https://www.google.com/*",
      "https://chat.google.com/*", "https://www.giga.chat/*", "https://alice.yandex.ru/*",
      "https://kimi.com/*", "https://longcat.ai/*"
    ] });
    if (!tabs.length) return null;
    const dom = String((await chrome.storage.local.get("kb_target_domain")).kb_target_domain || "").toLowerCase();
    const onTarget = (t) => dom && String(t.url || "").toLowerCase().includes(dom);
    const activeTarget = tabs.find((t) => t.active && onTarget(t));
    if (activeTarget) return activeTarget.id;
    const byTarget = tabs.find(onTarget);
    return (byTarget || tabs[0]).id;
  } catch (e) { return null; }
}

// Fix 4: S1 guard удалён — после reload loopToken="" и свежий stale-rec в storage.session
// давал false-negative (цикл затухал). MV3 — один SW на расширение; single-instance
// обеспечивают loopRunning + POLLS_INFLIGHT.
async function claimMainLoop() { return true; }

function errorBackoff() {
  const delay = backoffMs;
  backoffMs = Math.min(backoffMs * 2, BACKOFF_CAP_MS);
  return delay;
}

// §10 2.2.0 (телеметрия А): heartbeat каждые 30 с (пульс mainLoop-alarm), GET без тела; mainLoop/apiPoll не ломает.
let lastBeatAt = 0;
let beatTab = "";
let beatTrace = "";
async function sendHeartbeat() {
  if (Date.now() - lastBeatAt < 30000) return;
  lastBeatAt = Date.now();
  const qs = "?client_id=" + encodeURIComponent(await loadClient())
    + (beatTab ? "&tab_id=" + beatTab + "&trace_id=" + encodeURIComponent(beatTrace || "") : "");
  try { await fetch(PULT + "/api/heartbeat" + qs); } catch (e) { /* offline — следующий цикл */ }
}

async function mainLoop() {
  if (loopRunning) return;
  await checkExpectedVersion(); // Fix 4 (§10): без флага — идемпотентна, каждый цикл
  // Вариант А (слово владельца 02.01.2027 13:05): ручной ↻ обновил manifest, но exp пишется
  // только baseline-путём кодового reload — после check (не «съедая» mismatch при пустом
  // attempts[build]) ресинкать expected к фактическому manifestVer().
  try {
    const stA = await chrome.storage.local.get("kb_expected_version");
    const expA = stA.kb_expected_version || "";
    const verA = manifestVer();
    if (verA && expA && verA !== expA) {
      await chrome.storage.local.set({ kb_expected_version: verA });
      console.log("[kb] kb_expected_version resync " + expA + " -> " + verA);
    }
  } catch (e) { /* local storage недоступна */ }
  if (!(await claimMainLoop())) return;
  await sendHeartbeat(); // §10 2.2.0: не ломает poll-путь, ошибка offline гасится
  loopRunning = true;
  let nextDelay = backoffMs;
  try {
    await loadClient();
    const pollTab = await pickTab();
    beatTab = String(pollTab || beatTab || "");
    let pollUrl = "";
    try { const tb = pollTab ? await chrome.tabs.get(pollTab) : null; pollUrl = (tb && tb.url) || ""; } catch (e) { }
    console.log("[kb] v1.0.1 poll tab=" + String(pollTab) + " at " + Date.now());
    const resp = await apiPoll(null, pollTab, WAIT, pollUrl);
    // Fix 1: quiet 204-cycle must recheck pending (recheckPendingBuild was report()-only)
    await recheckPendingBuild();
    if (loopRecord) {
      loopRecord.last_poll = Date.now();
      try { await chrome.storage.session.set({ kb_mainloop_active: loopRecord }); } catch (e) { }
    }
    if (resp && (resp.error === "TOO_MANY_POLLS" || resp.error === "network")) {
      nextDelay = errorBackoff();
    } else {
      backoffMs = BASE_DELAY_MS;
      nextDelay = backoffMs;
    }
    if (resp && resp.chat_state === "quota_exceeded") quotaMs = 60000;
    else if (resp && resp.backoff) quotaMs = Math.max(1, Number(resp.backoff) || 60) * 1000;
    else quotaMs = 0;
    const task = resp && resp.task;
    console.log("[kb] poll done", !!task);
    if (task) {
      try { await chrome.storage.session.set({ kb_last_inflight: { tab_id: pollTab, task_id: task.task_id } }); } catch (e) {}
      await deliver(task);
      try { await chrome.storage.session.set({ kb_last_inflight: null }); } catch (e) {}
    }
    await extBuildCheck(resp && (resp.kb_build || resp.ext_build));
  } catch (e) {
    const msg = String((e && e.message) || e);
    console.error("[kb] poll error", msg);
    nextDelay = errorBackoff();
    try { await chrome.storage.local.set({ kb_last_error: msg, kb_last_error_at: Date.now() }); } catch (x) {}
  } finally {
    loopRunning = false;
    setTimeout(() => mainLoop(), quotaMs || nextDelay);
  }
}

async function resumeLast() {
  try {
    const st = await chrome.storage.session.get("kb_last_inflight");
    const last = st.kb_last_inflight;
    if (!last || !last.tab_id || !last.task_id) return;
    try { await chrome.storage.session.set({ kb_last_inflight: null }); } catch (e) {}
    const resp = await apiPoll("resume", Number(last.tab_id), 1, "");
    const task = resp && resp.task;
    if (task && task.task_id === last.task_id && task.state !== "stale_after_reload" && task.state !== "done") await deliver(task);
  } catch (e) { /* пульт или storage недоступны */ }
}

// Пульс SW: alarm 0.5 мин + Port на время активной задачи (offscreen SW не держит).
try { chrome.alarms.create("kb-pulse", { periodInMinutes: 0.5 }); } catch (e) { console.error("[kb] alarms", e); }
chrome.alarms.onAlarm.addListener(() => { mainLoop(); });
chrome.runtime.onStartup.addListener(() => { mainLoop(); });
chrome.runtime.onInstalled.addListener(() => { mainLoop(); });
chrome.runtime.onConnect.addListener((port) => {
  port.onDisconnect.addListener(() => { mainLoop(); });
});
resumeLast();
mainLoop();
