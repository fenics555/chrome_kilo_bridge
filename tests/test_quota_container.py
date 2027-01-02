# -*- coding: utf-8 -*-
"""Тест 02.01.2027 (ложный quota-маркер): kw-скан квоты ограничен контейнером баннера
SEL.quota_container, а не всем document.body. Реальный chatState() из extension/content.js
исполняется в node на мок-DOM (если node недоступен — skip), сети/Chrome нет.
kw вне баннера (текст сообщения боя со словом «квота») НЕ даёт quota_exceeded;
баннер (мок-DOM) даёт quota_exceeded; без баннера — ready."""
import json
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
FIX = Path(__file__).resolve().parent / "fixtures"
FIX.mkdir(exist_ok=True)

JS = r"""
"use strict";
process.on("unhandledRejection", () => {}); // pollLoop таймеры в харнесне нет
const fs = require("fs");
const src = fs.readFileSync(process.argv[2], "utf8");
const sel = JSON.parse(fs.readFileSync(process.argv[3], "utf8"));

function nodeOf(selectors, text, children) {
  return { nodeType: 1, tagName: "DIV", innerText: text, children: children || [], shadowRoot: null,
    matches: function (s) { return selectors.includes(s); } };
}

function makeDoc(nodes) {
  const all = [];
  const walk = (n) => { all.push(n); (n.children || []).forEach(walk); };
  nodes.forEach(walk);
  return {
    body: { innerText: all.map((n) => n.innerText).join("\n") },
    querySelector: (s) => all.find((n) => n.matches(s)) || null,
    querySelectorAll: (s) => all.filter((n) => n.matches(s)),
  };
}

function run(nodes) {
  const wrapped = src.replace(/\}\s*$/, "return { chatState: chatState, SEL: SEL };\n}");
  const mod = new Function("window", "chrome", "document", "navigator", "fetch", "setTimeout", "console", wrapped)(
    {},
    { runtime: { id: "harness", getURL: () => "selectors.json",
      sendMessage: async () => null, onMessage: { addListener: () => {} } } },
    makeDoc(nodes), { onLine: true }, async () => null,
    () => { throw new Error("no timers in harness"); },
    { log: () => {}, error: () => {} });
  Object.assign(mod.SEL, sel);
  return mod.chatState();
}

const qc = Array.isArray(sel.quota_container) ? sel.quota_container : [sel.quota_container];
const MSG = "[data-test-id=\"response-message\"]";
const kwOut = run([nodeOf([MSG], "в тексте сообщения боя упоминается квота — это не баннер")]);
const kwIn = run([nodeOf([qc[0]], "Квота исчерпана: лимит достигнут"),
                  nodeOf([MSG], "обычный ответ без упоминания квоты")]);
process.stdout.write(JSON.stringify({ out: kwOut, in: kwIn }));
"""


def test_quota_container_scope():
    node = shutil.which("node")
    if not node:
        pytest.skip("node недоступен — мок-DOM не исполнить")
    sel = json.loads((ROOT / "extension" / "selectors.json").read_text(encoding="utf-8"))
    assert "quota_container" in sel, "selectors.json: нет ключа quota_container"
    js = (ROOT / "extension" / "content.js").read_text(encoding="utf-8")
    assert "SEL.quota_container" in js, "content.js: kw-скан квоты не ограничен SEL.quota_container"
    harness = FIX / "quota_harness.js"
    harness.write_text(JS, encoding="utf-8")
    p = subprocess.run([node, str(harness), str(ROOT / "extension" / "content.js"),
                        str(ROOT / "extension" / "selectors.json")],
                       capture_output=True, timeout=40)
    assert p.returncode == 0, p.stderr.decode("utf-8")
    out = json.loads(p.stdout.decode("utf-8"))
    assert out["out"]["state"] == "ready", out
    assert out["out"]["message_count"] == 1, out
    assert out["in"]["state"] == "quota_exceeded", out


if __name__ == "__main__":
    test_quota_container_scope()
    print("ok", "test_quota_container_scope")
