# tests/probe_google_ai.py — fact-пробник Google AI-режима: input, ответ, file-input.
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import bridge_core
import cdp_chrome

TAB = "3408360A4579D557C2276AFAFD837098"
JS = ("(function(){var out={title:document.title,url:location.href};"
      "var el=document.querySelector('textarea');"
      "out.ta_text=el?(el.value||el.textContent||'').slice(0,40):null;"
      "var all=Array.prototype.slice.call(document.querySelectorAll('div,section,article,p,span'));"
      "out.hits=[];"
      "for(var i=0;i<all.length;i++){var e=all[i];if((e.className||'').toString().indexOf('input')>=0){continue;}"
      "if(el&&(e===el||el.contains(e))){continue;}"
      "if(e.textContent.indexOf('send_test.md')<0){continue;}"
      "out.hits.push(e.tagName+'.'+((e.className||'').toString().split(' ').join('.')));"
      "if(out.hits.length>=5){break;}}"
      "return out;})()")


def main():
    cfg = bridge_core.load_config()
    cdp = cdp_chrome.Cdp(cfg.get("cdp_port"), cfg)
    try:
        cdp.attach(TAB)
        print("PROBE:", json.dumps(cdp.evaluate(JS), ensure_ascii=False))
    finally:
        cdp.ws.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
