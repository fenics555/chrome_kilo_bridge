# -*- coding: utf-8 -*-
"""Тест 02.01.2027 (Fix A + §10): kw-скан captcha_or_login и network_error ограничен
контейнером SEL.error_container (кандидатные селекторы), а не всем document.body.
Реальный chatState() из extension/content.js исполняется в node на мок-DOM (если node
недоступен — skip по образцу test_quota_container.py), сети/Chrome нет.
kw в тексте сообщения боя без баннера -> ready (fail-closed) + WARN error_container_missing
один раз за жизнь content script (Fix 1 §10 — повторный chatState не логирует).
Баннер (мок-DOM) -> captcha_or_login / network_error; offline без баннера -> network_error.
Приоритет (Fix 2 §10, порядок Раунда 5): квота первым — баннер, подходящий под BOTH
SEL.quota_container и SEL.error_container ([role="alert"]) с текстом квоты -> quota_exceeded,
даже если в тексте есть captcha-слово."""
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

const chromeMock = { runtime: { id: "harness", getURL: () => "selectors.json",
  sendMessage: async () => null, onMessage: { addListener: () => {} } } };

function makeInst(nodes, onLine) {
  const wrapped = src.replace(/\}\s*$/, "return { chatState: chatState, SEL: SEL };\n}");
  const logs = [];
  const quietConsole = { log: (m) => logs.push(String(m)), error: (m) => logs.push(String(m)) };
  const mod = new Function("window", "chrome", "document", "navigator", "fetch", "setTimeout", "console", wrapped)(
    {}, chromeMock, makeDoc(nodes), { onLine: Boolean(onLine) }, async () => null,
    () => { throw new Error("no timers in harness"); }, quietConsole);
  Object.assign(mod.SEL, sel);
  return { state: mod.chatState(), logs, mod };
}

const ec = Array.isArray(sel.error_container) ? sel.error_container : [sel.error_container];
const qc = Array.isArray(sel.quota_container) ? sel.quota_container : [sel.quota_container];
const MSG = "[data-test-id=\"response-message\"]";

// 1) без error_container: kw-слова в тексте сообщения боя -> ready + WARN error_container_missing
const inst1 = makeInst([nodeOf([MSG], "в тексте сообщения боя упоминаются network error и captcha — это не баннер")], true);
const warn1 = inst1.logs.length;
inst1.mod.chatState(); // повторный вызов той же инсталляции — WARN не повторяется (Fix 1 §10)

// 2) баннер captcha (мок-DOM по SEL.error_container) -> captcha_or_login
const inst2 = makeInst([nodeOf([ec[1]], "captcha detected: подтвердите, что вы не робот"),
                        nodeOf([MSG], "обычный ответ без упоминания капчи")], true);

// 3) баннер network error -> network_error
const inst3 = makeInst([nodeOf([ec[0]], "network error: не удалось подключиться"),
                        nodeOf([MSG], "обычный ответ")], true);

// 4) offline без баннера -> network_error (navigator.onLine оставлен как есть)
const inst4 = makeInst([nodeOf([MSG], "обычный ответ")], false);

// 5) приоритет (Fix 2 §10): [role="alert"] подходит под quota_container И error_container;
// текст содержит квоту и captcha-слово -> квота первым -> quota_exceeded
const both = Array.from(new Set(qc.concat(ec)));
const inst5 = makeInst([nodeOf(both, "квота исчерпана:captcha, login"),
                        nodeOf([MSG], "обычный ответ")], true);

process.stdout.write(JSON.stringify({
  inst1: inst1.state, warn1: warn1, warn2: inst1.logs.length,
  inst2: inst2.state, inst3: inst3.state, inst4: inst4.state, inst5: inst5.state
}));
"""


def test_error_container_scope():
    node = shutil.which("node")
    if not node:
        pytest.skip("node недоступен — мок-DOM не исполнить")
    sel = json.loads((ROOT / "extension" / "selectors.json").read_text(encoding="utf-8"))
    assert isinstance(sel.get("error_container"), list) and sel["error_container"], \
        "selectors.json: нет кандидата error_container"
    js = (ROOT / "extension" / "content.js").read_text(encoding="utf-8")
    assert "SEL.error_container" in js, "content.js: kw-скан captcha/network не ограничен SEL.error_container"
    assert "error_container_missing" in js, "content.js: нет WARN error_container_missing"
    assert "_ecWarned" in js, "content.js: WARN не одноразовый (_ecWarned)"
    harness = FIX / "error_container_harness.js"
    harness.write_text(JS, encoding="utf-8")
    p = subprocess.run([node, str(harness), str(ROOT / "extension" / "content.js"),
                        str(ROOT / "extension" / "selectors.json")],
                       capture_output=True, timeout=40)
    assert p.returncode == 0, p.stderr.decode("utf-8")
    out = json.loads(p.stdout.decode("utf-8"))
    # fail-closed: kw в тексте сообщения боя без баннера -> ready, WARN зафиксирован один раз
    assert out["inst1"]["state"] == "ready", out["inst1"]
    assert out["inst1"]["message_count"] == 1, out["inst1"]
    assert out["warn1"] == 1 and out["warn2"] == 1, out  # Fix 1 (§10): одиночный warn
    # баннеры (мок-DOM) -> нужный state
    assert out["inst2"]["state"] == "captcha_or_login", out["inst2"]
    assert out["inst3"]["state"] == "network_error", out["inst3"]
    # offline без баннера остаётся network_error
    assert out["inst4"]["state"] == "network_error", out["inst4"]
    # приоритет quota (Fix 2 §10): пересечение баннеров -> quota_exceeded
    assert out["inst5"]["state"] == "quota_exceeded", out["inst5"]


if __name__ == "__main__":
    test_error_container_scope()
    print("ok", "test_error_container_scope")
