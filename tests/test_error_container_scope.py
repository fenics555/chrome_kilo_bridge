# -*- coding: utf-8 -*-
"""Тест 02.01.2027 (Fix A, ложная семья классификатора): kw-скан captcha_or_login и
network_error ограничен контейнером SEL.error_container (кандидатные селекторы), а не
всем document.body. Реальный chatState() из extension/content.js исполняется в node на
мок-DOM (если node недоступен — skip по образцу test_quota_container.py), сети/Chrome нет.
kw в тексте сообщения боя без баннера -> ready (fail-closed) + WARN error_container_missing;
баннер (мок-DOM) -> captcha_or_login / network_error; navigator.onLine=false без баннера
по-прежнему network_error."""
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

const logs = [];
const quietConsole = { log: (m) => logs.push(String(m)), error: (m) => logs.push(String(m)) };

function run(nodes, onLine) {
  const wrapped = src.replace(/\}\s*$/, "return { chatState: chatState, SEL: SEL };\n}");
  const mod = new Function("window", "chrome", "document", "navigator", "fetch", "setTimeout", "console", wrapped)(
    {},
    { runtime: { id: "harness", getURL: () => "selectors.json",
      sendMessage: async () => null, onMessage: { addListener: () => {} } } },
    makeDoc(nodes), { onLine: Boolean(onLine) }, async () => null,
    () => { throw new Error("no timers in harness"); },
    quietConsole);
  Object.assign(mod.SEL, sel);
  return mod.chatState();
}

const ec = Array.isArray(sel.error_container) ? sel.error_container : [sel.error_container];
const MSG = "[data-test-id=\"response-message\"]";

// 1) без error_container: kw-слова в тексте сообщения боя -> ready + WARN error_container_missing
logs.length = 0;
const noBanner = run([nodeOf([MSG], "в тексте сообщения боя упоминаются network error и captcha — это не баннер")], true);
const noBannerLogs = logs.slice();

// 2) баннер captcha (мок-DOM по SEL.error_container) -> captcha_or_login
logs.length = 0;
const capBanner = run([nodeOf([ec[1]], "captcha detected: подтвердите, что вы не робот"),
                       nodeOf([MSG], "обычный ответ без упоминания капчи")], true);

// 3) баннер network error -> network_error
logs.length = 0;
const netBanner = run([nodeOf([ec[0]], "network error: не удалось подключиться"),
                       nodeOf([MSG], "обычный ответ")], true);

// 4) offline без баннера -> network_error (navigator.onLine оставлен как есть)
logs.length = 0;
const offline = run([nodeOf([MSG], "обычный ответ")], false);
const offlineLogs = logs.slice();

process.stdout.write(JSON.stringify({ noBanner, noBannerLogs, capBanner, netBanner, offline, offlineLogs }));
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
    harness = FIX / "error_container_harness.js"
    harness.write_text(JS, encoding="utf-8")
    p = subprocess.run([node, str(harness), str(ROOT / "extension" / "content.js"),
                        str(ROOT / "extension" / "selectors.json")],
                       capture_output=True, timeout=40)
    assert p.returncode == 0, p.stderr.decode("utf-8")
    out = json.loads(p.stdout.decode("utf-8"))
    # fail-closed: kw в тексте сообщения боя без баннера -> ready, WARN зафиксирован
    assert out["noBanner"]["state"] == "ready", out["noBanner"]
    assert out["noBanner"]["message_count"] == 1, out["noBanner"]
    assert any("error_container_missing" in l for l in out["noBannerLogs"]), out["noBannerLogs"]
    # баннеры (мок-DOM) -> нужный state
    assert out["capBanner"]["state"] == "captcha_or_login", out["capBanner"]
    assert out["netBanner"]["state"] == "network_error", out["netBanner"]
    # offline без баннера остаётся network_error
    assert out["offline"]["state"] == "network_error", out["offline"]
    assert any("error_container_missing" in l for l in out["offlineLogs"]), out["offlineLogs"]


if __name__ == "__main__":
    test_error_container_scope()
    print("ok", "test_error_container_scope")
