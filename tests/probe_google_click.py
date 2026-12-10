# tests/probe_google_click.py — факт: отправляет ли Google-диалог кнопкой Send.
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import bridge_core
import cdp_chrome

TAB = "3408360A4579D557C2276AFAFD837098"
CLICK = ("(function(){var b=document.querySelector('button[aria-label=\"Search\"],button[aria-label*=\"Send\"],button[aria-label*=\"поиск\"],button[aria-label*=\"Поиск\"]');"
         "if(!b){return {error:'no send button'};}b.click();return {ok:true};})()")
HITS = ("(function(){var el=document.querySelector('textarea');var out={url:location.href};"
        "out.ta_len=el?(el.value||el.textContent||'').length:null;"
        "var all=Array.prototype.slice.call(document.querySelectorAll('div,section,article,p,span'));"
        "out.hits=[];"
        "for(var i=0;i<all.length;i++){var e=all[i];if(el&&(e===el||el.contains(e))){continue;}"
        "if(e.textContent.indexOf('send_test.md')<0){continue;}"
        "out.hits.push(e.tagName+'.'+((e.className||'').toString().split(' ').join('.')));"
        "if(out.hits.length>=3){break;}}"
        "return out;})()")


def main():
    cfg = bridge_core.load_config()
    cdp = cdp_chrome.Cdp(cfg.get("cdp_port"), cfg)
    try:
        cdp.attach(TAB)
        print("CLICK:", json.dumps(cdp.evaluate(CLICK), ensure_ascii=False))
        time.sleep(10)
        print("HITS:", json.dumps(cdp.evaluate(HITS), ensure_ascii=False))
    finally:
        cdp.ws.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
