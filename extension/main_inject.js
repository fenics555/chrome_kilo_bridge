"use strict";
// Kilo Bridge MV3 — MAIN world (inject по запросу content.js через chrome.scripting.executeScript).
// args — только JSON-serializable; File/DataTransfer создаются внутри MAIN.
// base64-чанки ≤4 МБ; sha256 сверяется на пульте после сборки — здесь только сборка.

function b64ToBytes(b64) {
  const bin = atob(b64);
  const arr = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i++) arr[i] = bin.charCodeAt(i);
  return arr;
}

function buildFiles(files) {
  return (files || []).map((f) => new File([b64ToBytes(f.base64)], f.name, { type: f.mime || "application/octet-stream" }));
}

window.__kbMain = function (action, args) {
  try {
    if (action === "prepare") return { ok: true, count: buildFiles(args).length };

    if (action === "setFiles") {
      const input = document.querySelector(args.selector);
      if (!input) return { error: "NO_FILE_INPUT" };
      const dt = new DataTransfer();
      for (const f of buildFiles(args.files)) dt.items.add(f);
      try {
        input.files = dt.files;
      } catch (e) {
        return { error: "SET_INPUT_FAILED", detail: String(e && e.message) };
      }
      input.dispatchEvent(new Event("change", { bubbles: true }));
      return { ok: true, count: input.files.length };
    }

    if (action === "chipRemove") {
      const input = args.fileInput ? document.querySelector(args.fileInput) : null;
      let zone = input;
      if (zone) for (let i = 0; i < 8 && zone && zone.parentElement; i++) zone = zone.parentElement;
      const findLeaf = (root) => [...root.querySelectorAll("*")].find((el) => {
        const t = el.textContent.trim();
        return (t === args.name || t.includes(args.name)) && !el.querySelector("*");
      });
      const leaf = (zone && findLeaf(zone)) || findLeaf(document);
      if (!leaf) return { error: "NO_CHIP_LEAF", name: args.name, zone: zone ? zone.tagName.toLowerCase() + (zone.className ? "." + String(zone.className).trim().split(/\s+/)[0] : "") : null, file_inputs: document.querySelectorAll("input[type=file]").length };
      const txt = (el) => (el.getAttribute ? ((el.getAttribute("aria-label") || "") + " " + (el.getAttribute("title") || "")) : "") + " " + String((el.className && el.className.baseVal !== undefined ? el.className.baseVal : el.className) || "");
      const isClose = (el) => /удал|remove|убрать|close|delete|\bclear\b|[×✕✖]/i.test(txt(el));
      const ariaBtn = [...document.querySelectorAll("[aria-label],[title]")].find((el) => {
        const s = (el.getAttribute("aria-label") || "") + " " + (el.getAttribute("title") || "");
        return /удал|remove|убрать/i.test(s) && s.includes(args.name) && el.offsetParent !== null;
      });
      if (ariaBtn) {
        ariaBtn.click();
        return { ok: true, clicked: "aria:" + ariaBtn.tagName.toLowerCase(), name: args.name, leaf: leaf.tagName.toLowerCase(), mode: "aria" };
      }
      // Поднимаемся от leaf к контейнеру чипа и ищем именно кнопку закрытия (×), а не произвольный button.
      let cur = leaf, dump = null, level = 0;
      for (; level < 7 && cur; level++) {
        const cand = [...cur.querySelectorAll("button,[role=button],[aria-label],[title],svg,div,span")];
        if (!dump) dump = cand.slice(0, 12).map((e) => [e.tagName.toLowerCase(), e.getAttribute("aria-label") || e.getAttribute("title") || "", String((e.className && e.className.baseVal !== undefined ? e.className.baseVal : e.className) || "").slice(0, 30)]);
        let target = cand.find(isClose);
        if (!target) target = cand.find((e) => e.tagName.toLowerCase() === "svg" && (() => { const r = e.getBoundingClientRect(); return r.width > 0 && r.width <= 26; })());
        if (target) {
          try { target.dispatchEvent(new MouseEvent("mouseover", { bubbles: true })); } catch (e) { }
          target.click();
          return { ok: true, clicked: target.tagName.toLowerCase(), name: args.name, leaf: leaf.tagName.toLowerCase(), dump, level };
        }
        cur = cur.parentElement;
      }
      return { error: "NO_CHIP_CLOSE_BUTTON", name: args.name, leaf: leaf.tagName.toLowerCase(), dump };
    }

    if (action === "dropData") {
      const dt = new DataTransfer();
      for (const f of buildFiles(args.files)) dt.items.add(f);
      return { dataTransfer: { names: [...dt.files].map((f) => f.name) }, count: dt.files.length };
    }
  } catch (e) {
    return { error: "MAIN_FAILED", detail: String(e && e.message) };
  }
  return { error: "unknown MAIN action" };
};
