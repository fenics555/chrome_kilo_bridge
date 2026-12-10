# tests/dom_probe.py — фактическая разведка DOM живой вкладки моста (только чтение, CDP 9222).
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import bridge_core
import cdp_chrome

CANDIDATES = [
    '[data-test-id="response-message"]',
    '[data-test-id="markdown"]',
    ".model-response",
    ".model-response-text",
    ".response-container",
    ".response-container-content",
    ".message-content",
    ".markdown-content",
    "div.chat-response",
    'div[role="main"] [class*="response"]',
    'div[role="listitem"]',
    "main p:last-of-type",
    "footer",
    ".disclaimer",
    'div[contenteditable="true"]',
    "textarea",
    'input[aria-label*="prompt"]',
    'textarea[aria-label*="prompt"]',
]

JS = ("(function(){var c=%s,r=[];for(var i=0;i<c.length;i++){var els=document.querySelectorAll(c[i]);"
      "var el=els[els.length-1];if(!el)continue;r.push({selector:c[i],count:els.length,"
      "len:el.textContent.trim().length,sample:el.textContent.trim().slice(0,70)});}return r;})()")


def main():
    cfg = bridge_core.load_config()
    tab_id = bridge_core.get_state().get("selected_tab")
    tab = cdp_chrome.resolve_tab(tab_id, cfg)
    if isinstance(tab, dict) and tab.get("error"):
        print(json.dumps(tab, ensure_ascii=False))
        return 1
    cdp = cdp_chrome.Cdp(cfg.get("cdp_port"), cfg)
    try:
        cdp.attach(tab["id"])
        rows = cdp.evaluate(JS % json.dumps(CANDIDATES, ensure_ascii=False))
    finally:
        cdp.ws.close()
    print(json.dumps({"tab": tab, "url": tab["url"], "dom": rows}, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
