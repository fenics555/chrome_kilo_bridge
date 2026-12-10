# tests/js_read_probe.py — сырой вывод Runtime.evaluate для _js_read (отладка, только чтение DOM).
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import bridge_core
import cdp_chrome

cfg = bridge_core.load_config()
sel = cfg.get("dom_selectors") or cdp_chrome.DEFAULT_DOM_SELECTORS
tab = cdp_chrome.resolve_tab(bridge_core.get_state().get("selected_tab"), cfg)
if isinstance(tab, dict) and tab.get("error"):
    print(json.dumps(tab, ensure_ascii=False))
    raise SystemExit(1)
cdp = cdp_chrome.Cdp(cfg.get("cdp_port"), cfg)
try:
    cdp.attach(tab["id"])
    raw = cdp.call("Runtime.evaluate", {"expression": cdp_chrome._js_read(sel), "returnByValue": True})
finally:
    cdp.ws.close()
print(json.dumps(raw, ensure_ascii=False, indent=1))
