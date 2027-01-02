# -*- coding: utf-8 -*-
"""Регресс-тест Fix 4 (батл 02.01.2027): false-negative claimMainLoop после reload.
До фикса: новый SW — loopToken="", storage.session kb_mainloop_active={token:"old",
last_poll:now} (свежий) -> return false -> mainLoop не стартует, alarm-цикл затухает.
После фикса: claimMainLoop() = return true (guard удалён). Реальный claimMainLoop() из
extension/background.js исполняется в node на моке chrome.storage (если node недоступен —
skip по образцу test_quota_container.py), сети/Chrome нет."""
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
const fs = require("fs");
const src = fs.readFileSync(process.argv[2], "utf8");
const start = src.indexOf("async function claimMainLoop()");
const end = src.indexOf("function errorBackoff()");
if (start < 0 || end < 0) { process.stdout.write(JSON.stringify({ error: "маркеры claimMainLoop/errorBackoff не найдены" })); process.exit(1); }
const body = src.slice(start, end);

(async () => {
  // сценарий после reload: свежий stale-rec, новый SW с пустым loopToken
  const S = { kb_mainloop_active: { token: "old", last_poll: Date.now() } };
  const chromeMock = {
    storage: { session: {
      get: async () => Object.assign({}, S),
      set: async (obj) => { for (const k of Object.keys(obj)) S[k] = obj[k]; },
    } },
  };
  const mod = new Function("chrome", "crypto", body + "\nreturn claimMainLoop;")(chromeMock, require("crypto"));
  const claimed = await mod();
  process.stdout.write(JSON.stringify({ claimed: claimed, staleRecKept: !!(S.kb_mainloop_active && S.kb_mainloop_active.token === "old") }));
})();
"""


def test_claim_mainloop_after_reload():
    js = (ROOT / "extension" / "background.js").read_text(encoding="utf-8")
    # Fix 4: guard удалён, вызов сохранён
    assert "async function claimMainLoop() { return true; }" in js, "claimMainLoop не упрощён до return true"
    assert "if (!(await claimMainLoop())) return;" in js, "mainLoop: вызов claimMainLoop должен сохраниться"
    block = js[js.index("async function claimMainLoop()"):js.index("function errorBackoff()")]
    assert "rec.token" not in block, "guard (false-negative после reload) не удалён"

    node = shutil.which("node")
    if not node:
        pytest.skip("node недоступен — моки chrome.storage не исполнить")
    harness = FIX / "claim_mainloop_harness.js"
    harness.write_text(JS, encoding="utf-8")
    p = subprocess.run([node, str(harness), str(ROOT / "extension" / "background.js")],
                       capture_output=True, timeout=40)
    assert p.returncode == 0, p.stderr.decode("utf-8")
    out = json.loads(p.stdout.decode("utf-8"))
    # свежий {token:"old", last_poll:now} -> claimMainLoop() == true (до фикса — false)
    assert out["claimed"] is True, out


if __name__ == "__main__":
    test_claim_mainloop_after_reload()
    print("ok", "test_claim_mainloop_after_reload")
