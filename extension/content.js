"use strict";
// Kilo Bridge MV3 — content script (ISOLATED, оркестратор).
// Единый источник правил — selectors.json (fetch через chrome.runtime.getURL).
// Файловые операции выполняются в MAIN (main_inject.js), trusted-события — через debugger в background.

const SEL = { platforms: {} };

async function loadSel() {
  if (!SEL._loaded) {
    const r = await fetch(chrome.runtime.getURL("selectors.json"));
    const j = await r.json();
    Object.assign(SEL, j);
    SEL._loaded = true;
  }
  return SEL;
}

function platform() {
  for (const [name, p] of Object.entries(SEL.platforms)) {
    if (location.hostname.includes(name)) return p;
  }
  return null;
}

function firstMatch(selectors) {
  for (const s of selectors) {
    const el = document.querySelector(s);
    if (el) return el;
  }
  return null;
}

// bounded-wait: меню/файловый input раскрывается с задержкой (Google AI Mode ~1.2–1.5 с).
async function waitMatch(selectors, timeoutMs, stepMs) {
  const deadline = Date.now() + timeoutMs;
  for (;;) {
    const el = firstMatch(selectors);
    if (el) return el;
    if (Date.now() >= deadline) return null;
    await new Promise((r) => setTimeout(r, stepMs));
  }
}

async function waitText(selector, text, timeoutMs, stepMs) {
  const norm = (s) => String(s || "").trim().toLowerCase();
  const words = norm(text).split(/\s+/).filter((w) => w.length > 3).map((w) => w.slice(0, 4));
  const matches = (t) => {
    if (norm(t) === norm(text)) return true;
    return words.length > 0 && words.every((w) => norm(t).includes(w));
  };
  const deadline = Date.now() + timeoutMs;
  for (;;) {
    for (const el of document.querySelectorAll(selector)) {
      if (matches(el.textContent)) return el;
    }
    if (Date.now() >= deadline) return null;
    await new Promise((r) => setTimeout(r, stepMs));
  }
}

function post(op, args) {
  return chrome.runtime.sendMessage({ op: op, ...args });
}

function nativeSet(el, text) {
  if (el instanceof HTMLTextAreaElement || el instanceof HTMLInputElement) {
    const proto = Object.getPrototypeOf(el);
    const setter = Object.getOwnPropertyDescriptor(proto, "value").set;
    setter.call(el, text);
  } else {
    el.focus();
    document.execCommand("insertText", false, text);
  }
  el.dispatchEvent(new Event("input", { bubbles: true }));
  el.dispatchEvent(new Event("change", { bubbles: true }));
}

function readAnswer(p) {
  const sel = (p && p.read) ? [p.read] : SEL.read_selectors;
  for (const s of sel) {
    const els = document.querySelectorAll(s);
    if (els.length) {
      const el = els[els.length - 1];
      return { text: (el.textContent || "").trim(), node: selOf(el) };
    }
  }
  return { error: "NO_READ_NODE" };
}

function selOf(el) {
  return el.tagName.toLowerCase() + (el.className ? "." + String(el.className).trim().split(/\s+/)[0] : "");
}

// Универсальный критерий принятия файла: leaf-элемент с именем файла в composer-зоне.
function findLeaf(fileName, input, button) {
  let zone = input;
  for (let i = 0; i < (SEL.leaf_rules.max_lift || 6) && zone && zone.parentElement; i++) {
    zone = zone.parentElement;
    if (["footer", "header", "nav", "aside"].includes(zone.tagName.toLowerCase())) break;
    if (button && zone.contains(button)) break;
  }
  if (!zone) return null;
  for (const el of zone.querySelectorAll("*")) {
    const t = el.textContent.trim();
    if ((t === fileName || t.includes(fileName)) && !el.querySelector("*")) return el;
  }
  return null;
}

async function clickElement(el, via, extra) {
  if (via === "debugger") {
    const r = el.getBoundingClientRect();
    const resp = await post("click", { params: { x: Math.round(r.x + r.width / 2), y: Math.round(r.y + r.height / 2), intercept_chooser: !!(extra && extra.intercept_chooser) } });
    if (!resp || resp.ok === false) return { ok: false, error: "TRUSTED_CLICK_FAILED", detail: resp && resp.error };
    return resp;
  }
  el.click();
  return { ok: true };
}

async function execTask(task) {
  const p = await loadSel();
  const pl = platform();
  const cmd = task.payload.cmd;

  if (cmd === "read") {
    let prev = null, cur = null;
    for (let i = 0; i < 8; i++) {
      cur = readAnswer(pl);
      const t = (cur && cur.text) || "";
      if (t && t === prev) return { status: "ok", payload: { ...cur, stable: true } };
      prev = t;
      await new Promise((r) => setTimeout(r, 600));
    }
    const last = cur || readAnswer(pl);
    return { status: "ok", payload: { ...last, stable: false } };
  }

  if (cmd === "send") {
    const text = String(task.payload.text || "");
    const input = firstMatch(pl && pl.input ? [pl.input] : p.input_selectors);
    if (!input) return { status: "error", payload: { error: "NO_INPUT" } };
    nativeSet(input, text);
    input.focus();
    const cleared = async () => {
      for (let i = 0; i < 8; i++) {
        await new Promise((r) => setTimeout(r, 150));
        if (!String(input.value || "").trim()) return true;
      }
      return false;
    };
    const k = await post("key", {});
    if (k && k.ok && await cleared()) return { status: "ok", payload: { send_ok: true, via: "key" } };
    let button = firstMatch((pl && pl.send_button ? [pl.send_button] : []).concat(p.send_button_selectors));
    if (!button && pl && pl.composer) {
      const zone = input.closest(pl.composer);
      if (zone) {
        const btns = zone.querySelectorAll("button");
        if (btns.length) button = btns[btns.length - 1];
      }
    }
    if (!button) return { status: "error", payload: { error: "NO_POST_FACTUM", detail: "Enter не очистил поле, кнопки нет", text_len: text.length } };
    if ((pl && pl.click_via) === "debugger") await clickElement(button, "debugger");
    else button.click();
    if (await cleared()) return { status: "ok", payload: { send_ok: true, via: "click", clicked: selOf(button) } };
    return { status: "error", payload: { error: "NO_POST_FACTUM", detail: "поле не очистилось", clicked: selOf(button), text_len: text.length } };
  }

  if (cmd === "attach_file") {
    if (!pl) return { status: "error", payload: { error: "ATTACHMENT_UNSUPPORTED" } };
    await Promise.race([post("activate", {}).catch(() => null), new Promise((r) => setTimeout(r, 300))]);
    if (pl.drop_only) {
      const zone = firstMatch([pl.drop_zone]);
      if (!zone) return { status: "error", payload: { error: "ATTACHMENT_UNSUPPORTED", detail: "drop-only зона не найдена" } };
      const r = zone.getBoundingClientRect();
      const files = await post("main", { action: "prepare", args: task.payload.files });
      if (files && files.error) return { status: "error", payload: files };
      const d = await post("drag", { params: { x: Math.round(r.x + r.width / 2), y: Math.round(r.y + r.height / 2) } });
      return { status: d && d.ok ? "ok" : "error", payload: d };
    }
    // Qwen/Google: открыть меню «+» реальным кликом, пока file_input не появляется.
    const diag = {};
    if (pl.entry) {
      const all = [...document.querySelectorAll(pl.entry)];
      const entries = all.filter((e) => { const r = e.getBoundingClientRect(); return r.width > 0 && r.width < 80; });
      const ta = firstMatch(pl.input ? [pl.input] : []);
      const taR = ta ? ta.getBoundingClientRect() : null;
      const dist = (r) => (taR ? Math.hypot((r.x + r.width / 2) - (taR.x + taR.width / 2), (r.y + r.height / 2) - (taR.y + taR.height / 2)) : 0);
      const box = (e) => { const r = e.getBoundingClientRect(); return [Math.round(r.x), Math.round(r.y), Math.round(r.width), Math.round(r.height)]; };
      diag.entries = all.map((e) => ({ aria: (e.getAttribute("aria-label") || "").slice(0, 40), rect: box(e), vis: !!e.offsetParent, dist: Math.round(dist(e.getBoundingClientRect())) }));
      const ranked = entries.map((e) => e).sort((a, b) => dist(a.getBoundingClientRect()) - dist(b.getBoundingClientRect()));
      const entry = ranked[0] || null;
      diag.entry_count = entries.length;
      if (entry) {
        const er = entry.getBoundingClientRect();
        diag.rect = [Math.round(er.x), Math.round(er.y), Math.round(er.width), Math.round(er.height)];
        diag.focus = document.hasFocus();
        diag.vis = document.visibilityState;
        const svg = entry.querySelector("svg");
        const sr = svg ? svg.getBoundingClientRect() : null;
        const hit = (svg && sr && sr.width > 0 && sr.height > 0) ? svg : entry;
        const hr = hit.getBoundingClientRect();
        const cx = Math.round(hr.x + hr.width / 2);
        const cy = Math.round(hr.y + hr.height / 2);
        diag.hit_rect = box(hit);
        diag.click_pt = [cx, cy];
        const c1 = await clickElement(hit, "debugger");
        diag.click1 = c1 && c1.ok !== false ? "ok" : c1;
        if (c1 && c1.ok === false) return { status: "error", payload: c1 };
        if (pl.menu_text) {
          let item = await waitText(pl.menu_item || "[role=menuitem]", pl.menu_text, 2500, 150);
          diag.menu = item ? "found" : "none";
          if (!item) {
            const pt = document.elementFromPoint(cx, cy);
            diag.at_point = pt ? pt.tagName.toLowerCase() + " " + (pt.getAttribute("aria-label") || "") : null;
            diag.expanded = entry.getAttribute("aria-expanded");
            if (ta) ta.focus();
            const c3 = await clickElement(hit, "debugger");
            diag.click3 = c3 && c3.ok !== false ? "ok" : c3;
            item = await waitText(pl.menu_item || "[role=menuitem]", pl.menu_text, 1500, 150);
            diag.menu2 = item ? "found" : "none";
          }
          if (item) {
            const c2 = await clickElement(item, "debugger", { intercept_chooser: true });
            diag.click2 = c2 && c2.ok !== false ? "ok" : c2;
            if (c2 && c2.ok === false) return { status: "error", payload: c2 };
          } else {
            const norm = (s) => String(s || "").trim().toLowerCase();
            const words = norm(pl.menu_text).split(/\s+/).filter((w) => w.length > 3).map((w) => w.slice(0, 4));
            const cand = [...document.querySelectorAll("div,button,li,span")].find((e) => {
              if (!e.offsetParent) return false;
              const t = norm(e.textContent);
              if (!words.every((w) => t.includes(w))) return false;
              return ![...e.children].some((c) => words.every((w) => norm(c.textContent).includes(w)));
            });
            diag.menu_fallback = cand ? { text: cand.textContent.trim().slice(0, 40), rect: box(cand) } : null;
            if (cand) {
              const cf = await clickElement(cand, "debugger", { intercept_chooser: true });
              diag.clickf = cf && cf.ok !== false ? "ok" : cf;
            }
          }
        }
      }
    }
    const input = await waitMatch([pl.file_input], 3000, 150);
    if (!input) {
      const items = [...document.querySelectorAll(pl.menu_item || "[role=menuitem]")].map((x) => x.textContent.trim().slice(0, 60)).slice(0, 8);
      diag.popups = [...document.querySelectorAll("[role=menu],[role=dialog],[role=listbox]")].map((x) => [x.getAttribute("role"), (x.textContent || "").trim().slice(0, 50)]).slice(0, 5);
      diag.iframes = [...document.querySelectorAll("iframe")].map((f) => ({ src: String(f.src || "").slice(0, 50), vis: !!f.offsetParent, rect: box(f) })).slice(0, 5);
      return { status: "error", payload: { error: "ATTACHMENT_UNSUPPORTED", detail: "file_input не появился за 3 с", diag, dom: { entry: !!firstMatch([pl.entry]), menuitems: items, file_inputs: document.querySelectorAll("input[type=file]").length } } };
    }
    const res = await post("main", { action: "setFiles", args: { selector: pl.file_input, files: task.payload.files } });
    if (res && res.error) return { status: "error", payload: res };
    if (!res || res.ok !== true) return { status: "error", payload: { error: "SET_FILES_FAILED", detail: "MAIN не подтвердил установку файлов" } };
    const button = firstMatch(p.send_button_selectors);
    const leaf = findLeaf(task.payload.files[0] && task.payload.files[0].name, input, button);
    if (!leaf && pl.files_len_untrusted) {
      return { status: "error", payload: { error: "ATTACHMENT_UNCONFIRMED", detail: "leaf-чип с именем файла не найден" } };
    }
    return { status: "ok", payload: { set_ok: !!res && res.ok, leaf: leaf ? selOf(leaf) : null, diag } };
  }

  if (cmd === "chip_remove") {
    const pl = platform();
    const name = task.payload.name;
    const findLeaf = () => [...document.querySelectorAll("*")].find((el) => {
      const t = el.textContent.trim();
      return (t === name || t.includes(name)) && !el.querySelector("*");
    });
    const ariaCtl = [...document.querySelectorAll("[aria-label],[title]")].find((el) => {
      const s = (el.getAttribute("aria-label") || "") + " " + (el.getAttribute("title") || "");
      return /удал|remove|убрать/i.test(s) && s.includes(name) && el.offsetParent !== null;
    });
    const ariaStill = () => [...document.querySelectorAll("[aria-label],[title]")].some((el) => {
      const s = (el.getAttribute("aria-label") || "") + " " + (el.getAttribute("title") || "");
      return /удал|remove|убрать/i.test(s) && s.includes(name) && el.offsetParent !== null;
    });
    const leaf = ariaCtl || findLeaf();
    const chip = leaf ? (leaf.closest("button, [role=button]") || leaf.parentElement) : null;
    if (chip) {
      const r = chip.getBoundingClientRect();
      await post("hover", { params: { x: Math.round(r.x + r.width / 2), y: Math.round(r.y + r.height / 2) } });
      await new Promise((r2) => setTimeout(r2, 300));
    }
    const res = await post("main", { action: "chipRemove", args: { name: name, fileInput: pl && pl.file_input } });
    const verify = ariaCtl ? ariaStill : () => !!findLeaf();
    let still = true;
    for (let i = 0; i < 25; i++) {
      await new Promise((r2) => setTimeout(r2, 100));
      if (!verify()) { still = false; break; }
    }
    if (res) { res.hover = !!chip; res.removed = !still; }
    if (res && res.ok && still) return { status: "error", payload: { error: "CHIP_STILL_PRESENT", clicked: res.clicked, name: name, dump: res.dump, hover: !!chip } };
    return { status: res && res.ok ? "ok" : "error", payload: res };
  }

  if (cmd === "tab_list" || cmd === "tab_open" || cmd === "tab_switch" || cmd === "navigate") {
    const map = { tab_list: "list", tab_open: "open", tab_switch: "switch", navigate: "navigate" };
    const res = await post("tabs", { action: map[cmd], params: { url: task.payload.url, tab_id: task.payload.tab_id, active: task.payload.active } });
    return { status: res && res.ok ? "ok" : "error", payload: res };
  }

  if (cmd === "exec") {
    const a = task.payload.args || {};
    const action = String(a.action || "");
    const sel = a.selector ? [String(a.selector)] : [];
    const tmo = Math.max(0, Math.min(30000, Number(a.timeout_ms || 3000)));
    const info = (el) => {
      const r = el.getBoundingClientRect();
      return { tag: el.tagName.toLowerCase(), rect: [Math.round(r.x), Math.round(r.y), Math.round(r.width), Math.round(r.height)],
               aria: el.getAttribute("aria-label") || "", text: (el.textContent || "").trim().slice(0, 200), visible: !!el.offsetParent };
    };
    if (action === "query") {
      if (!sel.length) return { status: "error", payload: { error: "NO_SELECTOR" } };
      const els = [...document.querySelectorAll(sel[0])];
      return { status: "ok", payload: { count: els.length, items: els.slice(0, Math.max(1, Math.min(100, Number(a.limit || 20)))).map(info) } };
    }
    if (action === "wait") {
      if (!sel.length) return { status: "error", payload: { error: "NO_SELECTOR" } };
      const el = await waitMatch(sel, tmo, 100);
      return el ? { status: "ok", payload: info(el) } : { status: "error", payload: { error: "WAIT_TIMEOUT", selector: sel[0], timeout_ms: tmo } };
    }
    if (action === "watch") {
      const rootSel = String(a.selector || "body");
      const dur = Math.max(1000, Math.min(30000, Number(a.duration_ms || 5000)));
      const maxEv = Math.max(1, Math.min(200, Number(a.max_events || 50)));
      const root = document.querySelector(rootSel) || document.body;
      const events = [];
      const seen = new Set();
      const push = (kind, node) => {
        if (events.length >= maxEv) return;
        const el = node && node.nodeType === 1 ? node : node && node.parentElement;
        if (!el) return;
        const key = kind + ":" + (el.getAttribute("aria-label") || "") + ":" + (el.textContent || "").trim().slice(0, 80);
        if (seen.has(key)) return;
        seen.add(key);
        const r = el.getBoundingClientRect();
        events.push({ kind: kind, tag: el.tagName.toLowerCase(), aria: el.getAttribute("aria-label") || "",
                      text: (el.textContent || "").trim().slice(0, 120),
                      rect: [Math.round(r.x), Math.round(r.y), Math.round(r.width), Math.round(r.height)] });
      };
      const obs = new MutationObserver((ms) => {
        for (const m of ms) {
          if (m.type === "childList") {
            for (const n of m.addedNodes) push("add", n);
            for (const n of m.removedNodes) push("remove", n);
          } else {
            push("attr", m.target);
          }
        }
      });
      obs.observe(root, { childList: true, subtree: true, attributes: true });
      await new Promise((res) => setTimeout(res, dur));
      obs.disconnect();
      return { status: "ok", payload: { root: rootSel, duration_ms: dur, count: events.length, events: events } };
    }
    if (action === "click" || action === "hover") {
      if (!sel.length) return { status: "error", payload: { error: "NO_SELECTOR" } };
      const el = await waitMatch(sel, tmo, 100);
      if (!el) return { status: "error", payload: { error: "NOT_FOUND", selector: sel[0], timeout_ms: tmo } };
      const r = action === "click"
        ? await clickElement(el, "debugger", { intercept_chooser: !!a.intercept_chooser })
        : await (() => { const b = el.getBoundingClientRect(); return post("hover", { params: { x: Math.round(b.x + b.width / 2), y: Math.round(b.y + b.height / 2) } }); })();
      return { status: r && r.ok !== false ? "ok" : "error", payload: { node: info(el), result: r || null } };
    }
    if (action === "key") {
      const r = await post("key", { key: String(a.key || "Enter") });
      return { status: r && r.ok ? "ok" : "error", payload: r || null };
    }
    if (action === "activate") {
      const r = await post("activate", {});
      return { status: r && r.ok ? "ok" : "error", payload: r || null };
    }
    return { status: "error", payload: { error: "BAD_ACTION", action: action } };
  }

  return { status: "error", payload: { error: "unknown ext cmd: " + cmd } };
}

chrome.runtime.onMessage.addListener((msg, sender, sendResponse) => {
  if (msg.type === "task") {
    execTask(msg.task).then(sendResponse);
    return true;
  }
});

// F5: после загрузки сообщаем о себе — background вернёт pending-задачу (или stale_after_reload).
// Контур доставки: content циклически опрашивает background (сообщение будит SW), сам исполняет и репортит.
async function pollLoop() {
  for (;;) {
    try {
      const r = await chrome.runtime.sendMessage({ op: "poll" });
      const task = r && r.task;
      if (task && !task.error && task.state !== "stale_after_reload") {
        let res;
        try { res = await execTask(task); } catch (e) { res = { status: "error", payload: { error: "exec failed: " + String(e && e.message) } }; }
        await chrome.runtime.sendMessage({ op: "result", task_id: task.task_id, status: res.status, payload: res.payload });
      }
    } catch (e) { /* пульт или background недоступны */ }
    await new Promise((r) => setTimeout(r, 5000));
  }
}

(async () => {
  try {
    const r = await chrome.runtime.sendMessage({ op: "poll", resume: true });
    if (r && r.task) {
      const res = await execTask(r.task);
      await chrome.runtime.sendMessage({ op: "result", task_id: r.task.task_id, status: res.status, payload: res.payload });
    }
    pollLoop();
  } catch (e) { /* background недоступен */ }
})();
