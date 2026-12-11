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
