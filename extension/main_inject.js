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
      const ariaNamed = (el) => {
        const s = (el.getAttribute("aria-label") || "") + " " + (el.getAttribute("title") || "");
        return /удал|remove|убрать/i.test(s) && s.includes(args.name);
      };
      const ariaBtn = [...document.querySelectorAll("[aria-label],[title]")].find((el) => ariaNamed(el) && el.offsetParent !== null);
      if (ariaBtn) {
        ariaBtn.click();
        return { ok: true, clicked: ariaBtn.tagName.toLowerCase(), name: args.name, leaf: leaf.tagName.toLowerCase(), mode: "aria" };
      }
      const chip = leaf.closest("[class]") || leaf.parentElement;
      const dump = chip ? [...chip.querySelectorAll("button,[role=button],[aria-label],svg")].slice(0, 8).map((e) => [e.tagName.toLowerCase(), e.getAttribute("aria-label") || e.getAttribute("title") || "", String(e.className || "").slice(0, 30)]) : null;
      const label = (el) => /удал|remove|убрать/i.test((el.getAttribute("aria-label") || "") + " " + (el.getAttribute("title") || ""));
      const all = chip ? [...chip.querySelectorAll("button,[role=button],[aria-label]")] : [];
      const btn = all.find(label) || all.find((el) => el.tagName.toLowerCase() === "button") || (chip && chip.querySelector("button, [role=button], svg")) || chip;
      if (!btn) return { error: "NO_CHIP_BUTTON", name: args.name, dump };
      btn.click();
      return { ok: true, clicked: btn.tagName.toLowerCase(), name: args.name, leaf: leaf.tagName.toLowerCase(), dump };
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
