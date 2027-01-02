# -*- coding: utf-8 -*-
"""Тест 02.01.2027 (baseline переживает reload): kb_last_reloaded_build и kb_reload_attempts
в storage.local, target пишется ДО chrome.runtime.reload(); kb_reload_pending — в storage.session.
Реальный extBuildCheck() из extension/background.js исполняется в node на моках chrome.storage
(если node недоступен — skip по образцу test_quota_container.py), сети/Chrome нет.
Сценарии: первый запуск -> baseline без reload; mismatch без activeWork -> reload и baseline=build
ДО reload; attempts[build] -> нет повторного reload (BUILD_MISMATCH_PERSISTENT);
mismatch с activeWork -> pending в session."""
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
const cut = src.indexOf("async function deliver(task)");
if (cut < 0) { process.stdout.write(JSON.stringify({ error: "маркер «async function deliver(task)» не найден" })); process.exit(1); }
const body = src.slice(0, cut);

function fresh() {
  const log = [];
  const errs = [];
  const L = {}, S = {};
  const rec = (name, obj) => {
    const bag = name === "local" ? L : S;
    for (const k of Object.keys(obj)) { bag[k] = obj[k]; log.push(name + ".set:" + k); }
  };
  const getFor = (bag) => async (keys) => {
    const ks = Array.isArray(keys) ? keys : [keys];
    const o = {};
    for (const k of ks) if (k in bag) o[k] = bag[k];
    return o;
  };
  const chromeMock = {
    storage: {
      local: { get: getFor(L), set: async (obj) => rec("local", obj) },
      session: { get: getFor(S), set: async (obj) => rec("session", obj) },
    },
    runtime: { reload: () => { log.push("reload"); }, getManifest: () => ({ version: "9.9.9" }) },
  };
  const quiet = { log: () => {}, error: (m) => errs.push(String(m)) };
  const mod = new Function("chrome", "console", body + "\nreturn { extBuildCheck, activeWork, recheckPendingBuild, checkExpectedVersion, POLLS_INFLIGHT, LEASES };")(chromeMock, quiet);
  return { mod, log, errs, L, S, seed: (name, obj) => Object.assign(name === "local" ? L : S, obj) };
}

(async () => {
  const out = {};

  // 1) первый запуск: baseline без reload
  let f = fresh();
  await f.mod.extBuildCheck("A");
  out.first = { log: f.log, errs: f.errs, reloads: f.log.filter((x) => x === "reload").length,
    baseline: f.L.kb_last_reloaded_build, pending: f.S.kb_reload_pending };

  // 2) mismatch без activeWork: baseline=build ДО reload; тот же build повторно (attempts) -> нет reload
  f = fresh();
  await f.mod.extBuildCheck("A");
  const start = f.log.length;
  await f.mod.extBuildCheck("B");
  const seq = f.log.slice(start);
  out.mismatch = { seq, errs: f.errs, reloads: seq.filter((x) => x === "reload").length,
    baseline: f.L.kb_last_reloaded_build, attempts: f.L.kb_reload_attempts };
  const start2 = f.log.length;
  await f.mod.extBuildCheck("B");
  out.second = { seq: f.log.slice(start2), reloads: f.log.slice(start2).filter((x) => x === "reload").length };

  // 3) attempts[build] -> нет повторного reload (BUILD_MISMATCH_PERSISTENT)
  f = fresh();
  f.seed("local", { kb_last_reloaded_build: "A", kb_reload_attempts: { B: 1 } });
  await f.mod.extBuildCheck("B");
  out.persist = { seq: f.log, errs: f.errs, reloads: f.log.filter((x) => x === "reload").length,
    baseline: f.L.kb_last_reloaded_build };

  // 3) mismatch с activeWork -> pending в session, без reload и без target
  f = fresh();
  await f.mod.extBuildCheck("A");
  f.mod.POLLS_INFLIGHT.add("poll-1");
  const start3 = f.log.length;
  await f.mod.extBuildCheck("B");
  out.active = { seq: f.log.slice(start3), reloads: f.log.slice(start3).filter((x) => x === "reload").length,
    pending: f.S.kb_reload_pending, baseline: f.L.kb_last_reloaded_build };

  // 5) Fix 1 (quiet 204-cycle): pending -> recheckPendingBuild без activeWork -> reload
  f = fresh();
  await f.mod.extBuildCheck("A");
  f.mod.POLLS_INFLIGHT.add("poll-1");
  const start5 = f.log.length;
  await f.mod.extBuildCheck("B");
  out.defer5 = { seq: f.log.slice(start5), reloads: f.log.slice(start5).filter((x) => x === "reload").length,
    pending: f.S.kb_reload_pending, baseline: f.L.kb_last_reloaded_build };
  f.mod.POLLS_INFLIGHT.delete("poll-1");
  const start5b = f.log.length;
  await f.mod.recheckPendingBuild();
  out.recheck5 = { seq: f.log.slice(start5b), reloads: f.log.slice(start5b).filter((x) => x === "reload").length,
    pending: f.S.kb_reload_pending, baseline: f.L.kb_last_reloaded_build,
    active: f.mod.activeWork() };

  // 6) Fix 3 (§10): attempts[build] = timestamp; при записе прунинг — последние 10 по значению
  f = fresh();
  const legacy = {};
  for (let i = 0; i < 10; i++) legacy["b" + i] = 1000 + i;
  f.seed("local", { kb_last_reloaded_build: "A", kb_reload_attempts: legacy });
  const start6 = f.log.length;
  await f.mod.extBuildCheck("B");
  out.prune6 = { seq: f.log.slice(start6), attempts: f.L.kb_reload_attempts,
    n: Object.keys(f.L.kb_reload_attempts).length,
    reloads: f.log.slice(start6).filter((x) => x === "reload").length };

  // 7) Fix 4 (§10): checkExpectedVersion без флага — идемпотентна: повторный вызов не reload'ит
  f = fresh();
  f.seed("local", { kb_last_reloaded_build: "A", kb_expected_version: "2.1.1", kb_reload_attempts: {} });
  const start7 = f.log.length;
  await f.mod.checkExpectedVersion();
  const n7a = f.log.slice(start7).filter((x) => x === "reload").length;
  await f.mod.checkExpectedVersion();
  out.ev7 = { n1: n7a, n2: f.log.slice(start7).filter((x) => x === "reload").length,
    attempts: f.L.kb_reload_attempts, seq: f.log.slice(start7) };

  process.stdout.write(JSON.stringify(out));
})();
"""


def test_ext_build_baseline_survives_reload():
    node = shutil.which("node")
    if not node:
        pytest.skip("node недоступен — моки chrome.storage не исполнить")
    js = (ROOT / "extension" / "background.js").read_text(encoding="utf-8")
    assert 'chrome.storage.local.get(["kb_last_reloaded_build", "kb_reload_attempts"])' in js, \
        "baseline/attempts должны быть в storage.local"
    assert 'j.kb_build = build' in js, "apiPoll должен вернуть заголовок X-Ext-Build наружу"
    assert 'resp.kb_build || resp.ext_build' in js, "mainLoop: заголовок важнее body"
    harness = FIX / "auto_reload_local_harness.js"
    harness.write_text(JS, encoding="utf-8")
    p = subprocess.run([node, str(harness), str(ROOT / "extension" / "background.js")],
                       capture_output=True, timeout=40)
    assert p.returncode == 0, p.stderr.decode("utf-8")
    out = json.loads(p.stdout.decode("utf-8"))

    # 1) первый запуск — baseline без reload, pending не трогается
    assert out["first"]["reloads"] == 0, out["first"]
    assert out["first"]["log"] == ["local.set:kb_last_reloaded_build", "local.set:kb_expected_version"], out["first"]
    assert out["first"]["baseline"] == "A", out["first"]
    assert "kb_reload_pending" not in out["first"]["log"], out["first"]

    # 2) mismatch без activeWork — reload, и target записан ДО reload
    assert out["mismatch"]["reloads"] == 1, out["mismatch"]
    seq = out["mismatch"]["seq"]
    assert "local.set:kb_last_reloaded_build" in seq and "reload" in seq, out["mismatch"]
    assert seq.index("local.set:kb_last_reloaded_build") < seq.index("reload"), out["mismatch"]
    assert out["mismatch"]["baseline"] == "B", out["mismatch"]
    assert out["mismatch"]["attempts"].get("B") and out["mismatch"]["attempts"].get("B") > 1, out["mismatch"]  # Fix 3 (§10): timestamp

    # 3) attempts[build] — повторного reload нет, только BUILD_MISMATCH_PERSISTENT
    assert out["persist"]["reloads"] == 0, out["persist"]
    assert [s for s in out["persist"]["seq"] if s.startswith("local.")] == [], out["persist"]
    assert any("BUILD_MISMATCH_PERSISTENT" in e for e in out["persist"]["errs"]), out["persist"]
    assert out["persist"]["baseline"] == "A", out["persist"]

    # 4) mismatch с activeWork — pending в session, reload нет, target не пишется
    assert out["active"]["reloads"] == 0, out["active"]
    assert out["active"]["seq"] == ["session.set:kb_reload_pending"], out["active"]
    assert out["active"]["pending"]["build"] == "B", out["active"]
    assert out["active"]["baseline"] == "A", out["active"]

    # Fix 1: mainLoop must recheck pending right after apiPoll (quiet 204-cycle)
    i = js.index("await apiPoll(null, pollTab, WAIT, pollUrl);")
    assert "recheckPendingBuild" in js[i:i + 200], js[i:i + 200]

    # 5) defer -> pending; после снятия inflight recheckPendingBuild -> reload
    assert out["defer5"]["reloads"] == 0 and out["defer5"]["pending"]["build"] == "B", out["defer5"]
    assert out["recheck5"]["reloads"] == 1, out["recheck5"]
    seq5 = out["recheck5"]["seq"]
    assert seq5.index("local.set:kb_last_reloaded_build") < seq5.index("reload"), out["recheck5"]
    assert out["recheck5"]["baseline"] == "B", out["recheck5"]
    assert out["recheck5"]["pending"] is None, out["recheck5"]
    assert out["recheck5"]["active"] is False, out["recheck5"]

    # Fix 4 (§10): флаг versionChecked удалён, mainLoop зовёт проверку каждый цикл
    assert "let versionChecked" not in js, "флаг versionChecked должен быть удалён"
    i2 = js.index("async function mainLoop()")
    assert "await checkExpectedVersion();" in js[i2:i2 + 120], js[i2:i2 + 120]

    # 6) Fix 3 (§10): 10 legacy + B -> prune до 10 по значению (мин. legacy выпадает, B остаётся)
    assert out["prune6"]["n"] == 10 and out["prune6"]["reloads"] == 1, out["prune6"]
    assert "B" in out["prune6"]["attempts"] and "b0" not in out["prune6"]["attempts"], out["prune6"]
    assert out["prune6"]["attempts"].get("b9") == 1009, out["prune6"]  # legacy-совместимость

    # 7) Fix 4 (§10): идемпотентность — первый вызов reload, второй заглушен attempts[build]
    assert out["ev7"]["n1"] == 1 and out["ev7"]["n2"] == 1, out["ev7"]
    assert out["ev7"]["attempts"].get("A"), out["ev7"]


if __name__ == "__main__":
    test_ext_build_baseline_survives_reload()
    print("ok", "test_ext_build_baseline_survives_reload")
