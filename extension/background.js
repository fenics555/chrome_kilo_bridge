"use strict";
// Kilo Bridge MV3 — background service worker: единственный сетевой узел.
// Long-poll 20 с (wait меньше 30-с простоя SW), доставка задач в content.js,
// точечный trusted-click: attach -> Input.dispatchMouseEvent/dispatchDragEvent -> detach,
// MAIN-операции файлов: chrome.scripting.executeScript({world:"MAIN", files:["main_inject.js"]}).

const PULT = "http://127.0.0.1:11520";
const WAIT = 20;

let clientId = "";

async function loadClient() {
  if (clientId) return clientId;
  const st = await chrome.storage.local.get("client_id");
  clientId = st.client_id || crypto.randomUUID();
  if (!st.client_id) await chrome.storage.local.set({ client_id: clientId });
  return clientId;
}

async function apiPoll(op, tabId, wait) {
  const u = new URL(PULT + "/api/ext/poll");
  u.searchParams.set("wait", String(wait || WAIT));
  u.searchParams.set("client_id", await loadClient());
  if (tabId) u.searchParams.set("tab_id", String(tabId));
  if (op) u.searchParams.set("op", op);
  let r;
  try {
    r = await fetch(u.toString(), { signal: AbortSignal.timeout((WAIT + 6) * 1000) });
  } catch {
    return null;
  }
  if (r.status === 204) return null;
  const j = await r.json().catch(() => null);
  return j && j.task ? j.task : null;
}

async function report(taskId, status, payload) {
  let r;
  try {
    r = await fetch(PULT + "/api/ext/result", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ task_id: taskId, status: status, payload: payload || null })
    });
  } catch {
    return { ok: false, error: "report fetch failed" };
  }
  return r.json().catch(() => ({ ok: false, error: "bad json" }));
}

async function deliver(task) {
  const tabId = Number(task.tab_id);
  try {
    const res = await chrome.tabs.sendMessage(tabId, { type: "task", task: task });
    return await report(task.task_id, (res && res.status) || "ok", res && res.payload);
  } catch (e) {
    return await report(task.task_id, "error", { error: "content unreachable: " + String(e && e.message) });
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

async function trustedEvent(tabId, kind, params) {
  const target = { tabId: tabId };
  await chrome.debugger.attach(target, "1.3");
  try {
    if (params.intercept_chooser) {
      await chrome.debugger.sendCommand(target, "Page.enable");
      await chrome.debugger.sendCommand(target, "Page.setInterceptFileChooserDialog", { enabled: true });
    }
    if (kind === "hover") {
      await chrome.debugger.sendCommand(target, "Input.dispatchMouseEvent", {
        type: "mouseMoved", x: params.x, y: params.y, button: "none", buttons: 0
      });
    } else if (kind === "mouse" || kind === "click") {
      await chrome.debugger.sendCommand(target, "Input.dispatchMouseEvent", {
        type: "mouseMoved", x: params.x, y: params.y, button: "none", buttons: 0
      });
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
    await chrome.debugger.detach(target);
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
      } else if (msg.op === "main" && sender.tab) {
        sendResponse(await runMain(sender.tab.id, msg.action, msg.args));
      } else if (msg.op === "poll" && sender.tab) {
        sendResponse({ task: await apiPoll(msg.resume ? "resume" : null, sender.tab.id, 1) });
      } else if (msg.op === "activate" && sender.tab) {
        await chrome.tabs.update(sender.tab.id, { active: true });
        if (sender.tab.windowId) await chrome.windows.update(sender.tab.windowId, { focused: true });
        sendResponse({ ok: true });
      } else if (msg.op === "tabs" && sender.tab) {
        sendResponse(await tabsOp(msg.action, { ...(msg.params || {}), tab_id: (msg.params && msg.params.tab_id) || sender.tab.id }));
      } else if ((msg.op === "click" || msg.op === "drag" || msg.op === "key" || msg.op === "hover") && sender.tab) {
        sendResponse(await trustedEvent(sender.tab.id, msg.op, msg.params || {}));
      } else {
        sendResponse({ ok: false, error: "unknown op: " + msg.op });
      }
    } catch (e) {
      sendResponse({ ok: false, error: String(e && e.message) });
    }
  })();
  return true;
});

async function mainLoop() {
  await loadClient();
  const task = await apiPoll(null, null, WAIT);
  if (task) await deliver(task);
}

// Пульс SW: alarm 0.5 мин + Port на время активной задачи (offscreen SW не держит).
chrome.alarms.create("kb-pulse", { periodInMinutes: 0.5 });
chrome.alarms.onAlarm.addListener(() => { mainLoop(); });
chrome.runtime.onConnect.addListener((port) => {
  port.onDisconnect.addListener(() => { mainLoop(); });
});
mainLoop();
