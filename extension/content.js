"use strict";
// #2: guard по живости мира. Мёртвый флаг от сиротского script (runtime invalidated после
// reload расширения) перезаписывается: chrome.runtime?.id отсутствует/бросает → текущий
// инстанс легитимен, а не «дубль».
function kbWorldAlive() {
  try { return Boolean(chrome.runtime?.id); } catch (e) { return false; }
}
if (window.__kbContentInstance && kbWorldAlive()) {
  console.log("[kb] dup instance skip");
} else {
  window.__kbContentInstance = true;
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

const ATTACH_STATUS = { OK: "UPLOAD_OK", UNSUPPORTED: "UNSUPPORTED_FORMAT", SIZE: "SIZE_EXCEEDED",
                        ERROR: "UPLOAD_ERROR", TIMEOUT: "UPLOAD_TIMEOUT" };

// Локальная валидация файла до DOM-гейта: правила — единый дом selectors.json (attach_rules).
function localFileStatus(f, pl) {
  if (f && f.status) return f.status;
  const rules = SEL.attach_rules || {};
  const ext = String((f && f.name) || "").split(".").pop().toLowerCase();
  const maxMb = (pl && pl.max_file_mb) || rules.max_file_mb || 50;
  const bytes = f && f.base64 ? Math.ceil(f.base64.length * 3 / 4) : 0;
  if (bytes > maxMb * 1024 * 1024) return ATTACH_STATUS.SIZE;
  const text = rules.text_exts || [], binary = rules.binary_exts || [];
  if (!text.includes(ext) && !binary.includes(ext)) return ATTACH_STATUS.UNSUPPORTED;
  return ATTACH_STATUS.OK;
}

// chat_state телеметрия (IETF health): существующие read_selectors + аккуратные эвристики.
// Fix 1 (§10): WARN error_container_missing — один раз за жизнь content script.
let _ecWarned = false;
function chatState() {
  const rules = SEL.chat_state_rules || {};
  const kw = (arr, src) => Array.isArray(arr) && arr.some((w) => String(src || "").includes(String(w).toLowerCase()));
  // kw-скан квоты — только по баннеру (SEL.quota_container): баннера нет → квота не определяется,
  // слова в тексте сообщений боя не дают quota_exceeded.
  const qc = Array.isArray(SEL.quota_container) ? SEL.quota_container : [SEL.quota_container];
  const qbanner = qc.map((s) => s && document.querySelector(s)).find(Boolean) || null;
  const qtext = qbanner ? String(qbanner.innerText || "").toLowerCase() : "";
  // Fix A: kw-скан captcha/network — только по SEL.error_container (кандидатные селекторы);
  // контейнера нет → body не сканируется (fail-closed → ready) + WARN error_container_missing.
  const ec = Array.isArray(SEL.error_container) ? SEL.error_container : [SEL.error_container];
  const ecbanner = ec.map((s) => s && document.querySelector(s)).find(Boolean) || null;
  if (!ecbanner && !_ecWarned) { _ecWarned = true; console.log("[kb] WARN error_container_missing"); }
  const etext = ecbanner ? String(ecbanner.innerText || "").toLowerCase() : "";
  const counts = {};
  for (const s of SEL.read_selectors) counts[s] = document.querySelectorAll(s).length;
  const message_count = Object.values(counts).reduce((a, b) => a + b, 0);
  let state = "ready";
  // Fix 2 (§10, порядок Раунда 5): quota первым (специфичнее), затем captcha по error_container,
  // затем network (fallback navigator.onLine). Fail-closed по error_container сохранён.
  if (qbanner && kw(rules.quota_exceeded, qtext)) state = "quota_exceeded";
  else if (ecbanner && kw(rules.captcha_or_login, etext)) state = "captcha_or_login";
  else if (!navigator.onLine || (ecbanner && kw(rules.network_error, etext))) state = "network_error";
  else if ((rules.generating || []).some((s) => document.querySelector(s))) state = "generating";
  return { state, message_count };
}

function shadowMode(pl) {
  return (pl && pl.shadow) || SEL.shadow_default || "auto";
}

let rectBad = null;

function rectOf(el) {
  if (Array.isArray(el)) return el;
  if (el && typeof el.getBoundingClientRect !== "function") {
    if (el.rect && Array.isArray(el.rect)) return el.rect;
    rectBad = "nodeType=" + (el && el.nodeType) + " tag=" + String((el && el.tagName) || "");
    return [0, 0, 0, 0];
  }
  if (!el) { rectBad = "null"; return [0, 0, 0, 0]; }
  const r = el.getBoundingClientRect();
  return [Math.round(r.x), Math.round(r.y), Math.round(r.width), Math.round(r.height)];
}

function deepQuery(selector, root) {
  const out = [];
  const walk = (node) => {
    if (!node) return;
    if (node.nodeType === 1 && node.matches && node.matches(selector)) out.push(node);
    if (node.nodeType === 1 && node.shadowRoot) walk(node.shadowRoot);
    for (const c of node.children || []) walk(c);
  };
  walk(root || document);
  return out;
}

async function cdpNodes(pl, selector, text) {
  const r = await post("pierce", { selectors: [selector], text: text || "", need_rect: true });
  return (r && r.nodes) || [];
}

async function entryScope(pl) {
  let zone = (pl && pl.composer) ? (deepQuery(pl.composer, document)[0] || null) : null;
  const input = (pl && pl.input) ? (deepQuery(pl.input, document)[0] || null) : null;
  if (!zone && input) {
    const lift = (pl && pl.composer_lift) || (SEL.leaf_rules && SEL.leaf_rules.max_lift) || 6;
    let node = input;
    for (let i = 0; i < lift; i++) {
      const parent = node.parentElement;
      if (!parent || parent === document.body || parent === document.documentElement) break;
      node = parent;
      zone = node;
    }
  }
  let center = null;
  if (zone) {
    try { zone.scrollIntoView({ block: "center" }); } catch (e) {}
    center = rectOf(zone);
  } else if (shadowMode(pl) === "closed" && input) {
    const nodes = await cdpNodes(pl, pl.input, "");
    const onscreen = nodes.filter((n) => n.rect && n.rect[1] >= 0 && n.rect[1] < window.innerHeight && n.rect[0] >= 0 && n.rect[0] < window.innerWidth);
    if (onscreen.length) center = onscreen[0].rect;
  }
  return { zone: zone, input: input, center: center, radius: (pl && pl.entry_radius) || SEL.entry_radius || 360 };
}

function inScope(sc, rect, el) {
  if (!sc || !sc.center || !rect || rect[2] <= 0) return true;
  if (el && el.closest && el.closest("[role=menu],[role=dialog],[role=listbox]")) return true;
  const cx = rect[0] + rect[2] / 2, cy = rect[1] + rect[3] / 2;
  const zx = sc.center[0] + sc.center[2] / 2, zy = sc.center[1] + sc.center[3] / 2;
  if (sc.center[2] > 0 && sc.center[3] > 0) {
    if (cx >= sc.center[0] - 6 && cx <= sc.center[0] + sc.center[2] + 6 && cy >= sc.center[1] - 6 && cy <= sc.center[1] + sc.center[3] + 6) return true;
  }
  return Math.hypot(cx - zx, cy - zy) <= sc.radius;
}

function visible(el) {
  if (!el || !el.offsetParent) return false;
  const r = rectOf(el);
  return r[1] >= 0 && r[0] >= 0 && r[0] < window.innerWidth && r[1] < window.innerHeight;
}

async function findNode(pl, selector, text, sc) {
  const light = deepQuery(selector, (sc && sc.zone) || document);
  const vis = light.filter((el) => visible(el) && inScope(sc, rectOf(el), el));
  if (vis.length) return { from: "light", node: vis[0], rect: rectOf(vis[0]) };
  if (shadowMode(pl) === "closed" || !light.length) {
    const nodes = await cdpNodes(pl, selector, text || "");
    const onscreen = nodes.filter((n) => n.rect && n.rect[1] >= 0 && n.rect[1] < window.innerHeight && n.rect[0] >= 0 && n.rect[0] < window.innerWidth && inScope(sc, n.rect));
    if (onscreen.length) return { from: "cdp", node: null, node_id: onscreen[0].backend_node_id, rect: onscreen[0].rect };
    if (!sc || !sc.zone) return null;
  }
  const relaxed = (sc && sc.zone) ? deepQuery(selector, document).filter((el) => visible(el)) : [];
  if (relaxed.length) return { from: "light", node: relaxed[0], rect: rectOf(relaxed[0]) };
  if (light.length) return { from: "light", node: light[light.length - 1], rect: rectOf(light[light.length - 1]) };
  return null;
}

async function waitNode(pl, selector, text, timeoutMs, stepMs, sc) {
  const norm = (s) => String(s || "").trim().toLowerCase();
  const words = norm(text).split(/\s+/).filter((w) => w.length > 3).map((w) => w.slice(0, 4));
  const deadline = Date.now() + timeoutMs;
  for (;;) {
    const light = deepQuery(selector, (sc && sc.zone) || document);
    for (const el of light) {
      if (!visible(el) || !inScope(sc, rectOf(el), el)) continue;
      const t = norm(el.textContent);
      if (!words.length || norm(text) === t || words.every((w) => t.includes(w))) return { from: "light", node: el, rect: rectOf(el) };
    }
    if (shadowMode(pl) === "closed" || !light.length) {
      const nodes = await cdpNodes(pl, selector, text);
      const onscreen = nodes.filter((n) => n.rect && n.rect[1] >= 0 && n.rect[0] >= 0 && n.rect[1] < window.innerHeight && n.rect[0] < window.innerWidth && inScope(sc, n.rect));
      if (onscreen.length) return { from: "cdp", node: null, node_id: onscreen[0].backend_node_id, rect: onscreen[0].rect };
    }
    if (Date.now() >= deadline) return null;
    await new Promise((r) => setTimeout(r, stepMs));
  }
}

// bounded-wait: меню/файловый input раскрывается с задержкой (Google AI Mode ~1.2–1.5 с).
// sc — область композера; при 0 совпадений в светлом DOM — уход в cdpNodes (pierce, закрытый shadow).
async function waitMatch(selectors, timeoutMs, stepMs, pl, sc) {
  const deadline = Date.now() + timeoutMs;
  for (;;) {
    for (const s of selectors) {
      const els = deepQuery(s, (sc && sc.zone) || document);
      if (els.length) return els.find((el) => inScope(sc, rectOf(el), el)) || els[0];
      if (pl) {
        const nodes = await cdpNodes(pl, s, "");
        const onscreen = nodes.filter((n) => n.rect && n.rect[1] >= 0 && n.rect[0] >= 0 && n.rect[1] < window.innerHeight && n.rect[0] < window.innerWidth && inScope(sc, n.rect));
        if (onscreen.length) return { from: "cdp", node_id: onscreen[0].backend_node_id, rect: onscreen[0].rect };
      }
    }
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

let currentTaskId = "";

function post(op, args) {
  return chrome.runtime.sendMessage({ op: op, task_id: currentTaskId, ...args });
}

function nativeSet(el, text) {
  if (el instanceof HTMLTextAreaElement || el instanceof HTMLInputElement) {
    const proto = Object.getPrototypeOf(el);
    const setter = Object.getOwnPropertyDescriptor(proto, "value").set;
    setter.call(el, text);
  } else {
    el.focus();
    try { document.execCommand("selectAll", false, null); document.execCommand("delete", false, null); } catch (e) { }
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

// Composer-зона вокруг поля ввода (для поиска чипов и индикаторов загрузки).
function composerZone(input, button) {
  let zone = input;
  for (let i = 0; i < (SEL.leaf_rules.max_lift || 6) && zone && zone.parentElement; i++) {
    zone = zone.parentElement;
    if (["footer", "header", "nav", "aside"].includes(zone.tagName.toLowerCase())) break;
    if (button && zone.contains(button)) break;
  }
  return zone;
}

function chipSpinner(zone) {
  if (!zone) return false;
  return !!zone.querySelector('[class*="spin"],[class*="loading"],[class*="progress"],[class*="upload"],[aria-busy="true"]');
}

function resolveSendButton(input, pl, p) {
  let button = firstMatch((pl && pl.send_button ? [pl.send_button] : []).concat(p.send_button_selectors));
  if (!button && pl && pl.composer) {
    const zone = input.closest(pl.composer);
    if (zone) {
      const btns = zone.querySelectorAll("button");
      if (btns.length) button = btns[btns.length - 1];
    }
  }
  return button;
}

// Ждать готовности ВСЕХ N чипов (leaf с именем, без локального спиннера) + пофайловые статусы.
async function waitChipsReady(names, input, button, timeoutMs) {
  const deadline = Date.now() + timeoutMs;
  let st = { ready: 0, total: names.length, missing: names.slice(), spinner: false };
  while (Date.now() < deadline) {
    st = { ready: 0, total: names.length, missing: [], spinner: false };
    const zone = composerZone(input, button);
    const spin = chipSpinner(zone);
    for (const n of names) {
      if (findLeaf(n, input, button)) { st.ready++; if (spin) st.spinner = true; } else st.missing.push(n);
    }
    if (st.ready === st.total) return { ...st, allReady: true, statuses: names.map(() => ATTACH_STATUS.OK) };
    await new Promise((r) => setTimeout(r, 250));
  }
  const statuses = names.map((n) => st.missing.includes(n) ? ATTACH_STATUS.ERROR : ATTACH_STATUS.TIMEOUT);
  return { ...st, allReady: st.ready === st.total, statuses };
}

// Очистка сбойного чипа (тот же механизм, что chip_remove) — до клика отправки.
async function removeBadChip(name, input, button) {
  const ctl = [...document.querySelectorAll("[aria-label],[title]")].find((el) => {
    const s = (el.getAttribute("aria-label") || "") + " " + (el.getAttribute("title") || "");
    return /удал|remove|убрать/i.test(s) && s.includes(name) && el.offsetParent !== null;
  });
  if (!ctl) return false;
  ctl.click();
  return true;
}

async function waitChipsGone(names, input, button, timeoutMs) {
  const deadline = Date.now() + timeoutMs;
  let remaining = names.length;
  while (Date.now() < deadline) {
    remaining = 0;
    for (const n of names) { if (findLeaf(n, input, button)) remaining++; }
    if (remaining === 0) return { chips_remaining: 0, total: names.length };
    await new Promise((r) => setTimeout(r, 200));
  }
  return { chips_remaining: remaining, total: names.length };
}

async function waitNoSpinner(input, button, timeoutMs) {
  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {
    if (!chipSpinner(composerZone(input, button))) return true;
    await new Promise((r) => setTimeout(r, 200));
  }
  return false;
}

async function clickElement(el, via, extra, coords) {
  if (via === "debugger") {
    const r = coords || rectOf(el);
    const resp = await post("click", { params: { x: r[0] + Math.round(r[2] / 2), y: r[1] + Math.round(r[3] / 2), intercept_chooser: !!(extra && extra.intercept_chooser) } });
    if (!resp || resp.ok === false) return { ok: false, error: "TRUSTED_CLICK_FAILED", detail: resp && resp.error };
    return resp;
  }
  if (!el) return { ok: false, error: "NO_NODE" };
  el.click();
  return { ok: true };
}

async function execTask(task) {
  currentTaskId = String(task.task_id || "");
  const p = await loadSel();
  const pl = platform();
  const cmd = task.payload.cmd;
  const t0 = Date.now(); // §10 2.2.0 (телеметрия А): duration_ms + trace_id в каждом результате
  const tel = () => ({ trace_id: task.payload.trace_id, duration_ms: Date.now() - t0 });

  if (cmd === "read") {
    let prev = null, cur = null;
    for (let i = 0; i < 8; i++) {
      cur = readAnswer(pl);
      const t = (cur && cur.text) || "";
      if (t && t === prev) return { status: "ok", payload: { ...cur, stable: true, chat_state: chatState(), ...tel() } };
      prev = t;
      if (task.payload.trace_id) { try { chrome.runtime.sendMessage({ op: "heartbeat", task_id: task.task_id, trace_id: task.payload.trace_id }).catch(() => {}); } catch (e) { } }
      await new Promise((r) => setTimeout(r, 600));
    }
    const last = cur || readAnswer(pl);
    return { status: "ok", payload: { ...last, stable: false, chat_state: chatState(), ...tel() } };
  }

  if (cmd === "send") {
    const text = String(task.payload.text || "");
    const chipNames = (task.payload.chip_names || []).filter(Boolean);
    const conf = (pl && pl.confirmation) || SEL.confirmation_default || {};
    const confSel = (conf.selectors || []).concat(pl && pl.read ? [pl.read] : []);
    const input = firstMatch(pl && pl.input ? [pl.input] : p.input_selectors);
    if (!input) return { status: "error", payload: { error: "NO_INPUT", ...tel() } };
    if (chipNames.length) {
      const ready = await waitChipsReady(chipNames, input, resolveSendButton(input, pl, p), 15000);
      if (task.payload.trace_id) { try { chrome.runtime.sendMessage({ op: "heartbeat", task_id: task.task_id, trace_id: task.payload.trace_id }).catch(() => {}); } catch (e) { } }
      const statuses = ready.statuses || chipNames.map(() => ATTACH_STATUS.OK);
      const bad = [];
      for (let i = 0; i < chipNames.length; i++) {
        if (statuses[i] !== ATTACH_STATUS.OK) bad.push({ name: chipNames[i], status: statuses[i] });
      }
      if (bad.length) {
        for (const b of bad) await removeBadChip(b.name, input, resolveSendButton(input, pl, p));
        return { status: "error", payload: { error: "ATTACH_FAILED", attachments: bad } };
      }
      if (!ready.allReady) return { status: "error", payload: { error: "CHIPS_NOT_READY", ready: ready.ready, total: ready.total, missing: ready.missing, spinner: ready.spinner } };
    } else {
      await waitNoSpinner(input, resolveSendButton(input, pl, p), 8000);
    }
    nativeSet(input, text);
    input.focus();
    const probe = () => {
      for (const s of confSel) {
        for (const el of deepQuery(s, document)) {
          if (el === input || el.contains(input)) continue;
          const t = String(el.textContent || "");
          if (t.includes(text.slice(0, 60))) return { sel: selOf(el), text_len: t.length, from: shadowMode(pl) === "closed" ? "cdp" : "light" };
        }
      }
      return null;
    };
    const cleared = () => !String(input.value || input.textContent || "").trim();
    const confirm = async (via, clicked) => {
      const deadline = Date.now() + (conf.timeout_ms || 8000);
      let cp = probe();
      while (!cp && Date.now() < deadline) {
        await new Promise((r) => setTimeout(r, 150));
        cp = probe();
      }
      const cl = cleared();
      if (cp) return { status: "ok", payload: { send_ok: true, via: via, clicked: clicked, content_present: cp, editor_cleared: cl, post_factum: "content_present" } };
      const detail = cl ? "поле очистилось, сообщение в чате не подтверждено" : "поле не очистилось, сообщение в чате не подтверждено";
      return { status: "error", payload: { error: "NO_POST_FACTUM", detail: detail, via: via, editor_cleared: cl, text_len: text.length } };
    };
    const clickSend = async () => {
      const k = await post("key", {});
      if (k && k.ok) { const r = await confirm("key", null); if (r.status === "ok") return r; }
      const button = resolveSendButton(input, pl, p);
      if (!button) return { status: "error", payload: { error: "NO_POST_FACTUM", detail: "Enter не подтверждён, кнопки нет", text_len: text.length } };
      if ((pl && pl.click_via) === "debugger") await clickElement(button, "debugger");
      else button.click();
      return await confirm("click", selOf(button));
    };
    let out = await clickSend();
    if (out.status === "ok" && chipNames.length) {
      let left = await waitChipsGone(chipNames, input, resolveSendButton(input, pl, p), 4000);
      if (left.chips_remaining > 0) {
        const btn = resolveSendButton(input, pl, p);
        if (btn) { if ((pl && pl.click_via) === "debugger") await clickElement(btn, "debugger"); else btn.click(); }
        left = await waitChipsGone(chipNames, input, resolveSendButton(input, pl, p), 4000);
      }
      if (left.chips_remaining > 0) return { status: "error", payload: { error: "ATTACH_CHIPS_STUCK", chips_remaining: left.chips_remaining, total: left.total } };
      out.payload.chips_cleared = left;
    }
    return out;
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
    let sc = null;
    if (pl.entry) {
      sc = await entryScope(pl);
      const scoped = deepQuery(pl.entry, sc.zone || document);
      const entries = scoped.map((e) => ({ node: e, rect: rectOf(e) })).filter((e) => e.rect[2] > 0 && e.rect[2] < 80 && visible(e.node) && inScope(sc, rectOf(e), e));
      const dist = (r) => (sc.center ? Math.hypot((r[0] + r[2] / 2) - (sc.center[0] + sc.center[2] / 2), (r[1] + r[3] / 2) - (sc.center[1] + sc.center[3] / 2)) : 0);
      diag.entry_scope = sc.zone ? "composer" : "global";
      diag.composer_sel = sc.zone ? selOf(sc.zone) : null;
      diag.entry_radius = sc.radius;
      diag.zone_type = sc.zone ? sc.zone.nodeType : null;
      diag.input_type = sc.input ? sc.input.nodeType : null;
      diag.rect_bad = rectBad;
      diag.entries = deepQuery(pl.entry, document).map((e) => ({ aria: (e.getAttribute("aria-label") || "").slice(0, 40), rect: rectOf(e), vis: !!e.offsetParent, dist: Math.round(dist(rectOf(e))), scoped: inScope(sc, rectOf(e), e) }));
      const ranked = entries.sort((a, b) => dist(a.rect) - dist(b.rect));
      let hit = ranked[0] || null;
      diag.entry_count = entries.length;
      diag.entry_outside = diag.entries.filter((e) => e.vis && !e.scoped).length;
      if (!hit) hit = await findNode(pl, pl.entry, pl.menu_text, sc);
      if (!hit) return { status: "error", payload: { error: "NO_ENTRY", detail: "entry не видима в области композера (off-screen копия)", diag } };
      if (hit) {
        const pt = hit.rect;
        diag.from = hit.from;
        diag.rect = pt;
        diag.focus = document.hasFocus();
        diag.vis = document.visibilityState;
        const cx = pt[0] + Math.round(pt[2] / 2);
        const cy = pt[1] + Math.round(pt[3] / 2);
        diag.hit_rect = pt;
        diag.click_pt = [cx, cy];
        const c1 = await clickElement(hit.node, "debugger", null, pt);
        diag.click1 = c1 && c1.ok !== false ? "ok" : c1;
        if (c1 && c1.ok === false) return { status: "error", payload: c1 };
        if (pl.menu_text) {
          let item = await waitNode(pl, pl.menu_item || "[role=menuitem]", pl.menu_text, 2500, 150, sc);
          diag.menu = item ? "found" : "none";
          if (!item) {
            const at = document.elementFromPoint(cx, cy);
            diag.at_point = at ? at.tagName.toLowerCase() + " " + (at.getAttribute("aria-label") || "") : null;
            if (hit.node) diag.expanded = hit.node.getAttribute("aria-expanded");
            if (sc.input) sc.input.focus();
            const c3 = await clickElement(hit.node, "debugger", null, pt);
            diag.click3 = c3 && c3.ok !== false ? "ok" : c3;
            item = await waitNode(pl, pl.menu_item || "[role=menuitem]", pl.menu_text, 1500, 150, sc);
            diag.menu2 = item ? "found" : "none";
          }
          if (item) {
            const c2 = await clickElement(item.node, "debugger", { intercept_chooser: true }, item.rect);
            diag.click2 = c2 && c2.ok !== false ? "ok" : c2;
            if (c2 && c2.ok === false) return { status: "error", payload: c2 };
          } else {
            const norm = (s) => String(s || "").trim().toLowerCase();
            const words = norm(pl.menu_text).split(/\s+/).filter((w) => w.length > 3).map((w) => w.slice(0, 4));
            const cand = deepQuery("div,button,li,span", document).find((e) => {
              if (!e.offsetParent) return false;
              const t = norm(e.textContent);
              if (!words.every((w) => t.includes(w))) return false;
              return ![...e.children].some((c) => words.every((w) => norm(c.textContent).includes(w)));
            });
            diag.menu_fallback = cand ? { text: cand.textContent.trim().slice(0, 40), rect: rectOf(cand) } : null;
            if (cand) {
              const cf = await clickElement(cand, "debugger", { intercept_chooser: true }, rectOf(cand));
              diag.clickf = cf && cf.ok !== false ? "ok" : cf;
            }
          }
        }
      }
    }
    const input = await waitMatch([pl.file_input], 3000, 150, pl, sc);
    if (!input) {
      const items = [...document.querySelectorAll(pl.menu_item || "[role=menuitem]")].map((x) => x.textContent.trim().slice(0, 60)).slice(0, 8);
      diag.popups = [...document.querySelectorAll("[role=menu],[role=dialog],[role=listbox]")].map((x) => [x.getAttribute("role"), (x.textContent || "").trim().slice(0, 50)]).slice(0, 5);
      diag.iframes = [...document.querySelectorAll("iframe")].map((f) => ({ src: String(f.src || "").slice(0, 50), vis: !!f.offsetParent, rect: rectOf(f) })).slice(0, 5);
      return { status: "error", payload: { error: "ATTACHMENT_UNSUPPORTED", detail: "file_input не появился за 3 с", diag, dom: { entry: !!firstMatch([pl.entry]), menuitems: items, file_inputs: document.querySelectorAll("input[type=file]").length } } };
    }
    const preBad = (task.payload.files || []).filter(Boolean)
      .map((f) => ({ name: f.name, status: localFileStatus(f, pl) }))
      .filter((a) => a.status !== ATTACH_STATUS.OK);
    if (preBad.length) return { status: "error", payload: { error: "ATTACH_FAILED", attachments: preBad, diag } };
    const viaCdp = !!input.from;
    let res;
    if (viaCdp) {
      const paths = (task.payload.files || []).map((f) => f && f.path).filter(Boolean);
      if (!paths.length) return { status: "error", payload: { error: "ATTACHMENT_UNSUPPORTED", detail: "pierce-ветка: в payload нет path", diag } };
      res = await post("setfiles", { selector: pl.file_input, paths: paths });
      diag.set_via = "cdp";
    } else {
      res = await post("main", { action: "setFiles", args: { selector: pl.file_input, files: task.payload.files } });
      diag.set_via = "main";
    }
    if (res && res.error) return { status: "error", payload: res };
    if (!res || res.ok !== true) return { status: "error", payload: { error: "SET_FILES_FAILED", detail: "MAIN не подтвердил установку файлов" } };
    const names = (task.payload.files || []).map((f) => f && f.name).filter(Boolean);
    const button = resolveSendButton(input, pl, p);
    const ready = await waitChipsReady(names, viaCdp ? (sc && sc.zone) : input, button, 15000);
    const leaf = names[0] ? findLeaf(names[0], viaCdp ? (sc && sc.zone) : input, button) : null;
    const statuses = ready.statuses || names.map(() => ATTACH_STATUS.OK);
    const attachments = names.map((n, i) => ({ name: n, status: statuses[i] }));
    const bad = attachments.filter((a) => a.status !== ATTACH_STATUS.OK);
    if (bad.length) {
      for (const a of bad) await removeBadChip(a.name, viaCdp ? (sc && sc.zone) : input, button);
      return { status: "error", payload: { error: "ATTACH_FAILED", attachments, diag } };
    }
    if (pl.files_len_untrusted && !ready.allReady) {
      return { status: "error", payload: { error: "ATTACHMENT_UNCONFIRMED", detail: "не все чипы готовы", ready: ready.ready, total: ready.total, missing: ready.missing } };
    }
    return { status: "ok", payload: { set_ok: !!res && res.ok, chips_ready: ready.ready, total: ready.total, missing: ready.missing, spinner: ready.spinner, attachments, leaf: leaf ? selOf(leaf) : null, diag } };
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
    const t = msg.task;
    if (t && t.state === "stale_after_reload") {
      sendResponse({ ok: false, error: "STALE_TASK", task_id: t.task_id });
      return true;
    }
    execTask(t).then(sendResponse);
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
    if (r && r.task && r.task.state !== "stale_after_reload") {
      const res = await execTask(r.task);
      await chrome.runtime.sendMessage({ op: "result", task_id: r.task.task_id, status: res.status, payload: res.payload });
    }
    pollLoop();
  } catch (e) { /* background недоступен */ }
})();
}
