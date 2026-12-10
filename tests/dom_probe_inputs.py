# tests/dom_probe_inputs.py — фактические атрибуты полей ввода на живой вкладке моста (только чтение).
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import bridge_core
import cdp_chrome

JS = ("(function(){var r=[];var els=document.querySelectorAll('[contenteditable=\"true\"],textarea,input');"
      "for(var i=0;i<els.length;i++){var el=els[i];var c=el.closest('footer,header,nav,aside');"
      "r.push({tag:el.tagName,cls:(el.className||'').toString().slice(0,120),"
      "aria:(el.getAttribute('aria-label')||''),id:el.id||'',inside_footer:!!c,"
      "container:(el.closest('[class*=\"rich-textarea\"],[class*=\"prompt\"],[class*=\"composer\"]')||{}).className||''});}"
      "return r;})()")


def main():
    cfg = bridge_core.load_config()
    tab = cdp_chrome.resolve_tab(bridge_core.get_state().get("selected_tab"), cfg, cfg.get("cdp_port"))
    if isinstance(tab, dict) and tab.get("error"):
        print(json.dumps(tab, ensure_ascii=False))
        return 1
    tab_id = tab["id"]
    cdp = cdp_chrome.Cdp(cfg.get("cdp_port"), cfg)
    try:
        cdp.attach(tab_id)
        rows = cdp.evaluate(JS)
    finally:
        cdp.ws.close()
    print(json.dumps(rows, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
